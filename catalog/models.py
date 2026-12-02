from django.core.exceptions import ValidationError
from django.db import models


class Category(models.Model):
    name = models.CharField(max_length=120)
    name_mm = models.CharField(max_length=180, blank=True)
    description = models.TextField(blank=True)
    description_mm = models.TextField(blank=True)
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("display_order", "id")

    def __str__(self):
        return self.name


class DietaryTag(models.Model):
    name = models.CharField(max_length=80)
    name_mm = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class MenuItem(models.Model):
    class Channel(models.TextChoices):
        DINE_IN_QR = "DINE_IN_QR", "Dine-in QR"
        PICKUP = "PICKUP", "Pickup"
        DELIVERY = "DELIVERY", "Delivery"

    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="items")
    name = models.CharField(max_length=150)
    name_mm = models.CharField(max_length=220, blank=True)
    description = models.TextField(blank=True)
    description_mm = models.TextField(blank=True)
    image = models.ImageField(upload_to="menu_items/", blank=True, null=True)
    base_price = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="MMK")
    stock_quantity = models.PositiveIntegerField(default=0)
    track_stock = models.BooleanField(default=True)
    is_available = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    available_channels = models.JSONField(default=list)
    dietary_tags = models.ManyToManyField(DietaryTag, blank=True, related_name="menu_items")
    display_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("category__display_order", "display_order", "id")
        indexes = (models.Index(fields=("is_active", "is_available")),)

    def __str__(self):
        return self.name

    def clean(self):
        if self.base_price < 0:
            raise ValidationError("Price cannot be negative")
        allowed = {choice.value for choice in self.Channel}
        if not isinstance(self.available_channels, list) or any(channel not in allowed for channel in self.available_channels):
            raise ValidationError("available_channels contains an invalid channel")


class VariantGroup(models.Model):
    menu_item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="variant_groups")
    name = models.CharField(max_length=100)
    name_mm = models.CharField(max_length=150, blank=True)
    required = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")

    def __str__(self):
        return self.name


class VariantOption(models.Model):
    group = models.ForeignKey(VariantGroup, on_delete=models.CASCADE, related_name="options")
    name = models.CharField(max_length=100)
    name_mm = models.CharField(max_length=150, blank=True)
    price_delta = models.IntegerField(default=0)
    is_available = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")

    def clean(self):
        option_price = self.group.menu_item.base_price + self.price_delta if self.group_id else self.price_delta
        if option_price < 0:
            raise ValidationError("Variant cannot reduce the item price below zero")

    def __str__(self):
        return self.name


class ModifierGroup(models.Model):
    menu_item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="modifier_groups")
    name = models.CharField(max_length=100)
    name_mm = models.CharField(max_length=150, blank=True)
    required = models.BooleanField(default=False)
    min_selections = models.PositiveIntegerField(default=0)
    max_selections = models.PositiveIntegerField(default=1)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")

    def clean(self):
        if self.min_selections > self.max_selections:
            raise ValidationError("min_selections cannot exceed max_selections")

    def __str__(self):
        return self.name


class ModifierOption(models.Model):
    group = models.ForeignKey(ModifierGroup, on_delete=models.CASCADE, related_name="options")
    name = models.CharField(max_length=100)
    name_mm = models.CharField(max_length=150, blank=True)
    price_delta = models.PositiveIntegerField(default=0)
    is_available = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")

    def __str__(self):
        return self.name
