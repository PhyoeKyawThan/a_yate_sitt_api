from django.db import transaction
from django.db.models import Count, F, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from common.idempotency import DomainError
from operations.models import CashMovement, Receipt, RestaurantProfile, Shift
from orders.models import Order, OrderItem
from payments.models import Payment, Refund
from users.models import User


def get_restaurant_profile():
    profile, _ = RestaurantProfile.objects.get_or_create(pk=1)
    return profile


@transaction.atomic
def open_shift(cashier, opening_float):
    if cashier.role not in {User.Role.ADMIN, User.Role.CASHIER}:
        raise DomainError("PERMISSION_DENIED", "Only admins and cashiers can open shifts.", status_code=403)
    if Shift.objects.filter(cashier=cashier, status=Shift.Status.OPEN).exists():
        raise DomainError("SHIFT_ALREADY_OPEN", "This cashier already has an open shift.")
    return Shift.objects.create(cashier=cashier, opening_float=int(opening_float))


def get_current_shift(cashier):
    return Shift.objects.filter(cashier=cashier, status=Shift.Status.OPEN).first()


@transaction.atomic
def add_cash_movement(shift, kind, amount, reason, actor):
    shift = Shift.objects.select_for_update().get(pk=shift.pk)
    if shift.status != Shift.Status.OPEN:
        raise DomainError("SHIFT_NOT_OPEN", "Shift is not open.")
    if int(amount) < 0 or not reason:
        raise DomainError("INVALID_CASH_MOVEMENT", "Amount and reason are required.")
    return CashMovement.objects.create(shift=shift, kind=kind, amount=int(amount), reason=reason, created_by=actor)


def calculate_expected_cash(shift):
    cash_payments = Payment.objects.filter(shift=shift, method=Payment.Method.CASH).exclude(status__in={Payment.Status.VOID, Payment.Status.REJECTED, Payment.Status.PENDING, Payment.Status.AWAITING_REVIEW})
    received = cash_payments.aggregate(total=Sum("amount"))["total"] or 0
    refunded = Refund.objects.filter(payment__in=cash_payments, status=Refund.Status.COMPLETED).aggregate(total=Sum("amount"))["total"] or 0
    paid_in = shift.cash_movements.filter(kind=CashMovement.Kind.PAID_IN).aggregate(total=Sum("amount"))["total"] or 0
    paid_out = shift.cash_movements.filter(kind=CashMovement.Kind.PAID_OUT).aggregate(total=Sum("amount"))["total"] or 0
    drops = shift.cash_movements.filter(kind=CashMovement.Kind.CASH_DROP).aggregate(total=Sum("amount"))["total"] or 0
    adjustments = shift.cash_movements.filter(kind=CashMovement.Kind.ADJUSTMENT).aggregate(total=Sum("amount"))["total"] or 0
    return shift.opening_float + received + paid_in - refunded - paid_out - drops + adjustments


@transaction.atomic
def close_shift(shift, counted_cash, note=""):
    shift = Shift.objects.select_for_update().get(pk=shift.pk)
    if shift.status != Shift.Status.OPEN:
        raise DomainError("SHIFT_NOT_OPEN", "Shift is already closed.")
    shift.expected_cash = calculate_expected_cash(shift)
    shift.counted_cash = int(counted_cash)
    shift.variance = shift.counted_cash - shift.expected_cash
    shift.status = Shift.Status.CLOSED
    shift.closed_at = timezone.now()
    shift.note = note
    shift.save(update_fields=("expected_cash", "counted_cash", "variance", "status", "closed_at", "note"))
    return shift


def ensure_receipt(order):
    if order.status == Order.Status.DRAFT:
        raise DomainError("RECEIPT_NOT_AVAILABLE", "Draft orders do not have receipts.")
    receipt = getattr(order, "receipt", None)
    if receipt:
        return receipt
    profile = get_restaurant_profile()
    date_part = timezone.localdate().strftime("%Y%m%d")
    number = f"{profile.receipt_prefix}-{date_part}-{order.pk:06d}"
    receipt, _ = Receipt.objects.get_or_create(order=order, defaults={"number": number})
    return receipt


def sales_report(date_from=None, date_to=None):
    queryset = Order.objects.exclude(status__in={Order.Status.DRAFT, Order.Status.CANCELLED})
    if date_from:
        queryset = queryset.filter(created_at__date__gte=date_from)
    if date_to:
        queryset = queryset.filter(created_at__date__lte=date_to)
    totals = queryset.aggregate(order_count=Count("id"), gross_sales=Sum("total"))
    payment_breakdown = []
    payment_values = Payment.objects.filter(order__in=queryset).exclude(status__in={Payment.Status.VOID, Payment.Status.REJECTED, Payment.Status.PENDING, Payment.Status.AWAITING_REVIEW}).values("method", "status").annotate(total=Sum("amount"), count=Count("id")).order_by("method", "status")
    for row in payment_values:
        payment_breakdown.append(dict(row))
    top_items = []
    item_values = OrderItem.objects.filter(order__in=queryset).values("name_snapshot").annotate(quantity=Sum("quantity"), revenue=Sum("line_total")).order_by("-quantity")[:10]
    for row in item_values:
        top_items.append(dict(row))
    daily = []
    daily_values = queryset.annotate(day=TruncDate("created_at")).values("day").annotate(order_count=Count("id"), sales=Sum("total")).order_by("day")
    for row in daily_values:
        daily.append(dict(row))
    return {
        "order_count": totals["order_count"] or 0,
        "gross_sales": totals["gross_sales"] or 0,
        "payment_breakdown": payment_breakdown,
        "top_items": top_items,
        "daily": daily,
    }
