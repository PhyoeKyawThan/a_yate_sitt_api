from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Order(models.Model):
    class Channel(models.TextChoices):
        DINE_IN_QR = "DINE_IN_QR", "Dine-in QR"
        PICKUP = "PICKUP", "Pickup"
        DELIVERY = "DELIVERY", "Delivery"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PENDING = "PENDING", "Pending"
        AWAITING_PAYMENT_REVIEW = "AWAITING_PAYMENT_REVIEW", "Awaiting payment review"
        CONFIRMED = "CONFIRMED", "Confirmed"
        PREPARING = "PREPARING", "Preparing"
        READY = "READY", "Ready"
        SERVED = "SERVED", "Served"
        OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY", "Out for delivery"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    class PaymentMethod(models.TextChoices):
        CASH = "CASH", "Cash"
        KPAY = "KPAY", "KPay"
        WAVEPAY = "WAVEPAY", "Wave Pay"

    channel = models.CharField(max_length=20, choices=Channel.choices)
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.DRAFT)
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="orders")
    guest_session = models.ForeignKey("users.GuestSession", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders")
    table_session = models.OneToOneField("tables_qr.TableSession", null=True, blank=True, on_delete=models.SET_NULL, related_name="draft_order")
    payment_method = models.CharField(max_length=20, choices=PaymentMethod.choices, blank=True)
    subtotal = models.PositiveBigIntegerField(default=0)
    delivery_fee = models.PositiveBigIntegerField(default=0)
    total = models.PositiveBigIntegerField(default=0)
    currency = models.CharField(max_length=3, default="MMK")
    customer_note = models.TextField(blank=True)
    cancellation_reason = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    submitted_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = (
            models.Index(fields=("status", "channel")),
            models.Index(fields=("customer", "created_at")),
            models.Index(fields=("guest_session", "created_at")),
        )

    def __str__(self):
        return f"Order #{self.pk} ({self.status})"

    def clean(self):
        if self.channel == self.Channel.DINE_IN_QR and self.table_session_id is None:
            raise ValidationError("Dine-in orders require a table session")
        if self.channel != self.Channel.DINE_IN_QR and self.table_session_id is not None:
            raise ValidationError("Only dine-in orders may have a table session")
        if self.customer_id is None and self.guest_session_id is None:
            raise ValidationError("Order requires a customer or guest session")


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    menu_item = models.ForeignKey("catalog.MenuItem", on_delete=models.PROTECT, related_name="order_items")
    name_snapshot = models.CharField(max_length=150)
    unit_price = models.PositiveBigIntegerField()
    quantity = models.PositiveIntegerField()
    line_total = models.PositiveBigIntegerField()
    notes = models.TextField(blank=True)
    added_by_membership = models.ForeignKey("tables_qr.TableMembership", null=True, blank=True, on_delete=models.SET_NULL, related_name="added_order_items")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self):
        return f"{self.quantity} x {self.name_snapshot}"


class OrderItemSelection(models.Model):
    class Kind(models.TextChoices):
        VARIANT = "VARIANT", "Variant"
        MODIFIER = "MODIFIER", "Modifier"

    order_item = models.ForeignKey(OrderItem, on_delete=models.CASCADE, related_name="selections")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    option_id = models.PositiveIntegerField()
    name = models.CharField(max_length=100)
    quantity = models.PositiveIntegerField(default=1)
    price_delta = models.IntegerField(default=0)

    class Meta:
        ordering = ("id",)


class OrderEvent(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="events")
    from_status = models.CharField(max_length=30, blank=True)
    to_status = models.CharField(max_length=30)
    actor_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="order_events")
    actor_guest = models.ForeignKey("users.GuestSession", null=True, blank=True, on_delete=models.SET_NULL, related_name="order_events")
    actor_role = models.CharField(max_length=30)
    reason = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "id")

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("Order events are append-only")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Order events cannot be deleted")


class StockReservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        RELEASED = "RELEASED", "Released"
        CONSUMED = "CONSUMED", "Consumed"

    order_item = models.OneToOneField(OrderItem, on_delete=models.CASCADE, related_name="stock_reservation")
    quantity = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)
    released_at = models.DateTimeField(null=True, blank=True)
