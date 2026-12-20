from django.db import transaction

from common.idempotency import DomainError
from delivery.models import DeliveryDetails
from orders.models import Order
from orders.services import transition_order
from users.models import User


def create_delivery_details(order, profile, data):
    if profile is None:
        raise DomainError("ACCOUNT_NOT_APPROVED", "Delivery requires an approved customer profile.", status_code=403)
    if order.channel != Order.Channel.DELIVERY:
        raise DomainError("INVALID_CHANNEL", "Delivery details require a delivery order.")
    required = ("contact_name", "phone", "address")
    if any(not data.get(field) for field in required):
        raise DomainError("DELIVERY_DETAILS_REQUIRED", "Contact name, phone, and address are required.")
    return DeliveryDetails.objects.create(
        order=order,
        customer_profile=profile,
        contact_name=data["contact_name"][:150],
        phone=data["phone"][:30],
        address=data["address"],
        landmark=data.get("landmark", "")[:200],
        notes=data.get("notes", "")[:500],
    )


def sync_delivery_details(order):
    details = getattr(order, "delivery_details", None)
    if details is None:
        return None
    status_map = {
        Order.Status.OUT_FOR_DELIVERY: DeliveryDetails.Status.OUT_FOR_DELIVERY,
        Order.Status.COMPLETED: DeliveryDetails.Status.COMPLETED,
        Order.Status.CANCELLED: DeliveryDetails.Status.CANCELLED,
    }
    next_status = status_map.get(order.status)
    if next_status and details.status != next_status:
        details.status = next_status
        details.save(update_fields=("status", "updated_at"))
    return details


@transaction.atomic
def update_delivery_status(order, new_status, admin, request=None):
    if admin.role != User.Role.ADMIN:
        raise DomainError("PERMISSION_DENIED", "Only admins can update delivery fulfillment.", status_code=403)
    order = Order.objects.select_for_update().get(pk=order.pk)
    details = getattr(order, "delivery_details", None)
    if details is None:
        raise DomainError("DELIVERY_NOT_FOUND", "Delivery details not found.")
    if new_status == DeliveryDetails.Status.OUT_FOR_DELIVERY:
        if order.status != Order.Status.READY:
            raise DomainError("INVALID_ORDER_TRANSITION", "Order must be ready before delivery dispatch.")
        order = transition_order(order, Order.Status.OUT_FOR_DELIVERY, admin, request=request)
    elif new_status == DeliveryDetails.Status.COMPLETED:
        if order.status != Order.Status.OUT_FOR_DELIVERY:
            raise DomainError("INVALID_ORDER_TRANSITION", "Only dispatched deliveries can be completed.")
        order = transition_order(order, Order.Status.COMPLETED, admin, request=request)
    else:
        raise DomainError("INVALID_DELIVERY_STATUS", "Unsupported delivery status.")
    details.status = new_status
    details.save(update_fields=("status", "updated_at"))
    return details
