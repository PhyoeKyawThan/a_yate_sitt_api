from django.db import models, transaction
from django.db.models import F

from catalog.models import MenuItem, ModifierOption, VariantOption
from common.idempotency import DomainError


def price_configuration(menu_item, channel, quantity, variant_option_ids, modifier_options):
    if quantity < 1 or quantity > 99:
        raise DomainError("INVALID_QUANTITY", "Quantity must be between 1 and 99.")
    if not menu_item.is_active or not menu_item.is_available:
        raise DomainError("ITEM_UNAVAILABLE", f"{menu_item.name} is not available.")
    if channel not in menu_item.available_channels:
        raise DomainError("CHANNEL_UNAVAILABLE", f"{menu_item.name} is not available for this channel.")
    if menu_item.track_stock and menu_item.stock_quantity < quantity:
        raise DomainError("INSUFFICIENT_STOCK", f"Not enough stock for {menu_item.name}.")

    variant_ids = list(variant_option_ids or [])
    if len(variant_ids) != len(set(variant_ids)):
        raise DomainError("INVALID_VARIANT", "A variant option cannot be selected twice.")
    variants = list(VariantOption.objects.filter(id__in=variant_ids, group__menu_item=menu_item, is_available=True).select_related("group"))
    if len(variants) != len(variant_ids):
        raise DomainError("INVALID_VARIANT", "One or more variant options are invalid.")

    unit_price = menu_item.base_price
    selections = []
    for group in menu_item.variant_groups.all():
        selected = [option for option in variants if option.group_id == group.id]
        if group.required and len(selected) != 1:
            raise DomainError("VARIANT_REQUIRED", f"Select exactly one option from {group.name}.")
        if len(selected) > 1:
            raise DomainError("INVALID_VARIANT", f"Select at most one option from {group.name}.")
        for option in selected:
            unit_price += option.price_delta
            selections.append({"kind": "VARIANT", "option_id": option.pk, "name": option.name, "quantity": 1, "price_delta": option.price_delta})
    if any(option.group_id not in {group.id for group in menu_item.variant_groups.all()} for option in variants):
        raise DomainError("INVALID_VARIANT", "Variant option does not belong to this item.")
    if unit_price < 0:
        raise DomainError("INVALID_PRICE", "Calculated item price cannot be negative.")

    requested = {}
    for entry in modifier_options or []:
        option_id = entry.get("id")
        option_quantity = int(entry.get("quantity", 1))
        if option_quantity < 1 or option_quantity > 20:
            raise DomainError("INVALID_MODIFIER", "Modifier quantity must be between 1 and 20.")
        requested[option_id] = requested.get(option_id, 0) + option_quantity
    modifiers = list(ModifierOption.objects.filter(id__in=requested.keys(), group__menu_item=menu_item, is_available=True).select_related("group")) if requested else []
    if len(modifiers) != len(requested):
        raise DomainError("INVALID_MODIFIER", "One or more modifier options are invalid.")

    for group in menu_item.modifier_groups.all():
        group_options = [option for option in modifiers if option.group_id == group.id]
        distinct_count = len(group_options)
        total_quantity = sum(requested[option.id] for option in group_options)
        if distinct_count < group.min_selections or (group.required and distinct_count == 0):
            raise DomainError("MODIFIER_REQUIRED", f"Select at least {max(group.min_selections, 1)} option from {group.name}.")
        if distinct_count > group.max_selections or total_quantity > group.max_selections * 5:
            raise DomainError("INVALID_MODIFIER", f"Too many selections from {group.name}.")
        for option in group_options:
            option_total = requested[option.id] * option.price_delta
            unit_price += option_total
            selections.append({"kind": "MODIFIER", "option_id": option.pk, "name": option.name, "quantity": requested[option.id], "price_delta": option.price_delta})

    return unit_price, selections


def reserve_stock(items):
    for item in items:
        if item.track_stock:
            locked = MenuItem.objects.select_for_update().get(pk=item.pk)
            if locked.stock_quantity < item.stock_quantity:
                raise DomainError("INSUFFICIENT_STOCK", f"Not enough stock for {item.name}.")
            locked.stock_quantity -= item.stock_quantity
            locked.save(update_fields=("stock_quantity", "updated_at"))


def release_stock(order):
    for order_item in order.items.select_related("menu_item"):
        item = order_item.menu_item
        if item.track_stock:
            MenuItem.objects.filter(pk=item.pk).update(stock_quantity=F("stock_quantity") + order_item.quantity)
