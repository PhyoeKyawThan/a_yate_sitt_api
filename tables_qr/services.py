from django.conf import settings
from django.db import transaction
from django.utils import timezone

from common.idempotency import DomainError
from common.utils import hash_token, new_token
from orders.models import Order
from orders.services import add_item_to_order, create_draft_order, remove_order_item, update_order_item
from tables_qr.models import PhysicalTable, TableMembership, TableQRToken, TableSession
from users.models import User


def generate_table_qr(table, request):
    with transaction.atomic():
        table = PhysicalTable.objects.select_for_update().get(pk=table.pk)
        TableQRToken.objects.filter(table=table, revoked_at__isnull=True).update(revoked_at=timezone.now())
        raw_token = new_token()
        qr = TableQRToken.objects.create(
            table=table,
            token_hash=hash_token(raw_token),
            expires_at=timezone.now() + timezone.timedelta(hours=settings.TABLE_QR_HOURS),
            created_by=request.user if getattr(request.user, "is_authenticated", False) and not getattr(request.user, "is_guest", False) else None,
        )
        base_url = settings.FRONTEND_BASE_URL
        return qr, raw_token, f"{base_url.rstrip('/')}/qr/{raw_token}"


def join_table_session(raw_token, principal, display_name=""):
    if getattr(principal, "is_guest", False):
        user = None
        guest = principal.guest_session
    elif getattr(principal, "is_authenticated", False):
        if principal.role in {User.Role.CASHIER, User.Role.KITCHEN}:
            raise DomainError("PERMISSION_DENIED", "Operational staff cannot join customer table sessions.", status_code=403)
        user = principal
        guest = None
    else:
        raise DomainError("AUTH_REQUIRED", "Create a guest session or sign in before joining a table.", status_code=401)

    token_hash = hash_token(raw_token)
    with transaction.atomic():
        qr = TableQRToken.objects.select_related("table").filter(token_hash=token_hash).first()
        if qr is None or not qr.is_valid:
            raise DomainError("TABLE_TOKEN_INVALID", "This table QR is invalid, expired, or revoked.")
        table = PhysicalTable.objects.select_for_update().get(pk=qr.table_id)
        qr.refresh_from_db()
        if not table.is_active or not qr.is_valid:
            raise DomainError("TABLE_TOKEN_INVALID", "This QR is no longer active.")
        session = TableSession.objects.filter(table=table, status=TableSession.Status.ACTIVE).first()
        if session is None:
            session = TableSession.objects.create(table=table, opened_by_user=user, opened_by_guest=guest)
            create_draft_order(principal, "DINE_IN_QR", table_session=session)
        membership, _ = TableMembership.objects.get_or_create(
            table_session=session,
            user=user,
            guest_session=guest,
            defaults={"display_name": display_name[:100] or (principal.full_name[:100] if user else "Guest")},
        )
        if membership.left_at is not None:
            membership.left_at = None
            membership.save(update_fields=("left_at",))
        return session, membership


def get_membership(session, principal):
    if getattr(principal, "is_guest", False):
        return session.memberships.filter(guest_session=principal.guest_session, left_at__isnull=True).first()
    return session.memberships.filter(user=principal, left_at__isnull=True).first()


@transaction.atomic
def mutate_table_order(session, principal, version, action, data=None, item_id=None):
    locked_session = TableSession.objects.select_for_update().get(pk=session.pk)
    if not can_access_session(principal, locked_session):
        raise DomainError("PERMISSION_DENIED", "You cannot modify this table session.", status_code=403)
    if locked_session.status != TableSession.Status.ACTIVE:
        raise DomainError("TABLE_SESSION_CLOSED", "This table session is closed.")
    assert_version(locked_session, version)
    order = getattr(locked_session, "draft_order", None)
    if order is None:
        raise DomainError("ORDER_NOT_FOUND", "Table ticket not found.")
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status != Order.Status.DRAFT:
        raise DomainError("ORDER_NOT_EDITABLE", "Only draft orders can be edited.")
    membership = get_membership(locked_session, principal)
    if action == "add":
        item = add_item_to_order(order, data or {}, membership=membership)
    else:
        item = order.items.filter(pk=item_id).first()
        if item is None:
            raise DomainError("ITEM_NOT_FOUND", "Ticket item not found.")
        if action == "update":
            item = update_order_item(item, data or {})
        elif action == "remove":
            remove_order_item(item)
        else:
            raise DomainError("INVALID_ACTION", "Unknown table item action.")
    locked_session.refresh_from_db()
    return locked_session, item


