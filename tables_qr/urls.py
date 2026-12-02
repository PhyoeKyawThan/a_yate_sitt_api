from django.urls import include, path
from rest_framework.routers import DefaultRouter

from tables_qr.views import (
    AdminTableViewSet,
    CloseTableView,
    JoinTableView,
    RequestBillView,
    SubmitTableView,
    TableItemView,
    TableSessionDetailView,
)

router = DefaultRouter(trailing_slash=False)
router.register("admin/tables", AdminTableViewSet, basename="admin-tables")

urlpatterns = [
    path("", include(router.urls)),
    path("table-sessions/join", JoinTableView.as_view(), name="table-join"),
    path("table-sessions/<int:pk>", TableSessionDetailView.as_view(), name="table-session-detail"),
    path("table-sessions/<int:pk>/items", TableItemView.as_view(), name="table-item-create"),
    path("table-sessions/<int:pk>/items/<int:item_id>", TableItemView.as_view(), name="table-item-detail"),
    path("table-sessions/<int:pk>/submit", SubmitTableView.as_view(), name="table-submit"),
    path("table-sessions/<int:pk>/request-bill", RequestBillView.as_view(), name="table-request-bill"),
    path("admin/table-sessions/<int:pk>/close", CloseTableView.as_view(), name="table-close"),
]
