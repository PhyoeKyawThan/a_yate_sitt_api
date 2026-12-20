import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from catalog.models import Category, MenuItem
from kitchen.models import KitchenTicket
from orders.models import Order
from payments.models import PaymentProof
from tables_qr.models import TableSession
from users.models import CustomerProfile, User


def make_item(stock=20):
    category = Category.objects.create(name="Rice", name_mm="ထမင်း")
    return MenuItem.objects.create(
        category=category,
        name="Chicken Rice",
        name_mm="ကြက်သားထမင်း",
        base_price=5000,
        stock_quantity=stock,
        available_channels=["DINE_IN_QR", "PICKUP", "DELIVERY"],
    )


def guest_client():
    client = APIClient()
    response = client.post("/api/v1/auth/guest-sessions", {}, format="json")
    assert response.status_code == 201
    client.credentials(HTTP_X_GUEST_TOKEN=response.data["token"])
    return client


def png_upload():
    buffer = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(buffer, format="PNG")
    buffer.seek(0)
    return SimpleUploadedFile("proof.png", buffer.read(), content_type="image/png")


@pytest.mark.django_db
def test_guest_pickup_is_idempotent_and_creates_kitchen_ticket():
    item = make_item()
    client = guest_client()
    payload = {
        "channel": "PICKUP",
        "items": [{"menu_item_id": item.pk, "quantity": 2}],
        "payment_method": "CASH",
    }
    headers = {"HTTP_IDEMPOTENCY_KEY": "11111111-1111-1111-1111-111111111111"}
    first = client.post("/api/v1/orders", payload, format="json", **headers)
    assert first.status_code == 201, first.data
    assert first.data["status"] == Order.Status.CONFIRMED
    assert first.data["total"] == 10000
    order_id = first.data["id"]
    item.refresh_from_db()
    assert item.stock_quantity == 18
    assert KitchenTicket.objects.filter(order_id=order_id).exists()

    replay = client.post("/api/v1/orders", payload, format="json", **headers)
    assert replay.status_code == 201
    assert replay.data["id"] == order_id
    assert Order.objects.count() == 1

    changed = dict(payload)
    changed["items"] = [{"menu_item_id": item.pk, "quantity": 1}]
    conflict = client.post("/api/v1/orders", changed, format="json", **headers)
    assert conflict.status_code == 409
    assert conflict.data["code"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.django_db
def test_delivery_requires_verified_approved_account():
    item = make_item()
    client = APIClient()
    user = User.objects.create_user("delivery@example.com", "StrongPass123!", full_name="Delivery", role=User.Role.CUSTOMER, phone="+9509000000000")
    CustomerProfile.objects.create(user=user)
    client.force_authenticate(user)
    payload = {
        "channel": "DELIVERY",
        "items": [{"menu_item_id": item.pk, "quantity": 1}],
        "payment_method": "CASH",
        "delivery": {"contact_name": "Delivery", "phone": "+9509000000000", "address": "Yangon"},
    }
    denied = client.post("/api/v1/orders", payload, format="json", HTTP_IDEMPOTENCY_KEY="22222222-2222-2222-2222-222222222222")
    assert denied.status_code == 403
    assert denied.data["code"] == "ACCOUNT_NOT_APPROVED"

    user.email_verified = True
    user.save(update_fields=("email_verified",))
    profile = user.customer_profile
    profile.approval_status = CustomerProfile.ApprovalStatus.APPROVED
    profile.save(update_fields=("approval_status",))
    accepted = client.post("/api/v1/orders", payload, format="json", HTTP_IDEMPOTENCY_KEY="33333333-3333-3333-3333-333333333333")
    assert accepted.status_code == 201, accepted.data
    assert accepted.data["delivery"]["address"] == "Yangon"
    assert accepted.data["delivery_fee"] == 0


@pytest.mark.django_db
def test_online_payment_proof_approval_confirms_order():
    item = make_item()
    customer = guest_client()
    created = customer.post("/api/v1/orders", {
        "channel": "PICKUP",
        "items": [{"menu_item_id": item.pk, "quantity": 1}],
        "payment_method": "KPAY",
    }, format="json", HTTP_IDEMPOTENCY_KEY="44444444-4444-4444-4444-444444444444")
    assert created.status_code == 201, created.data
    assert created.data["status"] == Order.Status.AWAITING_PAYMENT_REVIEW
    order_id = created.data["id"]

    uploaded = customer.post(f"/api/v1/orders/{order_id}/payment-proof", {
        "image": png_upload(),
        "reference": "KP-123",
        "amount": 5000,
    }, format="multipart", HTTP_IDEMPOTENCY_KEY="55555555-5555-5555-5555-555555555555")
    assert uploaded.status_code == 201, uploaded.data
    assert uploaded.data["status"] == PaymentProof.Status.PENDING_REVIEW
    assert uploaded.data["reference"] == "KP-123"

    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN, is_staff=True)
    admin_client = APIClient()
    admin_client.force_authenticate(admin)
    approved = admin_client.post(f"/api/v1/admin/payment-proofs/{uploaded.data['id']}/approve", {"note": "Matched statement"}, format="json", HTTP_IDEMPOTENCY_KEY="66666666-6666-6666-6666-666666666666")
    assert approved.status_code == 200, approved.data
    order = Order.objects.get(pk=order_id)
    assert order.status == Order.Status.CONFIRMED
    assert KitchenTicket.objects.filter(order=order).exists()


