import json
import logging
import urllib.error
import urllib.request

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from notifications.models import Device, Notification, NotificationDispatch
from users.models import User

logger = logging.getLogger(__name__)

EXPO_TOKEN_PREFIXES = ("ExponentPushToken[", "ExpoPushToken[")

CUSTOMER_COPY = {
    "PENDING": ("Order received", "Order #{id} is pending."),
    "AWAITING_PAYMENT_REVIEW": ("Payment review", "Order #{id} is waiting for payment review."),
    "CONFIRMED": ("Order confirmed", "Order #{id} is confirmed and heading to the kitchen."),
    "PREPARING": ("In the kitchen", "Order #{id} is being prepared."),
    "READY": ("Order ready", "Order #{id} is ready."),
    "SERVED": ("Order served", "Order #{id} has been served."),
    "OUT_FOR_DELIVERY": ("On the way", "Order #{id} is out for delivery."),
    "COMPLETED": ("Order complete", "Order #{id} is complete. Thank you."),
    "CANCELLED": ("Order cancelled", "Order #{id} was cancelled."),
}

STAFF_BY_STATUS = {
    "PENDING": (["ADMIN", "CASHIER"], "Ticket submitted", "Order #{id} is waiting at the counter.", "/(staff)/orders"),
    "AWAITING_PAYMENT_REVIEW": (["ADMIN"], "Payment review", "Order #{id} is waiting for payment review.", "/(staff)/payments"),
    "CONFIRMED": (["ADMIN", "KITCHEN"], "New kitchen order", "Order #{id} is confirmed.", "/(staff)/kitchen"),
    "READY": (["ADMIN", "CASHIER"], "Order ready", "Order #{id} is ready to hand off.", "/(staff)/orders"),
    "OUT_FOR_DELIVERY": (["ADMIN"], "Out for delivery", "Order #{id} is out for delivery.", "/(staff)/delivery"),
    "CANCELLED": (["ADMIN", "CASHIER"], "Order cancelled", "Order #{id} was cancelled.", "/(staff)/orders"),
}


def recipient_queryset(notification):
    devices = Device.objects.filter(enabled=True)
    if notification.recipient_user_id:
        return devices.filter(user_id=notification.recipient_user_id)
    return devices.filter(guest_session_id=notification.recipient_guest_id)


def is_expo_token(token):
    return bool(token) and token.startswith(EXPO_TOKEN_PREFIXES)


def create_notification(*, user=None, guest=None, title, body, kind, data=None):
    if (user is None) == (guest is None):
        raise ValueError("A notification needs exactly one recipient")
    notification = Notification.objects.create(
        recipient_user=user,
        recipient_guest=guest,
        title=title[:140],
        body=body,
        kind=kind,
        data=data or {},
    )
    devices = [] if settings.CLIENT_DEMO else list(recipient_queryset(notification))
    expo_devices = [device for device in devices if device.platform != Device.Platform.WEB and is_expo_token(device.expo_push_token)]
    if not expo_devices:
        notification.push_status = Notification.PushStatus.INBOX
        notification.save(update_fields=("push_status",))
        return notification

    notification_id = notification.pk
    device_ids = [device.pk for device in expo_devices]

    def send():
        _dispatch_expo(notification_id, device_ids)

    transaction.on_commit(send)
    return notification


def notify_users(users, *, title, body, kind, data=None, exclude_user_id=None):
    seen = set()
    created = []
    for user in users:
        if user is None or user.pk in seen or user.pk == exclude_user_id or not user.is_active:
            continue
        seen.add(user.pk)
        created.append(create_notification(user=user, title=title, body=body, kind=kind, data=data))
    return created


def notify_guests(guests, *, title, body, kind, data=None):
    seen = set()
    created = []
    for guest in guests:
        if guest is None or guest.pk in seen:
            continue
        seen.add(guest.pk)
        created.append(create_notification(guest=guest, title=title, body=body, kind=kind, data=data))
    return created


def notify_roles(roles, *, title, body, kind, data=None, exclude_user_id=None):
    users = User.objects.filter(role__in=roles, is_active=True)
    return notify_users(users, title=title, body=body, kind=kind, data=data, exclude_user_id=exclude_user_id)


def order_party(order):
    users = []
    guests = []
    if order.table_session_id:
        memberships = order.table_session.memberships.filter(left_at__isnull=True)
        for membership in memberships:
            if membership.user_id:
                users.append(membership.user)
            elif membership.guest_session_id:
                guests.append(membership.guest_session)
    if order.customer_id and all(user.pk != order.customer_id for user in users):
        users.append(order.customer)
    if order.guest_session_id and all(guest.pk != order.guest_session_id for guest in guests):
        guests.append(order.guest_session)
    return users, guests


