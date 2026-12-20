from django.urls import path

from orders.views import OrderCancelView, OrderCollectionView, OrderDetailView, OrderHandoffView

urlpatterns = [
    path("orders/<int:pk>/handoff", OrderHandoffView.as_view(), name="order-handoff"),
    path("orders", OrderCollectionView.as_view(), name="order-collection"),
    path("orders/<int:pk>", OrderDetailView.as_view(), name="order-detail"),
    path("orders/<int:pk>/cancel", OrderCancelView.as_view(), name="order-cancel"),
]
