import mimetypes

from django.http import FileResponse
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.models import Category, MenuItem
from catalog.serializers import AdminCategorySerializer, CategoryMenuSerializer, MenuItemImageUploadSerializer, MenuItemWriteSerializer
from common.audit import record_audit
from common.permissions import IsAdmin, IsAdminOrReadOnly


class MenuViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Category.objects.filter(is_active=True).prefetch_related("items__variant_groups__options", "items__modifier_groups__options", "items__dietary_tags")
    serializer_class = CategoryMenuSerializer
    permission_classes = (IsAdminOrReadOnly,)

    def list(self, request, *args, **kwargs):
        data = [self.get_serializer(category).data for category in self.get_queryset()]
        return Response({"categories": data})


class AdminCategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = AdminCategorySerializer
    permission_classes = (IsAdmin,)

    def perform_create(self, serializer):
        category = serializer.save()
        record_audit(self.request, "MENU_CATEGORY_CREATED", category)

    def perform_update(self, serializer):
        category = serializer.save()
        record_audit(self.request, "MENU_CATEGORY_UPDATED", category)

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=("is_active",))
        record_audit(self.request, "MENU_CATEGORY_DEACTIVATED", instance)


class AdminMenuItemViewSet(viewsets.ModelViewSet):
    queryset = MenuItem.objects.select_related("category").prefetch_related("variant_groups__options", "modifier_groups__options", "dietary_tags").all()
    serializer_class = MenuItemWriteSerializer
    permission_classes = (IsAdmin,)

    @action(
        detail=True,
        methods=["post"],
        url_path="image",
        parser_classes=(MultiPartParser, FormParser),
    )
    def upload_image(self, request, pk=None):
        item = self.get_object()
        serializer = MenuItemImageUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item.image = serializer.validated_data["image"]
        item.save(update_fields=("image", "updated_at"))
        record_audit(request, "MENU_ITEM_IMAGE_UPDATED", item)
        return Response(self.get_serializer(item).data, status=status.HTTP_200_OK)

    def perform_create(self, serializer):
        item = serializer.save()
        record_audit(self.request, "MENU_ITEM_CREATED", item, metadata={"base_price": item.base_price})

    def perform_update(self, serializer):
        old_price = serializer.instance.base_price
        item = serializer.save()
        metadata = {"old_price": old_price, "new_price": item.base_price} if old_price != item.base_price else {}
        record_audit(self.request, "MENU_ITEM_UPDATED", item, metadata=metadata)

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.is_available = False
        instance.save(update_fields=("is_active", "is_available"))
        record_audit(self.request, "MENU_ITEM_DEACTIVATED", instance)

    @action(detail=True, methods=["post"], url_path="stock-status")
    def stock_status(self, request, pk=None):
        item = self.get_object()
        fields = {"is_available": serializers.BooleanField(), "stock_quantity": serializers.IntegerField(min_value=0, max_value=2147483647)}
        changes = {key: field.run_validation(request.data[key]) for key, field in fields.items() if key in request.data}
        if not changes:
            raise serializers.ValidationError("Supply availability or a stock quantity.")
        for key, value in changes.items():
            setattr(item, key, value)
        item.save(update_fields=[*changes, "updated_at"])
        record_audit(request, "MENU_STOCK_UPDATED", item, metadata={"is_available": item.is_available, "stock_quantity": item.stock_quantity})
        return Response(self.get_serializer(item).data)


class MenuItemImageView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request, pk):
        item = get_object_or_404(MenuItem, pk=pk)
        if not item.image:
            return Response({"detail": "Menu item image not found."}, status=status.HTTP_404_NOT_FOUND)
        content_type = mimetypes.guess_type(item.image.name)[0] or "application/octet-stream"
        return FileResponse(item.image.open("rb"), content_type=content_type)
