from django.urls import path

from kitchen.views import KitchenTicketAdvanceView, KitchenTicketListView

urlpatterns = [
    path("kitchen/tickets", KitchenTicketListView.as_view(), name="kitchen-tickets"),
    path("kitchen/tickets/<int:pk>/advance", KitchenTicketAdvanceView.as_view(), name="kitchen-advance"),
]