def can_access_session(principal, session):
    if session.status == TableSession.Status.CLOSED and session.closed_at:
        final_members = session.memberships.filter(left_at=session.closed_at)
        if getattr(principal, "is_guest", False):
            return final_members.filter(guest_session=principal.guest_session).exists()
        if getattr(principal, "role", None) == User.Role.CUSTOMER:
            return final_members.filter(user=principal).exists()
    if getattr(principal, "is_guest", False):
        return get_membership(session, principal) is not None
    if not getattr(principal, "is_authenticated", False):
        return False
    if principal.role in {User.Role.ADMIN, User.Role.CASHIER}:
        return True
    if principal.role == User.Role.CUSTOMER:
        return get_membership(session, principal) is not None
    return False


def assert_version(session, version):
    expected = int(version) if isinstance(version, int) and not isinstance(version, bool) else None
    if expected is None or expected != session.version:
        raise DomainError("VERSION_CONFLICT", "The table session changed. Refresh and try again.", details={"version": session.version}, status_code=409)


@transaction.atomic
def request_bill(session, principal, version, request=None):
    session = TableSession.objects.select_for_update().get(pk=session.pk)
    assert_version(session, version)
    if not can_access_session(principal, session):
        raise DomainError("PERMISSION_DENIED", "Table membership required.", status_code=403)
    if session.status != TableSession.Status.ACTIVE:
        raise DomainError("TABLE_SESSION_CLOSED", "This table session is closed.")
    if session.bill_requested:
        return session
    session.bill_requested = True
    session.version += 1
    session.save(update_fields=("bill_requested", "version"))
    from common.audit import record_audit
    record_audit(request, "TABLE_BILL_REQUESTED", session)
    return session


@transaction.atomic
def close_table_session(session, principal, request=None, version=None):
    if principal.role not in {User.Role.ADMIN, User.Role.CASHIER}:
        raise DomainError("PERMISSION_DENIED", "Only admins and cashiers can close tables.", status_code=403)
    session = TableSession.objects.select_for_update().get(pk=session.pk)
    if session.status != TableSession.Status.ACTIVE:
        raise DomainError("TABLE_SESSION_CLOSED", "This table session is already closed.")
    if version is not None:
        assert_version(session, version)
    order = getattr(session, "draft_order", None)
    if order is not None:
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status == "DRAFT" and order.items.exists():
            raise DomainError("TABLE_HAS_DRAFT_ITEMS", "Submit or remove draft items before closing the table.")
        from payments.services import payable_balance, settled_amount
        from orders.services import transition_order
        if order.status == Order.Status.CANCELLED:
            if settled_amount(order):
                raise DomainError("ORDER_HAS_PAYMENT", "Refund the payment first.")
        elif order.status != Order.Status.DRAFT:
            if payable_balance(order):
                raise DomainError("TABLE_NOT_SETTLED", "The table has an outstanding balance.")
            if order.status != Order.Status.SERVED:
                raise DomainError("TABLE_NOT_SERVED", "Mark the order served before closing the table.")
            transition_order(order, Order.Status.COMPLETED, principal, request=request)
            session.refresh_from_db()
    session.version += 1
    session.status = TableSession.Status.CLOSED
    session.closed_at = timezone.now()
    session.closed_by = principal
    session.save(update_fields=("status", "closed_at", "closed_by", "version"))
    session.memberships.filter(left_at__isnull=True).update(left_at=session.closed_at)
    from common.audit import record_audit
    record_audit(request, "TABLE_SESSION_CLOSED", session)
    return session
