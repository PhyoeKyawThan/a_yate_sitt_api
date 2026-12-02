import pytest
from rest_framework.test import APIClient

from catalog.models import Category, MenuItem
from delivery.models import DeliveryDetails
from orders.models import Order
from users.models import CustomerProfile, User


def create_delivery_order():
    category = Category.objects.create(name="Rice")
    item = MenuItem.objects.create(
        category=category,
        name="Chicken Rice",
        base_price=5000,
        stock_quantity=20,
        available_channels=["DELIVERY"],
    )
    customer = User.objects.create_user(
        "delivery@example.com",
        "StrongPass123!",
        full_name="Delivery Customer",
        phone="+9509000000000",
        role=User.Role.CUSTOMER,
        email_verified=True,
    )
    CustomerProfile.objects.create(
        user=customer,
        approval_status=CustomerProfile.ApprovalStatus.APPROVED,
        default_address="123 Bahan Road, Yangon",
    )
    client = APIClient()
    client.force_authenticate(customer)
    response = client.post(
        "/api/v1/orders",
        {
            "channel": "DELIVERY",
            "items": [{"menu_item_id": item.pk, "quantity": 1}],
            "payment_method": "CASH",
            "delivery": {
                "contact_name": "Delivery Customer",
                "phone": "+9509000000000",
                "address": "123 Bahan Road, Yangon",
            },
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY="dddddddd-dddd-dddd-dddd-dddddddddddd",
    )
    assert response.status_code == 201, response.data
    return Order.objects.get(pk=response.data["id"]), client


def admin_client():
    admin = User.objects.create_user("admin@example.com", "StrongPass123!", full_name="Admin", role=User.Role.ADMIN)
    client = APIClient()
    client.force_authenticate(admin)
    return client


@pytest.mark.django_db
def test_delivery_dispatch_and_completion_require_ready_order():
    order, _ = create_delivery_order()
    client = admin_client()

    early = client.patch(f"/api/v1/admin/orders/{order.pk}/delivery-status", {"status": "OUT_FOR_DELIVERY"}, format="json")
    assert early.status_code == 400
    assert early.data["code"] == "INVALID_ORDER_TRANSITION"

    ticket = order.kitchen_ticket
    preparing = client.post(f"/api/v1/kitchen/tickets/{ticket.pk}/advance", {"version": ticket.version}, format="json")
    assert preparing.status_code == 200, preparing.data
    ready = client.post(f"/api/v1/kitchen/tickets/{ticket.pk}/advance", {"version": preparing.data["version"]}, format="json")
    assert ready.status_code == 200, ready.data

    dispatched = client.patch(f"/api/v1/admin/orders/{order.pk}/delivery-status", {"status": "OUT_FOR_DELIVERY"}, format="json")
    assert dispatched.status_code == 200, dispatched.data
    assert dispatched.data["status"] == DeliveryDetails.Status.OUT_FOR_DELIVERY
    order.refresh_from_db()
    assert order.status == Order.Status.OUT_FOR_DELIVERY

    completed = client.patch(f"/api/v1/admin/orders/{order.pk}/delivery-status", {"status": "COMPLETED"}, format="json")
    assert completed.status_code == 200, completed.data
    assert completed.data["status"] == DeliveryDetails.Status.COMPLETED
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED
    assert completed.data["order"]["payable_balance"] == order.total


@pytest.mark.django_db
def test_order_cancellation_marks_delivery_cancelled():
    order, _ = create_delivery_order()
    client = admin_client()

    cancelled = client.post(f"/api/v1/orders/{order.pk}/cancel", {"reason": "Customer requested cancellation"}, format="json")

    assert cancelled.status_code == 200, cancelled.data
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    assert order.delivery_details.status == DeliveryDetails.Status.CANCELLED
