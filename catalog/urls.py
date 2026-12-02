from django.urls import include, path
from rest_framework.routers import DefaultRouter

from catalog.views import AdminCategoryViewSet, AdminMenuItemViewSet, MenuItemImageView, MenuViewSet

router = DefaultRouter(trailing_slash=False)
router.register("menu", MenuViewSet, basename="menu")
router.register("admin/menu/categories", AdminCategoryViewSet, basename="admin-menu-categories")
router.register("admin/menu/items", AdminMenuItemViewSet, basename="admin-menu-items")

urlpatterns = [
    path("menu/items/<int:pk>/image", MenuItemImageView.as_view(), name="menu-item-image"),
    path("", include(router.urls)),
]
