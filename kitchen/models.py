from django.db import models


class KitchenTicket(models.Model):
    class Status(models.TextChoices):
        NEW = "NEW", "New"
        PREPARING = "PREPARING", "Preparing"
        READY = "READY", "Ready"
        SERVED = "SERVED", "Served"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    order = models.OneToOneField("orders.Order", on_delete=models.PROTECT, related_name="kitchen_ticket")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    station = models.CharField(max_length=50, blank=True)
    notes = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at",)
        indexes = (models.Index(fields=("status", "created_at")),)

    def __str__(self):
        return f"Kitchen ticket #{self.pk}"


class KitchenTicketItem(models.Model):
    ticket = models.ForeignKey(KitchenTicket, on_delete=models.CASCADE, related_name="items")
    order_item = models.OneToOneField("orders.OrderItem", on_delete=models.PROTECT, related_name="kitchen_item")
    name = models.CharField(max_length=150)
    quantity = models.PositiveIntegerField()
    notes = models.TextField(blank=True)
    selections = models.JSONField(default=list)
    station = models.CharField(max_length=50, blank=True)

    class Meta:
        ordering = ("id",)
