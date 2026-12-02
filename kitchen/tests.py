import pytest
from rest_framework.test import APIClient

from catalog.models import Category, MenuItem
from orders.models import Order
from users.models import User


def create_confirmed_pickup():
    category = Category.objects.create(name="Rice", name_mm="ထမင်း")
    item = MenuItem.objects.create(
        category=category,
        name="Chicken Rice",
        name_mm="ကြက်သားထမင်း",
        base_price=5000,
        stock_quantity=20,
        available_channels=["PICKUP"],
    )
    guest = APIClient()
    session = guest.post("/api/v1/auth/guest-sessions", {}, format="json")
    guest.credentials(HTTP_X_GUEST_TOKEN=session.data["token"])
    created = guest.post(
        "/api/v1/orders",
        {
            "channel": "PICKUP",
            "items": [{"menu_item_id": item.pk, "quantity": 1, "notes": "Less salt"}],
            "payment_method": "CASH",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    )
    assert created.status_code == 201, created.data
    return Order.objects.get(pk=created.data["id"])


@pytest.mark.django_db
def test_kitchen_ticket_list_serializes_order_and_items():
    order = create_confirmed_pickup()
    staff = User.objects.create_user("kitchen@example.com", "StrongPass123!", full_name="Kitchen", role=User.Role.KITCHEN)
    client = APIClient()
    client.force_authenticate(staff)

    response = client.get("/api/v1/kitchen/tickets")

    assert response.status_code == 200, response.data
    ticket = response.data[0]
    assert ticket["order_id"] == order.pk
    assert ticket["status"] == "NEW"
    assert ticket["channel"] == "PICKUP"
    assert ticket["items"] == [{
        "id": order.kitchen_ticket.items.get().pk,
        "name": "Chicken Rice",
        "quantity": 1,
        "notes": "Less salt",
        "selections": [],
        "station": "",
    }]


@pytest.mark.django_db
def test_kitchen_ticket_advances_order_and_rejects_stale_version():
    order = create_confirmed_pickup()
    staff = User.objects.create_user("kitchen@example.com", "StrongPass123!", full_name="Kitchen", role=User.Role.KITCHEN)
    client = APIClient()
    client.force_authenticate(staff)
    ticket = order.kitchen_ticket

    stale = client.post(f"/api/v1/kitchen/tickets/{ticket.pk}/advance", {"version": 999}, format="json")
    assert stale.status_code == 409
    assert stale.data["code"] == "VERSION_CONFLICT"

    preparing = client.post(f"/api/v1/kitchen/tickets/{ticket.pk}/advance", {"version": ticket.version}, format="json")
    assert preparing.status_code == 200, preparing.data
    assert preparing.data["status"] == "PREPARING"
    assert Order.objects.get(pk=order.pk).status == Order.Status.PREPARING

    ready = client.post(f"/api/v1/kitchen/tickets/{ticket.pk}/advance", {"version": preparing.data["version"]}, format="json")
    assert ready.status_code == 200, ready.data
    assert ready.data["status"] == "READY"
    assert Order.objects.get(pk=order.pk).status == Order.Status.READY