@pytest.mark.django_db
def test_shared_table_cash_settlement_and_close():
    item = make_item()
    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN, is_staff=True)
    cashier = User.objects.create_user("cashier@example.com", "StrongPass123!", full_name="Cashier", role=User.Role.CASHIER)
    admin_client = APIClient()
    admin_client.force_authenticate(admin)
    table = admin_client.post("/api/v1/admin/tables", {"label": "T01", "capacity": 4}, format="json")
    assert table.status_code == 201, table.data
    qr = admin_client.post(f"/api/v1/admin/tables/{table.data['id']}/rotate-qr", {}, format="json")
    assert qr.status_code == 200, qr.data

    guest = guest_client()
    joined = guest.post("/api/v1/table-sessions/join", {"qr_token": qr.data["qr_token"], "display_name": "Guest"}, format="json")
    assert joined.status_code == 200, joined.data
    session_id = joined.data["table_session"]["id"]
    version = joined.data["table_session"]["version"]

    added = guest.post(f"/api/v1/table-sessions/{session_id}/items", {
        "menu_item_id": item.pk,
        "quantity": 1,
        "version": version,
    }, format="json")
    assert added.status_code == 200, added.data
    session = added.data
    submitted = guest.post(f"/api/v1/table-sessions/{session_id}/submit", {
        "payment_method": "CASH",
        "version": session["version"],
    }, format="json", HTTP_IDEMPOTENCY_KEY="77777777-7777-7777-7777-777777777777")
    assert submitted.status_code == 201, submitted.data
    order_id = submitted.data["id"]
    replay = guest.post(f"/api/v1/table-sessions/{session_id}/submit", {
        "payment_method": "CASH", "version": session["version"],
    }, format="json", HTTP_IDEMPOTENCY_KEY="77777777-7777-7777-7777-777777777777")
    assert replay.status_code == 201 and replay.data["id"] == order_id
    assert submitted.data["status"] == Order.Status.PENDING

    cashier_client = APIClient()
    cashier_client.force_authenticate(cashier)
    shift = cashier_client.post("/api/v1/shifts/open", {"opening_float": 0}, format="json")
    assert shift.status_code == 201, shift.data
    paid = cashier_client.post(f"/api/v1/orders/{order_id}/cash-payments", {"amount": 5000, "shift_id": shift.data["id"]}, format="json", HTTP_IDEMPOTENCY_KEY="88888888-8888-8888-8888-888888888888")
    assert paid.status_code == 201, paid.data
    assert Order.objects.get(pk=order_id).status == Order.Status.CONFIRMED

    closed = cashier_client.post(f"/api/v1/admin/table-sessions/{session_id}/close", {}, format="json")
    assert closed.status_code == 200, closed.data
    assert TableSession.objects.get(pk=session_id).status == TableSession.Status.CLOSED


