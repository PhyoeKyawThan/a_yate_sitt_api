from django.db import models


class DeliveryDetails(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY", "Out for delivery"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    order = models.OneToOneField("orders.Order", on_delete=models.PROTECT, related_name="delivery_details")
    customer_profile = models.ForeignKey("users.CustomerProfile", on_delete=models.PROTECT, related_name="deliveries")
    contact_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=30)
    address = models.TextField()
    landmark = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"Delivery for order #{self.order_id}"
