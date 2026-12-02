from django.urls import path

from users.views import AdminStaffDetailView, AdminStaffListCreateView, CustomerApprovalActionView, CustomerApprovalListView


urlpatterns = [
    path("admin/staff", AdminStaffListCreateView.as_view(), name="admin-staff"),
    path("admin/staff/<int:pk>", AdminStaffDetailView.as_view(), name="admin-staff-detail"),
    path("admin/customer-approvals", CustomerApprovalListView.as_view(), name="customer-approvals"),
    path("admin/customers/<int:pk>/approve", CustomerApprovalActionView.as_view(), {"action": "approve"}, name="customer-approve"),
    path("admin/customers/<int:pk>/reject", CustomerApprovalActionView.as_view(), {"action": "reject"}, name="customer-reject"),
]
