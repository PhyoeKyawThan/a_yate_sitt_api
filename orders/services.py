from collections import defaultdict

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from catalog.models import MenuItem
from catalog.services import price_configuration
from common.audit import record_audit
from common.idempotency import DomainError
from orders.models import Order, OrderEvent, OrderItem, OrderItemSelection, StockReservation
from users.models import User


ALLOWED_TRANSITIONS = {
    Order.Status.DRAFT: {Order.Status.PENDING, Order.Status.AWAITING_PAYMENT_REVIEW},
    Order.Status.PENDING: {Order.Status.CONFIRMED, Order.Status.AWAITING_PAYMENT_REVIEW, Order.Status.CANCELLED},
    Order.Status.AWAITING_PAYMENT_REVIEW: {Order.Status.CONFIRMED, Order.Status.PENDING, Order.Status.CANCELLED},
    Order.Status.CONFIRMED: {Order.Status.PREPARING, Order.Status.CANCELLED},
    Order.Status.PREPARING: {Order.Status.READY, Order.Status.CANCELLED},
    Order.Status.READY: {Order.Status.SERVED, Order.Status.COMPLETED, Order.Status.OUT_FOR_DELIVERY},
    Order.Status.SERVED: {Order.Status.COMPLETED},
    Order.Status.OUT_FOR_DELIVERY: {Order.Status.COMPLETED},
    Order.Status.COMPLETED: set(),
    Order.Status.CANCELLED: set(),
}


def actor_parts(principal):
    if getattr(principal, "is_guest", False):
        return None, principal.guest_session, principal.role
    return principal, None, getattr(principal, "role", "ANONYMOUS")


def is_operational_staff(principal):
    return bool(getattr(principal, "is_authenticated", False) and not getattr(principal, "is_guest", False) and principal.role in {User.Role.ADMIN, User.Role.CASHIER, User.Role.KITCHEN})


def validate_delivery_actor(principal):
    if getattr(principal, "is_guest", False):
        raise DomainError("ACCOUNT_NOT_APPROVED", "Delivery requires a verified and approved customer account.", status_code=403)
    if principal.role != User.Role.CUSTOMER:
        raise DomainError("DELIVERY_CUSTOMER_REQUIRED", "Delivery orders must be placed by an approved customer account.", status_code=403)
    profile = getattr(principal, "customer_profile", None)
    if profile is None or not profile.can_order_delivery:
        raise DomainError("ACCOUNT_NOT_APPROVED", "Delivery requires a verified email, approved account, and phone number.", status_code=403)


def create_draft_order(principal, channel, *, table_session=None, customer_note=""):
    if channel not in {choice.value for choice in Order.Channel}:
        raise DomainError("INVALID_CHANNEL", "Invalid order channel.")
    if channel == Order.Channel.DELIVERY:
        validate_delivery_actor(principal)
    user, guest, _ = actor_parts(principal)
    if user is None and guest is None:
        raise DomainError("AUTH_REQUIRED", "A customer account or guest session is required.", status_code=401)
    if channel == Order.Channel.DINE_IN_QR and table_session is None:
        raise DomainError("TABLE_SESSION_REQUIRED", "Dine-in orders require a table session.")
    if channel != Order.Channel.DINE_IN_QR and table_session is not None:
        raise DomainError("INVALID_CHANNEL", "Direct orders cannot use a table session.")
    return Order.objects.create(
        channel=channel,
        customer=user,
        guest_session=guest,
        table_session=table_session,
        customer_note=str(customer_note)[:500],
    )


def recalculate_order(order):
    order.subtotal = sum(item.line_total for item in order.items.all())
    order.total = order.subtotal + order.delivery_fee
    order.save(update_fields=("subtotal", "total", "updated_at"))


def touch_order(order):
    order.version += 1
    order.save(update_fields=("version", "updated_at"))
    if order.table_session_id:
        from tables_qr.models import TableSession
        TableSession.objects.filter(pk=order.table_session_id).update(version=F("version") + 1)


