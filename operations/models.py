from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class RestaurantProfile(models.Model):
    name = models.CharField(max_length=150, default="A Yate Sit")
    name_mm = models.CharField(max_length=220, default="အရိပ်စစ်")
    phone = models.CharField(max_length=30, blank=True)
    address = models.TextField(blank=True)
    currency = models.CharField(max_length=3, default="MMK")
    opening_time = models.TimeField(null=True, blank=True)
    closing_time = models.TimeField(null=True, blank=True)
    receipt_prefix = models.CharField(max_length=10, default="AYS")
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)


class Shift(models.Model):
    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        CLOSED = "CLOSED", "Closed"

    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="shifts")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    opening_float = models.PositiveBigIntegerField(default=0)
    expected_cash = models.PositiveBigIntegerField(default=0)
    counted_cash = models.PositiveBigIntegerField(default=0)
    variance = models.IntegerField(default=0)
    note = models.TextField(blank=True)
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("cashier",), condition=models.Q(status="OPEN"), name="one_open_shift_per_cashier"),
        )
        ordering = ("-opened_at",)

    def __str__(self):
        return f"Shift #{self.pk} ({self.status})"


class CashMovement(models.Model):
    class Kind(models.TextChoices):
        PAID_IN = "PAID_IN", "Paid in"
        PAID_OUT = "PAID_OUT", "Paid out"
        CASH_DROP = "CASH_DROP", "Cash drop"
        ADJUSTMENT = "ADJUSTMENT", "Adjustment"

    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="cash_movements")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    amount = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=300)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="cash_movements")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)


class Receipt(models.Model):
    order = models.OneToOneField("orders.Order", on_delete=models.PROTECT, related_name="receipt")
    number = models.CharField(max_length=40, unique=True)
    issued_at = models.DateTimeField(auto_now_add=True)
    printed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.number
