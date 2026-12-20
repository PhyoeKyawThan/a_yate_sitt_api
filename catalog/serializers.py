from django.db import transaction
from rest_framework import serializers

from catalog.models import Category, DietaryTag, MenuItem, ModifierGroup, ModifierOption, VariantGroup, VariantOption


class DietaryTagSerializer(serializers.ModelSerializer):
    class Meta:
        model = DietaryTag
        fields = ("id", "name", "name_mm")


class VariantOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = VariantOption
        fields = ("id", "name", "name_mm", "price_delta", "is_available", "display_order")


class VariantGroupSerializer(serializers.ModelSerializer):
    options = VariantOptionSerializer(many=True)

    class Meta:
        model = VariantGroup
        fields = ("id", "name", "name_mm", "required", "display_order", "options")

    def validate(self, attrs):
        options = attrs.get("options", [])
        if not options or (attrs.get("required", True) and not any(o.get("is_available", True) for o in options)):
            raise serializers.ValidationError("A required variant group needs at least one option.")
        return attrs


class ModifierOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ModifierOption
        fields = ("id", "name", "name_mm", "price_delta", "is_available", "display_order")


class ModifierGroupSerializer(serializers.ModelSerializer):
    options = ModifierOptionSerializer(many=True)

    class Meta:
        model = ModifierGroup
        fields = ("id", "name", "name_mm", "required", "min_selections", "max_selections", "display_order", "options")

    def validate(self, attrs):
        minimum = attrs.get("min_selections", getattr(self.instance, "min_selections", 0))
        maximum = attrs.get("max_selections", getattr(self.instance, "max_selections", 1))
        options = attrs.get("options", [])
        if not options or maximum < 1 or minimum > sum(o.get("is_available", True) for o in options):
            raise serializers.ValidationError("Choose enough available options to meet the group minimum.")
        if minimum > maximum:
            raise serializers.ValidationError("min_selections cannot exceed max_selections.")
        if attrs.get("required", getattr(self.instance, "required", False)) and minimum == 0:
            raise serializers.ValidationError("A required modifier group needs min_selections of at least 1.")
        return attrs


class MenuItemPublicSerializer(serializers.ModelSerializer):
    variant_groups = VariantGroupSerializer(many=True, read_only=True)
    modifier_groups = ModifierGroupSerializer(many=True, read_only=True)
    dietary_tags = DietaryTagSerializer(many=True, read_only=True)
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = MenuItem
        fields = (
            "id", "category", "name", "name_mm", "description", "description_mm", "image_url", "base_price", "currency",
            "stock_quantity", "track_stock", "is_available", "available_channels", "display_order",
            "variant_groups", "modifier_groups", "dietary_tags",
        )

    def get_image_url(self, obj):
        if not obj.image:
            return None
        request = self.context.get("request")
        if request is None:
            return f"/api/v1/menu/items/{obj.pk}/image"
        return request.build_absolute_uri(f"/api/v1/menu/items/{obj.pk}/image")


class MenuItemImageUploadSerializer(serializers.Serializer):
    image = serializers.ImageField()

    def validate_image(self, image):
        if image.size > 5 * 1024 * 1024:
            raise serializers.ValidationError("Image must be 5 MB or smaller.")
        return image


class MenuItemWriteSerializer(serializers.ModelSerializer):
    variant_groups = VariantGroupSerializer(many=True, required=False)
    modifier_groups = ModifierGroupSerializer(many=True, required=False)
    dietary_tags = serializers.PrimaryKeyRelatedField(queryset=DietaryTag.objects.all(), many=True, required=False)
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = MenuItem
        fields = (
            "id", "category", "name", "name_mm", "description", "description_mm", "image_url", "base_price", "currency",
            "stock_quantity", "track_stock", "is_available", "is_active", "available_channels", "dietary_tags",
            "display_order", "variant_groups", "modifier_groups",
        )

    available_channels = serializers.ListField(
        child=serializers.ChoiceField(choices=["DINE_IN_QR", "PICKUP", "DELIVERY"]), allow_empty=False
    )

    def validate_available_channels(self, value):
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Duplicate ordering channel.")
        return value

    @transaction.atomic
    def create(self, validated_data):
        variant_groups = validated_data.pop("variant_groups", [])
        modifier_groups = validated_data.pop("modifier_groups", [])
        tags = validated_data.pop("dietary_tags", [])
        item = MenuItem.objects.create(**validated_data)
        item.dietary_tags.set(tags)
        self._replace_groups(item, variant_groups, modifier_groups)
        return item

    @transaction.atomic
    def update(self, instance, validated_data):
        variant_groups = validated_data.pop("variant_groups", None)
        modifier_groups = validated_data.pop("modifier_groups", None)
        tags = validated_data.pop("dietary_tags", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if validated_data:
            instance.save(update_fields=[*validated_data, "updated_at"])
        if tags is not None:
            instance.dietary_tags.set(tags)
        if variant_groups is not None or modifier_groups is not None:
            self._replace_groups(instance, variant_groups, modifier_groups)
        instance._prefetched_objects_cache = {}
        return instance

    @staticmethod
    def _replace_groups(item, variant_groups, modifier_groups):
        if variant_groups is not None:
            item.variant_groups.all().delete()
        if modifier_groups is not None:
            item.modifier_groups.all().delete()
        for group_data in variant_groups or []:
            options = group_data.pop("options")
            group = VariantGroup.objects.create(menu_item=item, **group_data)
            VariantOption.objects.bulk_create([VariantOption(group=group, **option) for option in options])
        for group_data in modifier_groups or []:
            options = group_data.pop("options")
            group = ModifierGroup.objects.create(menu_item=item, **group_data)
            ModifierOption.objects.bulk_create([ModifierOption(group=group, **option) for option in options])

    def to_representation(self, instance):
        data = MenuItemPublicSerializer(instance, context=self.context).data
        data["is_active"] = instance.is_active
        return data


class CategoryMenuSerializer(serializers.ModelSerializer):
    items = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = ("id", "name", "name_mm", "description", "description_mm", "items")

    def get_items(self, obj):
        items = obj.items.filter(is_active=True).prefetch_related("variant_groups__options", "modifier_groups__options", "dietary_tags")
        return MenuItemPublicSerializer(items, many=True, context=self.context).data


class AdminCategorySerializer(serializers.ModelSerializer):
    item_count = serializers.IntegerField(source="items.count", read_only=True)

    class Meta:
        model = Category
        fields = ("id", "name", "name_mm", "description", "description_mm", "display_order", "is_active", "item_count")