def add_item_to_order(order, data, *, membership=None):
    if order.status != Order.Status.DRAFT:
        raise DomainError("ORDER_NOT_EDITABLE", "Only draft orders can be edited.")
    quantity = int(data.get("quantity", 1))
    menu_item = MenuItem.objects.filter(pk=data.get("menu_item_id"), is_active=True, category__is_active=True).first()
    if menu_item is None:
        raise DomainError("ITEM_NOT_FOUND", "Menu item not found.")
    unit_price, selections = price_configuration(
        menu_item,
        order.channel,
        quantity,
        data.get("variant_option_ids", []),
        data.get("modifier_options", []),
    )
    order_item = OrderItem.objects.create(
        order=order,
        menu_item=menu_item,
        name_snapshot=menu_item.name,
        unit_price=unit_price,
        quantity=quantity,
        line_total=unit_price * quantity,
        notes=str(data.get("notes", ""))[:300],
        added_by_membership=membership,
    )
    OrderItemSelection.objects.bulk_create([
        OrderItemSelection(order_item=order_item, **selection) for selection in selections
    ])
    recalculate_order(order)
    touch_order(order)
    return order_item


def update_order_item(order_item, data):
    order = order_item.order
    if order.status != Order.Status.DRAFT:
        raise DomainError("ORDER_NOT_EDITABLE", "Only draft orders can be edited.")
    quantity = int(data.get("quantity", order_item.quantity))
    menu_item_id = data.get("menu_item_id", order_item.menu_item_id)
    menu_item = MenuItem.objects.filter(pk=menu_item_id, is_active=True, category__is_active=True).first()
    if menu_item is None:
        raise DomainError("ITEM_NOT_FOUND", "Menu item not found.")
    unit_price, selections = price_configuration(
        menu_item,
        order.channel,
        quantity,
        data.get("variant_option_ids", [selection["option_id"] for selection in order_item.selections.filter(kind="VARIANT").values("option_id")]),
        data.get("modifier_options", [{"id": selection.option_id, "quantity": selection.quantity} for selection in order_item.selections.filter(kind="MODIFIER")]),
    )
    order_item.menu_item = menu_item
    order_item.name_snapshot = menu_item.name
    order_item.unit_price = unit_price
    order_item.quantity = quantity
    order_item.line_total = unit_price * quantity
    order_item.notes = str(data.get("notes", order_item.notes))[:300]
    order_item.save()
    order_item.selections.all().delete()
    OrderItemSelection.objects.bulk_create([
        OrderItemSelection(order_item=order_item, **selection) for selection in selections
    ])
    recalculate_order(order)
    touch_order(order)
    return order_item


def remove_order_item(order_item):
    order = order_item.order
    if order.status != Order.Status.DRAFT:
        raise DomainError("ORDER_NOT_EDITABLE", "Only draft orders can be edited.")
    order_item.delete()
    recalculate_order(order)
    touch_order(order)


def reserve_order_stock(order):
    quantities = defaultdict(int)
    for item in order.items.all():
        quantities[item.menu_item_id] += item.quantity
    for menu_item_id in sorted(quantities):
        menu_item = MenuItem.objects.select_for_update().get(pk=menu_item_id)
        if not menu_item.is_active or not menu_item.is_available or not menu_item.category.is_active or order.channel not in menu_item.available_channels:
            raise DomainError("ITEM_UNAVAILABLE", f"{menu_item.name} is no longer available.")
        required = quantities[menu_item_id]
        if menu_item.track_stock and menu_item.stock_quantity < required:
            raise DomainError("INSUFFICIENT_STOCK", f"Not enough stock for {menu_item.name}.")
        if menu_item.track_stock:
            menu_item.stock_quantity -= required
            menu_item.save(update_fields=("stock_quantity", "updated_at"))
    for item in order.items.all():
        if item.menu_item.track_stock:
            StockReservation.objects.get_or_create(order_item=item, defaults={"quantity": item.quantity})


