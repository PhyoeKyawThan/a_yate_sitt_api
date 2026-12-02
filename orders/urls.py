from django.urls import path

from orders.views import OrderCancelView, OrderCollectionView, OrderDetailView

urlpatterns = [
    path("orders", OrderCollectionView.as_view(), name="order-collection"),
    path("orders/<int:pk>", OrderDetailView.as_view(), name="order-detail"),
    path("orders/<int:pk>/cancel", OrderCancelView.as_view(), name="order-cancel"),
]