@pytest.mark.django_db
def test_customer_cancellation_releases_stock():
    item = make_item(stock=1)
    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    admin_client = APIClient()
    admin_client.force_authenticate(admin)
    table = admin_client.post("/api/v1/admin/tables", {"label": "T02", "capacity": 2}, format="json")
    qr = admin_client.post(f"/api/v1/admin/tables/{table.data['id']}/rotate-qr", {}, format="json")
    guest = guest_client()
    joined = guest.post("/api/v1/table-sessions/join", {"qr_token": qr.data["qr_token"]}, format="json")
    session_id = joined.data["table_session"]["id"]
    guest.post(f"/api/v1/table-sessions/{session_id}/items", {"menu_item_id": item.pk, "quantity": 1, "version": joined.data["table_session"]["version"]}, format="json")
    session = guest.get(f"/api/v1/table-sessions/{session_id}").data
    submitted = guest.post(f"/api/v1/table-sessions/{session_id}/submit", {"payment_method": "CASH", "version": session["version"]}, format="json", HTTP_IDEMPOTENCY_KEY="99999999-9999-9999-9999-999999999999")
    assert submitted.status_code == 201, submitted.data
    item.refresh_from_db()
    assert item.stock_quantity == 0

    cancelled = guest.post(f"/api/v1/orders/{submitted.data['id']}/cancel", {}, format="json")
    assert cancelled.status_code == 200, cancelled.data
    item.refresh_from_db()
    assert item.stock_quantity == 1


@pytest.mark.django_db
def test_submitted_table_ticket_rejects_further_item_edits():
    item = make_item()
    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    admin_client = APIClient()
    admin_client.force_authenticate(admin)
    table = admin_client.post("/api/v1/admin/tables", {"label": "T03", "capacity": 2}, format="json")
    assert table.status_code == 201, table.data
    qr = admin_client.post(f"/api/v1/admin/tables/{table.data['id']}/rotate-qr", {}, format="json")
    assert qr.status_code == 200, qr.data

    guest = guest_client()
    joined = guest.post("/api/v1/table-sessions/join", {"qr_token": qr.data["qr_token"]}, format="json")
    assert joined.status_code == 200, joined.data
    session_id = joined.data["table_session"]["id"]
    version = joined.data["table_session"]["version"]
    added = guest.post(f"/api/v1/table-sessions/{session_id}/items", {"menu_item_id": item.pk, "quantity": 1, "version": version}, format="json")
    assert added.status_code == 200, added.data
    submitted = guest.post(
        f"/api/v1/table-sessions/{session_id}/submit",
        {"payment_method": "CASH", "version": added.data["version"]},
        format="json",
        HTTP_IDEMPOTENCY_KEY="16161616-1616-1616-1616-161616161616",
    )
    assert submitted.status_code == 201, submitted.data
    current = guest.get(f"/api/v1/table-sessions/{session_id}").data

    edited = guest.post(
        f"/api/v1/table-sessions/{session_id}/items",
        {"menu_item_id": item.pk, "quantity": 1, "version": current["version"]},
        format="json",
    )

    assert edited.status_code == 400
    assert edited.data["code"] == "ORDER_NOT_EDITABLE"


@pytest.mark.django_db
def test_checkout_changed_price_is_recoverable_without_stock_loss():
    item = make_item(stock=1)
    guest = guest_client()
    payload = {"items": [{"menu_item_id": item.id}], "channel": "PICKUP", "payment_method": "CASH", "expected_total": 4000}
    response = guest.post("/api/v1/orders", payload, format="json", HTTP_IDEMPOTENCY_KEY="price-check")
    assert response.status_code == 409 and response.data["details"]["total"] == 5000
    item.refresh_from_db()
    assert item.stock_quantity == 1 and not Order.objects.exists()


@pytest.mark.django_db
def test_shared_ticket_conflict_membership_and_rotated_url(settings):
    settings.FRONTEND_BASE_URL = "https://canteen.example"
    item = make_item()
    admin = APIClient()
    admin.force_authenticate(User.objects.create_user("qr@example.com", role=User.Role.ADMIN))
    table = admin.post("/api/v1/admin/tables", {"label": "QR1"}, format="json").data
    rotate = f"/api/v1/admin/tables/{table['id']}/rotate-qr"
    first = admin.post(rotate, {}, format="json").data
    assert first["qr_url"] == settings.FRONTEND_BASE_URL + "/qr/" + first["qr_token"]
    a, b, stranger = guest_client(), guest_client(), guest_client()
    join = "/api/v1/table-sessions/join"
    ticket = a.post(join, first, format="json").data["table_session"]
    assert b.post(join, first, format="json").data["table_session"]["id"] == ticket["id"]
    admin.post(rotate, {}, format="json")
    assert stranger.post(join, first, format="json").status_code == 400
    path = f"/api/v1/table-sessions/{ticket['id']}/items"
    payload = {"menu_item_id": item.pk, "version": ticket["version"]}
    assert a.post(path, payload, format="json").status_code == 200
    conflict = b.post(path, payload, format="json")
    assert conflict.status_code == 409 and conflict.data["details"]["version"] > ticket["version"]
    assert stranger.post(path, payload, format="json").status_code == 403
