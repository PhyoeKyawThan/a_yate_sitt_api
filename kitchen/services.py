from django.db import transaction

from common.idempotency import DomainError
from kitchen.models import KitchenTicket, KitchenTicketItem
from orders.models import Order
from orders.services import lock_order, transition_order
from users.models import User


STATUS_MAP = {
    Order.Status.CONFIRMED: KitchenTicket.Status.NEW,
    Order.Status.PREPARING: KitchenTicket.Status.PREPARING,
    Order.Status.READY: KitchenTicket.Status.READY,
    Order.Status.SERVED: KitchenTicket.Status.SERVED,
    Order.Status.COMPLETED: KitchenTicket.Status.COMPLETED,
    Order.Status.CANCELLED: KitchenTicket.Status.CANCELLED,
}


def create_kitchen_ticket(order):
    ticket, created = KitchenTicket.objects.get_or_create(order=order)
    if created:
        KitchenTicketItem.objects.bulk_create([
            KitchenTicketItem(
                ticket=ticket,
                order_item=item,
                name=item.name_snapshot,
                quantity=item.quantity,
                notes=item.notes,
                selections=[{
                    "name": selection.name,
                    "quantity": selection.quantity,
                    "kind": selection.kind,
                } for selection in item.selections.all()],
            )
            for item in order.items.select_related("menu_item").prefetch_related("selections").all()
        ])
    return ticket


def sync_kitchen_ticket(order):
    ticket = getattr(order, "kitchen_ticket", None)
    if ticket is None:
        return None
    next_status = STATUS_MAP.get(order.status)
    if next_status:
        ticket.status = next_status
        ticket.version += 1
        ticket.save(update_fields=("status", "version", "updated_at"))
    return ticket


@transaction.atomic
def advance_kitchen_ticket(ticket, principal, notes="", request=None, version=None):
    if principal.role not in {User.Role.ADMIN, User.Role.CASHIER, User.Role.KITCHEN}:
        raise DomainError("PERMISSION_DENIED", "You cannot advance kitchen tickets.", status_code=403)
    order = lock_order(ticket.order)
    ticket = KitchenTicket.objects.select_for_update().get(pk=ticket.pk)
    if version != ticket.version:
        raise DomainError("VERSION_CONFLICT", "Kitchen ticket changed. Refresh and try again.",
                          {"version": ticket.version}, status_code=409)
    if ticket.status == KitchenTicket.Status.NEW:
        next_status = Order.Status.PREPARING
    elif ticket.status == KitchenTicket.Status.PREPARING:
        next_status = Order.Status.READY
    else:
        raise DomainError("INVALID_ORDER_TRANSITION", "This kitchen ticket cannot be advanced.")
    if notes:
        ticket.notes = notes[:500]
        ticket.save(update_fields=("notes",))
    transition_order(order, next_status, principal, metadata={"ticket_id": ticket.pk}, request=request)
    ticket.refresh_from_db()
    return ticket