def release_order_stock(order):
    reservations = order.stock_reservations if hasattr(order, "stock_reservations") else StockReservation.objects.filter(order_item__order=order)
    for reservation in reservations.filter(status=StockReservation.Status.ACTIVE).select_related("order_item__menu_item"):
        item = reservation.order_item
        if item.menu_item.track_stock:
            MenuItem.objects.filter(pk=item.menu_item_id).update(stock_quantity=F("stock_quantity") + reservation.quantity)
        reservation.status = StockReservation.Status.RELEASED
        reservation.released_at = timezone.now()
        reservation.save(update_fields=("status", "released_at"))


def consume_order_stock(order):
    StockReservation.objects.filter(order_item__order=order, status=StockReservation.Status.ACTIVE).update(status=StockReservation.Status.CONSUMED)


@transaction.atomic
def submit_order(order, payment_method, principal, request=None, delivery_data=None, table_version=None):
    if order.table_session_id:
        from tables_qr.models import TableSession
        from tables_qr.services import assert_version

        session = TableSession.objects.select_for_update().get(pk=order.table_session_id)
        if session.status != TableSession.Status.ACTIVE:
            raise DomainError("TABLE_SESSION_CLOSED", "This table session is closed.")
        if table_version is not None:
            assert_version(session, table_version)
    locked = Order.objects.select_for_update().get(pk=order.pk)
    if locked.status != Order.Status.DRAFT:
        raise DomainError("INVALID_ORDER_TRANSITION", "Only draft orders can be submitted.")
    if not locked.items.exists():
        raise DomainError("EMPTY_ORDER", "Add at least one item before submitting.")
    if payment_method not in {choice.value for choice in Order.PaymentMethod}:
        raise DomainError("INVALID_PAYMENT_METHOD", "Invalid payment method.")
    if locked.channel == Order.Channel.DELIVERY:
        validate_delivery_actor(principal)
        from delivery.services import create_delivery_details
        create_delivery_details(locked, principal.customer_profile, delivery_data or {})

    locked.payment_method = payment_method
    reserve_order_stock(locked)
    if payment_method == Order.PaymentMethod.CASH:
        next_status = Order.Status.PENDING if locked.channel == Order.Channel.DINE_IN_QR else Order.Status.CONFIRMED
    else:
        next_status = Order.Status.AWAITING_PAYMENT_REVIEW
        from payments.services import create_online_payment
        create_online_payment(locked, payment_method)
    locked.status = next_status
    locked.submitted_at = timezone.now()
    locked.save(update_fields=("payment_method", "status", "submitted_at", "updated_at"))
    user, guest, role = actor_parts(principal)
    OrderEvent.objects.create(order=locked, from_status=Order.Status.DRAFT, to_status=next_status, actor_user=user, actor_guest=guest, actor_role=role)
    touch_order(locked)
    if next_status == Order.Status.CONFIRMED:
        from kitchen.services import create_kitchen_ticket
        create_kitchen_ticket(locked)
    if request is not None:
        record_audit(request, "ORDER_SUBMITTED", locked, metadata={"channel": locked.channel, "payment_method": payment_method, "total": locked.total})
    from notifications.services import publish_order_status
    publish_order_status(locked, next_status, actor=principal)
    return locked


def owns_order(principal, order):
    if getattr(principal, "is_guest", False):
        return bool(order.guest_session_id and order.guest_session_id == principal.guest_session_id)
    return bool(order.customer_id and order.customer_id == getattr(principal, "pk", None))


def lock_order(order):
    """Take shared-table locks before order and payment locks everywhere."""
    if order.table_session_id:
        from tables_qr.models import TableSession
        TableSession.objects.select_for_update().get(pk=order.table_session_id)
    return Order.objects.select_for_update().get(pk=order.pk)