def publish_order_status(order, status, *, actor=None):
    title, body = CUSTOMER_COPY.get(status, ("Order update", "Order #{id} changed."))
    text = {"id": order.pk}
    href = f"/(customer)/order/{order.pk}"
    data = {"kind": "ORDER_STATUS", "order_id": order.pk, "status": status, "href": href}
    users, guests = order_party(order)
    notify_users(users, title=title.format(**text), body=body.format(**text), kind="ORDER_STATUS", data=data)
    notify_guests(guests, title=title.format(**text), body=body.format(**text), kind="ORDER_STATUS", data=data)
    staff = STAFF_BY_STATUS.get(status)
    if status == "READY" and order.channel == "DELIVERY":
        staff = (["ADMIN"], "Ready for dispatch", "Order #{id} can be dispatched.", "/(staff)/delivery")
    if staff is None:
        return
    roles, staff_title, staff_body, staff_href = staff
    exclude = getattr(actor, "pk", None)
    notify_roles(
        roles,
        title=staff_title.format(**text),
        body=staff_body.format(**text),
        kind="STAFF_ORDER",
        data={"kind": "STAFF_ORDER", "order_id": order.pk, "status": status, "href": staff_href},
        exclude_user_id=exclude,
    )


def notify_payment_proof(order):
    text = {"id": order.pk}
    notify_roles(
        ["ADMIN"],
        title="Payment proof to review",
        body=f"Order #{order.pk} has a new payment screenshot.",
        kind="PAYMENT_PROOF",
        data={"kind": "PAYMENT_PROOF", "order_id": order.pk, "href": "/(staff)/payments"},
    )
    if order.status != "AWAITING_PAYMENT_REVIEW":
        return
    users, guests = order_party(order)
    title = "Payment screenshot received"
    body = "Order #{id} is in review.".format(**text)
    data = {"kind": "PAYMENT_PROOF", "order_id": order.pk, "href": f"/(customer)/order/{order.pk}"}
    notify_users(users, title=title, body=body, kind="PAYMENT_PROOF", data=data)
    notify_guests(guests, title=title, body=body, kind="PAYMENT_PROOF", data=data)


def _dispatch_expo(notification_id, device_ids):
    notification = Notification.objects.filter(pk=notification_id).first()
    if notification is None:
        return
    # A shared handset may have changed owners between commit and dispatch.
    devices = [d for d in recipient_queryset(notification).filter(pk__in=device_ids)
               if d.platform != Device.Platform.WEB and is_expo_token(d.expo_push_token)]
    if not devices:
        return
    messages = [
        {
            "to": device.expo_push_token,
            "title": notification.title,
            "body": notification.body,
            "sound": "default",
            "channelId": "orders",
            "data": {**notification.data, "notification_id": notification.pk},
        }
        for device in devices
    ]
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if settings.EXPO_ACCESS_TOKEN:
        headers["Authorization"] = f"Bearer {settings.EXPO_ACCESS_TOKEN}"
    request = urllib.request.Request(
        settings.EXPO_PUSH_URL,
        data=json.dumps(messages).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        logger.warning("Expo push failed for notification %s", notification.pk)
        for device in devices:
            NotificationDispatch.objects.create(notification=notification, device=device, status=NotificationDispatch.Status.FAILED, detail=str(exc)[:500])
        notification.push_status = Notification.PushStatus.FAILED
        notification.save(update_fields=("push_status",))
        return

    tickets = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(tickets, list):
        tickets = []
    sent = 0
    for device, ticket in zip(devices, tickets or [{}] * len(devices)):
        status = ticket.get("status") if isinstance(ticket, dict) else None
        if status == "ok":
            sent += 1
            NotificationDispatch.objects.create(
                notification=notification,
                device=device,
                status=NotificationDispatch.Status.SENT,
                provider_id=str(ticket.get("id", ""))[:120],
            )
        else:
            message = ""
            if isinstance(ticket, dict):
                message = str(ticket.get("message") or ticket.get("details") or "Expo push rejected the token")
            NotificationDispatch.objects.create(
                notification=notification,
                device=device,
                status=NotificationDispatch.Status.FAILED,
                detail=message[:500],
            )
    notification.push_status = Notification.PushStatus.SENT if sent else Notification.PushStatus.FAILED
    notification.save(update_fields=("push_status",))


def mark_read(notification):
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=("read_at",))
    return notification
