from django.urls import path

from delivery.views import DeliveryOrderListView, DeliveryStatusView

urlpatterns = [
    path("admin/delivery-orders", DeliveryOrderListView.as_view(), name="delivery-orders"),
    path("admin/orders/<int:pk>/delivery-status", DeliveryStatusView.as_view(), name="delivery-status"),
]
