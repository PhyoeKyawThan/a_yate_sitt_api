from django.urls import path

from payments.views import (
    CashPaymentView,
    PaymentAllocationView,
    PaymentProofImageView,
    PaymentProofListView,
    PaymentProofReviewView,
    PaymentProofUploadView,
    RefundView,
)

urlpatterns = [
    path("orders/<int:pk>/payment-proof", PaymentProofUploadView.as_view(), name="payment-proof-upload"),
    path("orders/<int:pk>/cash-payments", CashPaymentView.as_view(), name="cash-payment"),
    path("orders/<int:pk>/payment-allocations", PaymentAllocationView.as_view(), name="payment-allocation"),
    path("orders/<int:pk>/refunds", RefundView.as_view(), name="refund"),
    path("admin/payment-proofs", PaymentProofListView.as_view(), name="payment-proof-list"),
    path("admin/payment-proofs/<int:pk>/approve", PaymentProofReviewView.as_view(), {"action": "approve"}, name="payment-proof-approve"),
    path("admin/payment-proofs/<int:pk>/reject", PaymentProofReviewView.as_view(), {"action": "reject"}, name="payment-proof-reject"),
    path("admin/payment-proofs/<int:pk>/image", PaymentProofImageView.as_view(), name="payment-proof-image"),
]
