import json
from unittest.mock import patch
from urllib.error import URLError

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.models import Category, MenuItem
from notifications.models import Device, Notification, NotificationDispatch
from notifications.services import _dispatch_expo, create_notification
from users.models import User


def guest_client():
    client = APIClient()
    response = client.post("/api/v1/auth/guest-sessions", {}, format="json")
    assert response.status_code == 201
    client.credentials(HTTP_X_GUEST_TOKEN=response.data["token"])
    return client, response.data["token"]


@pytest.mark.django_db
def test_guest_sees_only_own_order_notification():
    category = Category.objects.create(name="Tea", name_mm="လက်ဖက်ရည်")
    item = MenuItem.objects.create(category=category, name="Milk Tea", name_mm="နို့လက်ဖက်ရည်", base_price=1500, stock_quantity=5, available_channels=["PICKUP"])
    client, _token = guest_client()
    created = client.post(
        "/api/v1/orders",
        {"channel": "PICKUP", "items": [{"menu_item_id": item.pk, "quantity": 1}], "payment_method": "CASH"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="44444444-4444-4444-4444-444444444444",
    )
    assert created.status_code == 201, created.data

    inbox = client.get("/api/v1/notifications")
    assert inbox.status_code == 200
    assert inbox.data["unread_count"] >= 1
    assert any(entry["kind"] == "ORDER_STATUS" for entry in inbox.data["results"])

    other = APIClient()
    stranger = User.objects.create_user("stranger@example.com", "StrongPass123!", full_name="Stranger", role=User.Role.CUSTOMER)
    other.force_authenticate(stranger)
    hidden = other.get("/api/v1/notifications")
    assert hidden.data["unread_count"] == 0
    note_id = inbox.data["results"][0]["id"]
    missing = other.post(f"/api/v1/notifications/{note_id}/read", {}, format="json")
    assert missing.status_code == 404


@pytest.mark.django_db
def test_device_registration_moves_to_the_signed_in_user():
    client, token = guest_client()
    registered = client.post(
        "/api/v1/notifications/devices",
        {"platform": "web", "installation_id": "install-1", "expo_push_token": ""},
        format="json",
    )
    assert registered.status_code == 200, registered.data
    device = Device.objects.get(installation_id="install-1")
    assert device.guest_session_id is not None
    assert device.user_id is None

    user = User.objects.create_user("owner@example.com", "StrongPass123!", full_name="Owner", role=User.Role.CUSTOMER)
    account = APIClient()
    account.force_authenticate(user)
    moved = account.post(
        "/api/v1/notifications/devices",
        {"platform": "android", "installation_id": "install-1", "expo_push_token": "ExponentPushToken[abc]"},
        format="json",
    )
    assert moved.status_code == 200
    device.refresh_from_db()
    assert device.user_id == user.pk
    assert device.guest_session_id is None
    assert device.platform == "android"
    assert token

    disabled = account.post(
        "/api/v1/notifications/devices",
        {"platform": "android", "installation_id": "install-1", "enabled": False},
        format="json",
    )
    assert disabled.status_code == 200
    device.refresh_from_db()
    assert device.enabled is False
    assert device.expo_push_token == ""


@pytest.mark.django_db
@override_settings(EXPO_PUSH_URL="https://exp.host/--/api/v2/push/send", EXPO_ACCESS_TOKEN="")
def test_expo_dispatch_records_success_and_failure():
    user = User.objects.create_user("push@example.com", "StrongPass123!", full_name="Push", role=User.Role.CUSTOMER)
    device = Device.objects.create(user=user, platform="android", installation_id="phone-1", expo_push_token="ExponentPushToken[phone]")
    note = create_notification(user=user, title="Ready", body="Order is ready", kind="ORDER_STATUS", data={"href": "/orders"})
    assert note.push_status == Notification.PushStatus.QUEUED

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"data": [{"status": "ok", "id": "ticket-1"}]}).encode()

    with patch("notifications.services.urllib.request.urlopen", return_value=Response()):
        _dispatch_expo(note.pk, [device.pk])
    note.refresh_from_db()
    assert note.push_status == Notification.PushStatus.SENT
    assert NotificationDispatch.objects.get(notification=note).provider_id == "ticket-1"

    with patch("notifications.services.urllib.request.urlopen", side_effect=URLError("down")):
        _dispatch_expo(note.pk, [device.pk])
    note.refresh_from_db()
    assert note.push_status == Notification.PushStatus.FAILED
    assert NotificationDispatch.objects.filter(notification=note, status="FAILED").exists()
    device.user = User.objects.create_user("next@example.com")
    device.save()
    with patch("notifications.services.urllib.request.urlopen") as send:
        _dispatch_expo(note.pk, [device.pk])
        send.assert_not_called()


@pytest.mark.django_db
def test_mark_all_read():
    user = User.objects.create_user("reader@example.com", "StrongPass123!", full_name="Reader", role=User.Role.ADMIN)
    create_notification(user=user, title="One", body="Body", kind="ACCOUNT", data={})
    create_notification(user=user, title="Two", body="Body", kind="ACCOUNT", data={})
    client = APIClient()
    client.force_authenticate(user)
    cleared = client.post("/api/v1/notifications/read-all", {}, format="json")
    assert cleared.status_code == 200
    assert cleared.data["updated"] == 2
    assert Notification.objects.filter(recipient_user=user, read_at__isnull=False).count() == 2
    assert timezone.now()
