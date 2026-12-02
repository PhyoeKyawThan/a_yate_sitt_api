import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient

from catalog.models import Category, MenuItem
from orders.models import Order
from payments.models import Payment, PaymentAllocation, PaymentProof, Refund
from payments.services import payable_balance
from users.models import User


def create_pending_proof():
    category = Category.objects.create(name="Rice")
    item = MenuItem.objects.create(category=category, name="Chicken Rice", base_price=5000, stock_quantity=20, available_channels=["PICKUP"])
    guest = APIClient()
    session = guest.post("/api/v1/auth/guest-sessions", {}, format="json")
    guest.credentials(HTTP_X_GUEST_TOKEN=session.data["token"])
    created = guest.post(
        "/api/v1/orders",
        {"channel": "PICKUP", "items": [{"menu_item_id": item.pk, "quantity": 1}], "payment_method": "KPAY"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    )
    assert created.status_code == 201, created.data
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, format="PNG")
    uploaded = guest.post(
        f"/api/v1/orders/{created.data['id']}/payment-proof",
        {"image": SimpleUploadedFile("proof.png", buffer.getvalue(), content_type="image/png"), "reference": "KP-IMAGE", "amount": 5000},
        format="multipart",
        HTTP_IDEMPOTENCY_KEY="cccccccc-cccc-cccc-cccc-cccccccccccc",
    )
    assert uploaded.status_code == 201, uploaded.data
    return PaymentProof.objects.get(pk=uploaded.data["id"])


@pytest.mark.django_db
def test_payment_proof_image_requires_staff_authentication():
    proof = create_pending_proof()
    anonymous = APIClient().get(f"/api/v1/admin/payment-proofs/{proof.pk}/image")
    assert anonymous.status_code == 401

    staff = User.objects.create_user("cashier@example.com", "StrongPass123!", full_name="Cashier", role=User.Role.CASHIER)
    client = APIClient()
    client.force_authenticate(staff)
    response = client.get(f"/api/v1/admin/payment-proofs/{proof.pk}/image")

    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert b"".join(response.streaming_content).startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.django_db
def test_completed_cash_delivery_balance_can_be_settled():
    order = Order.objects.create(
        channel=Order.Channel.DELIVERY,
        status=Order.Status.COMPLETED,
        subtotal=5000,
        total=5000,
    )
    staff = User.objects.create_user("cashier@example.com", "StrongPass123!", full_name="Cashier", role=User.Role.CASHIER)
    client = APIClient()
    client.force_authenticate(staff)
    opened = client.post("/api/v1/shifts/open", {"opening_float": 0}, format="json")
    assert opened.status_code == 201, opened.data

    response = client.post(
        f"/api/v1/orders/{order.pk}/cash-payments",
        {"amount": 5000, "shift_id": opened.data["id"]},
        format="json",
        HTTP_IDEMPOTENCY_KEY="eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
    )

    assert response.status_code == 201, response.data
    order.refresh_from_db()
    assert payable_balance(order) == 0


@pytest.mark.django_db
def test_cancelled_order_cannot_accept_cash_payment():
    order = Order.objects.create(
        channel=Order.Channel.PICKUP,
        status=Order.Status.CANCELLED,
        subtotal=5000,
        total=5000,
    )
    staff = User.objects.create_user("cashier@example.com", "StrongPass123!", full_name="Cashier", role=User.Role.CASHIER)
    client = APIClient()
    client.force_authenticate(staff)
    opened = client.post("/api/v1/shifts/open", {"opening_float": 0}, format="json")
    assert opened.status_code == 201, opened.data

    response = client.post(
        f"/api/v1/orders/{order.pk}/cash-payments",
        {"amount": 5000, "shift_id": opened.data["id"]},
        format="json",
        HTTP_IDEMPOTENCY_KEY="ffffffff-ffff-ffff-ffff-ffffffffffff",
    )

    assert response.status_code == 400
    assert response.data["code"] == "ORDER_NOT_PAYABLE"