@transaction.atomic
def handoff(order, action, version, principal, request):
    if principal.role not in {User.Role.ADMIN, User.Role.CASHIER}:
        raise DomainError("PERMISSION_DENIED", "A cashier or administrator is required.", status_code=403)
    order = lock_order(order)
    if version != order.version:
        raise DomainError("VERSION_CONFLICT", "Order changed. Review the latest order.",
                          {"version": order.version}, status_code=409)
    actions = {
        "ACCEPT": (Order.Channel.DINE_IN_QR, Order.Status.PENDING, Order.Status.CONFIRMED),
        "SERVE": (Order.Channel.DINE_IN_QR, Order.Status.READY, Order.Status.SERVED),
        "COMPLETE_PICKUP": (Order.Channel.PICKUP, Order.Status.READY, Order.Status.COMPLETED),
    }
    channel, source, target = actions[action]
    if (order.channel != channel or order.status != source or
            (action == "ACCEPT" and order.payment_method != Order.PaymentMethod.CASH)):
        raise DomainError("INVALID_ORDER_TRANSITION", "Action unavailable for this ticket.")
    if channel == Order.Channel.DINE_IN_QR and (not order.table_session_id or order.table_session.status != "ACTIVE"):
        raise DomainError("TABLE_SESSION_CLOSED", "This table is no longer active.")
    if action == "COMPLETE_PICKUP":
        from payments.services import payable_balance
        if payable_balance(order):
            raise DomainError("ORDER_NOT_SETTLED", "Collect the outstanding balance first.")
    return transition_order(order, target, principal, request=request)


@transaction.atomic
def transition_order(order, new_status, principal, *, reason="", metadata=None, request=None):
    locked = lock_order(order)
    if new_status not in ALLOWED_TRANSITIONS.get(locked.status, set()):
        raise DomainError("INVALID_ORDER_TRANSITION", f"Cannot move order from {locked.status} to {new_status}.")
    if new_status == Order.Status.CANCELLED:
        release_order_stock(locked)
        locked.cancelled_at = timezone.now()
        locked.cancellation_reason = reason
        locked.save(update_fields=("cancelled_at", "cancellation_reason"))
    if new_status == Order.Status.COMPLETED:
        consume_order_stock(locked)
        locked.completed_at = timezone.now()
        locked.save(update_fields=("completed_at",))
    old_status = locked.status
    locked.status = new_status
    locked.save(update_fields=("status", "updated_at"))
    user, guest, role = actor_parts(principal)
    OrderEvent.objects.create(
        order=locked,
        from_status=old_status,
        to_status=new_status,
        actor_user=user,
        actor_guest=guest,
        actor_role=role,
        reason=reason,
        metadata=metadata or {},
    )
    touch_order(locked)
    from kitchen.services import create_kitchen_ticket, sync_kitchen_ticket
    if new_status == Order.Status.CONFIRMED and getattr(locked, "kitchen_ticket", None) is None:
        create_kitchen_ticket(locked)
    sync_kitchen_ticket(locked)
    from delivery.services import sync_delivery_details
    sync_delivery_details(locked)
    if request is not None:
        record_audit(request, "ORDER_STATUS_CHANGED", locked, reason=reason, metadata={"from": old_status, "to": new_status})
    from notifications.services import publish_order_status
    publish_order_status(locked, new_status, actor=principal)
    return locked


@transaction.atomic
def cancel_order(order, principal, *, reason="", request=None):
    locked = lock_order(order)
    if locked.status in {Order.Status.COMPLETED, Order.Status.CANCELLED}:
        raise DomainError("INVALID_ORDER_TRANSITION", "This order is already final.")
    is_staff = is_operational_staff(principal) and principal.role in {User.Role.ADMIN, User.Role.CASHIER}
    if not is_staff:
        if locked.status != Order.Status.PENDING:
            raise DomainError("CANCELLATION_NOT_ALLOWED", "Customers can cancel only pending orders.")
        if not owns_order(principal, locked):
            raise DomainError("PERMISSION_DENIED", "You cannot cancel this order.", status_code=403)
    elif principal.role == User.Role.CASHIER and locked.status not in {Order.Status.PENDING, Order.Status.CONFIRMED, Order.Status.PREPARING}:
        raise DomainError("PERMISSION_DENIED", "Cashiers cannot cancel this order.", status_code=403)
    if is_staff and not reason:
        raise DomainError("REASON_REQUIRED", "A cancellation reason is required.")
    from payments.services import settled_amount
    if settled_amount(locked) > 0:
        raise DomainError("ORDER_HAS_PAYMENT", "Refund settled payments before cancelling this order.")
    return transition_order(locked, Order.Status.CANCELLED, principal, reason=reason, request=request)
