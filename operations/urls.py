from django.urls import path

from operations.views import (
    AuditEventListView,
    CashMovementView,
    CloseShiftView,
    CurrentShiftView,
    OpenShiftView,
    ReceiptView,
    RestaurantProfileView,
    SalesReportView,
)

urlpatterns = [
    path("restaurant", RestaurantProfileView.as_view(), name="restaurant"),
    path("shifts/open", OpenShiftView.as_view(), name="shift-open"),
    path("shifts/current", CurrentShiftView.as_view(), name="shift-current"),
    path("shifts/<int:pk>/cash-movements", CashMovementView.as_view(), name="cash-movement"),
    path("shifts/<int:pk>/close", CloseShiftView.as_view(), name="shift-close"),
    path("orders/<int:pk>/receipt", ReceiptView.as_view(), name="receipt"),
    path("admin/reports/sales", SalesReportView.as_view(), name="sales-report"),
    path("admin/audit-events", AuditEventListView.as_view(), name="audit-events"),
]