@pytest.mark.django_db
def test_payment_cannot_be_allocated_to_a_different_order():
    source = Order.objects.create(
        channel=Order.Channel.PICKUP,
        status=Order.Status.CONFIRMED,
        subtotal=5000,
        total=5000,
    )
    target = Order.objects.create(
        channel=Order.Channel.PICKUP,
        status=Order.Status.CONFIRMED,
        subtotal=5000,
        total=5000,
    )
    payment = Payment.objects.create(
        order=source,
        method=Payment.Method.KPAY,
        amount=5000,
        status=Payment.Status.APPROVED,
    )
    staff = User.objects.create_user("cashier@example.com", "StrongPass123!", full_name="Cashier", role=User.Role.CASHIER)
    client = APIClient()
    client.force_authenticate(staff)

    response = client.post(
        f"/api/v1/orders/{target.pk}/payment-allocations",
        {"payment_id": payment.pk, "amount": 1000},
        format="json",
        HTTP_IDEMPOTENCY_KEY="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    )

    assert response.status_code == 400
    assert response.data["code"] == "PAYMENT_ORDER_MISMATCH"
    assert not payment.allocations.exists()


@pytest.mark.django_db
def test_cash_payment_is_rejected_while_online_payment_is_awaiting_review():
    order = Order.objects.create(
        channel=Order.Channel.PICKUP,
        status=Order.Status.AWAITING_PAYMENT_REVIEW,
        subtotal=5000,
        total=5000,
        payment_method="KPAY",
    )
    Payment.objects.create(order=order, method=Payment.Method.KPAY, amount=5000, status=Payment.Status.AWAITING_REVIEW)
    staff = User.objects.create_user("cashier@example.com", "StrongPass123!", full_name="Cashier", role=User.Role.CASHIER)
    client = APIClient()
    client.force_authenticate(staff)
    opened = client.post("/api/v1/shifts/open", {"opening_float": 0}, format="json")
    assert opened.status_code == 201, opened.data

    response = client.post(
        f"/api/v1/orders/{order.pk}/cash-payments",
        {"amount": 5000, "shift_id": opened.data["id"]},
        format="json",
        HTTP_IDEMPOTENCY_KEY="12121212-1212-1212-1212-121212121212",
    )

    assert response.status_code == 400
    assert response.data["code"] == "ONLINE_PAYMENT_REVIEW_REQUIRED"
    assert not order.payments.filter(method=Payment.Method.CASH).exists()


@pytest.mark.django_db
def test_refund_is_idempotent_and_cannot_exceed_payment():
    order = Order.objects.create(channel=Order.Channel.PICKUP, status=Order.Status.CONFIRMED, subtotal=5000, total=5000)
    payment = Payment.objects.create(order=order, method=Payment.Method.CASH, amount=5000, status=Payment.Status.RECEIVED)
    PaymentAllocation.objects.create(payment=payment, order=order, amount=5000)
    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    client = APIClient()
    client.force_authenticate(admin)
    payload = {"payment_id": payment.pk, "amount": 4000, "reason": "Customer refund"}
    headers = {"HTTP_IDEMPOTENCY_KEY": "13131313-1313-1313-1313-131313131313"}

    first = client.post(f"/api/v1/orders/{order.pk}/refunds", payload, format="json", **headers)
    replay = client.post(f"/api/v1/orders/{order.pk}/refunds", payload, format="json", **headers)
    excessive = client.post(
        f"/api/v1/orders/{order.pk}/refunds",
        payload,
        format="json",
        HTTP_IDEMPOTENCY_KEY="14141414-1414-1414-1414-141414141414",
    )

    assert first.status_code == 201, first.data
    assert replay.status_code == 201
    assert replay.data["id"] == first.data["id"]
    assert excessive.status_code == 400
    assert excessive.data["code"] == "INVALID_REFUND_AMOUNT"
    assert Refund.objects.filter(payment=payment).count() == 1


@pytest.mark.django_db
def test_cancellation_requires_settled_payment_to_be_refunded_first():
    customer = User.objects.create_user("customer@example.com", "StrongPass123!", full_name="Customer", role=User.Role.CUSTOMER)
    order = Order.objects.create(
        channel=Order.Channel.PICKUP,
        status=Order.Status.PENDING,
        customer=customer,
        subtotal=5000,
        total=5000,
    )
    payment = Payment.objects.create(order=order, method=Payment.Method.CASH, amount=5000, status=Payment.Status.RECEIVED)
    PaymentAllocation.objects.create(payment=payment, order=order, amount=5000)
    client = APIClient()
    client.force_authenticate(customer)

    denied = client.post(f"/api/v1/orders/{order.pk}/cancel", {}, format="json")
    assert denied.status_code == 400
    assert denied.data["code"] == "ORDER_HAS_PAYMENT"

    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    admin_client = APIClient()
    admin_client.force_authenticate(admin)
    refunded = admin_client.post(
        f"/api/v1/orders/{order.pk}/refunds",
        {"payment_id": payment.pk, "amount": 5000, "reason": "Order cancelled"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="15151515-1515-1515-1515-151515151515",
    )
    assert refunded.status_code == 201, refunded.data

    cancelled = client.post(f"/api/v1/orders/{order.pk}/cancel", {}, format="json")
    assert cancelled.status_code == 200, cancelled.data
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
