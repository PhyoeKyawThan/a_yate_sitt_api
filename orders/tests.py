import io
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection, connections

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
    path = f"/api/v1/admin/payment-proofs/{uploaded.data['id']}/approve"
    replay = admin_client.post(path, {"note": "Matched statement"}, format="json",
                               HTTP_IDEMPOTENCY_KEY="66666666-6666-6666-6666-666666666666")
    assert replay.status_code == 200
    conflict = admin_client.post(path, {"note": "Matched statement"}, format="json",
                                 HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert conflict.status_code == 400 and conflict.data["code"] == "PROOF_ALREADY_REVIEWED"
    assert KitchenTicket.objects.filter(order_id=order_id).count() == 1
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
    companion = guest_client()
    assert companion.post("/api/v1/table-sessions/join", qr.data, format="json").status_code == 200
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
    url = f"/api/v1/orders/{order_id}"
    assert guest.get(url).data["can_cancel"]
    assert not companion.get(url).data["can_cancel"]
    assert companion.post(url + "/cancel", {}, format="json").status_code == 403

    def action(name, version, key):
        return cashier_client.post(url + "/handoff", {"action": name, "version": version}, format="json", HTTP_IDEMPOTENCY_KEY=key)

    def pay(amount, key):
        return cashier_client.post(url + "/cash-payments", {"amount": amount, "shift_id": shift.data["id"]},
                                   format="json", HTTP_IDEMPOTENCY_KEY=key)

    def close():
        return cashier_client.post(f"/api/v1/admin/table-sessions/{session_id}/close", {}, format="json")

    assert pay(5000, "too-early").data["code"] == "ACCEPTANCE_REQUIRED"
    assert not KitchenTicket.objects.filter(order_id=order_id).exists()
    assert guest.post(url + "/handoff", {}, format="json").status_code == 403
    assert action("ACCEPT", 999, "stale").status_code == 409
    accepted = action("ACCEPT", submitted.data["version"], "accept")
    assert accepted.data["status"] == Order.Status.CONFIRMED
    assert accepted.data["payable_balance"] == 5000
    assert action("ACCEPT", submitted.data["version"], "accept").status_code == 200
    ticket = KitchenTicket.objects.get(order_id=order_id)
    assert pay(2000, "part-one").status_code == 201
    assert pay(2000, "part-one").status_code == 201
    assert close().data["code"] == "TABLE_NOT_SETTLED"
    assert pay(3000, "part-two").status_code == 201
    assert close().data["code"] == "TABLE_NOT_SERVED"
    for expected in ["PREPARING", "READY"]:
        ticket.refresh_from_db()
        advanced = cashier_client.post(f"/api/v1/kitchen/tickets/{ticket.pk}/advance", {"version": ticket.version}, format="json")
        assert advanced.data["status"] == expected
    latest = cashier_client.get(url).data
    assert action("SERVE", latest["version"], "serve").data["status"] == "SERVED"
    assert close().status_code == 200
    assert close().status_code == 400
    assert cashier_client.get(url).data["status"] == "COMPLETED"
    assert cashier_client.get(url + "/receipt").data["order"]["payable_balance"] == 0
    assert companion.get(url + "/receipt").data["order"]["status"] == "COMPLETED"
    assert companion.get(f"/api/v1/table-sessions/{session_id}").data["status"] == "CLOSED"
    assert guest_client().get(url + "/receipt").status_code == 403
    assert cashier_client.get("/api/v1/orders").data[0]["payable_balance"] == 0
    assert cashier_client.get("/api/v1/shifts/current").data["expected_cash_now"] == 5000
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


@pytest.mark.django_db
def test_paid_pickup_completion_and_wallet_gate():
    client = APIClient()
    client.force_authenticate(User.objects.create_user("handoff@example.com", role=User.Role.CASHIER))
    order = Order.objects.create(channel="PICKUP", status="READY", total=100, payment_method="CASH")
    url = f"/api/v1/orders/{order.pk}"
    def complete(key):
        order.refresh_from_db()
        return client.post(url + "/handoff", {"action": "COMPLETE_PICKUP", "version": order.version},
                           format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert complete("early").data["code"] == "ORDER_NOT_SETTLED"
    shift = client.post("/api/v1/shifts/open", {"opening_float": 0}, format="json")
    assert client.post(url + "/cash-payments", {"amount": 100, "shift_id": shift.data["id"]},
                       format="json", HTTP_IDEMPOTENCY_KEY="settle").status_code == 201
    assert complete("finish").data["status"] == "COMPLETED"
    assert complete("again").status_code == 400
    online = Order.objects.create(channel="DINE_IN_QR", status="PENDING", total=100, payment_method="KPAY")
    denied = client.post(f"/api/v1/orders/{online.pk}/handoff", {"action": "ACCEPT", "version": online.version},
                         format="json", HTTP_IDEMPOTENCY_KEY="bypass")
    assert denied.status_code == 400 and not KitchenTicket.objects.filter(order=online).exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_last_serving_and_kitchen_version():
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    item = make_item(stock=1)
    clients = [guest_client(), guest_client()]
    barrier = Barrier(2, timeout=10)

    def request(client):
        try:
            barrier.wait()
            return client.post(path, payload, format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4())).status_code
        finally:
            connections.close_all()

    path = "/api/v1/orders"
    payload = {"channel": "PICKUP", "payment_method": "CASH",
               "items": [{"menu_item_id": item.pk, "quantity": 1}]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(request, clients)) == [201, 400]
        item.refresh_from_db()
        assert item.stock_quantity == 0 and Order.objects.count() == 1
        ticket = KitchenTicket.objects.get()
        path = f"/api/v1/kitchen/tickets/{ticket.pk}/advance"
        payload = {"version": ticket.version}
        staff = [APIClient(), APIClient()]
        for i, client in enumerate(staff):
            client.force_authenticate(User.objects.create_user(f"cook{i}@example.com", role=User.Role.KITCHEN))
        assert sorted(pool.map(request, staff)) == [200, 409]
        ticket.refresh_from_db()
        assert ticket.status == KitchenTicket.Status.PREPARING
