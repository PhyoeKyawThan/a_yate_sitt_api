from django.db import transaction
from django.http import FileResponse
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from common.idempotency import DomainError, begin_idempotent, finish_idempotent, replay_body
from common.permissions import IsAdmin, IsAdminOrCashier
from orders.models import Order
from orders.views import can_view_order
from operations.models import Shift
from payments.models import Payment, PaymentProof
from payments.serializers import (
    AllocationSerializer,
    CashPaymentSerializer,
    PaymentProofSerializer,
    PaymentProofUploadSerializer,
    ProofReviewSerializer,
    RefundCreateSerializer,
    RefundSerializer,
)
from payments.services import allocate_payment, record_cash_payment, refund_payment, review_payment_proof, upload_payment_proof
from users.models import User


class PaymentProofUploadView(APIView):
    permission_classes = (IsAuthenticated,)

    @transaction.atomic
    def post(self, request, pk):
        order = Order.objects.filter(pk=pk).first()
        if order is None or not can_view_order(request.user, order):
            raise DomainError("PERMISSION_DENIED", "You cannot upload proof for this order.", status_code=403)
        if not getattr(request.user, "is_guest", False) and request.user.role not in {User.Role.CUSTOMER, User.Role.ADMIN, User.Role.CASHIER}:
            raise DomainError("PERMISSION_DENIED", "You cannot upload payment proof.", status_code=403)
        serializer = PaymentProofUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        record, is_new = begin_idempotent(request, "upload_payment_proof")
        if not is_new:
            return Response(replay_body(record), status=record.response_status)
        try:
            with transaction.atomic():
                proof = upload_payment_proof(
                    order,
                    serializer.validated_data["image"],
                    serializer.validated_data.get("reference", ""),
                    serializer.validated_data["amount"],
                    request.user,
                    request=request,
                )
                payload = PaymentProofSerializer(proof, context={"request": request}).data
            finish_idempotent(record, status.HTTP_201_CREATED, payload, proof)
        except Exception:
            record.delete()
            raise
        return Response(payload, status=status.HTTP_201_CREATED)


class PaymentProofListView(APIView):
    permission_classes = (IsAdmin,)

    def get(self, request):
        queryset = PaymentProof.objects.select_related("payment__order").all()
        proof_status = request.query_params.get("status")
        if proof_status:
            queryset = queryset.filter(status=proof_status)
        return Response(PaymentProofSerializer(queryset, many=True, context={"request": request}).data)


class PaymentProofReviewView(APIView):
    permission_classes = (IsAdmin,)

    @transaction.atomic
    def post(self, request, pk, action):
        proof = PaymentProof.objects.filter(pk=pk).first()
        if proof is None:
            raise DomainError("PROOF_NOT_FOUND", "Payment proof not found.")
        serializer = ProofReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if action not in {"approve", "reject"}:
            raise DomainError("INVALID_ACTION", "Unknown review action.")
        record, is_new = begin_idempotent(request, f"review_payment_proof_{action}")
        if not is_new:
            return Response(replay_body(record), status=record.response_status)
        try:
            with transaction.atomic():
                proof = review_payment_proof(proof, action == "approve", request.user, serializer.validated_data.get("note", ""), request=request)
                payload = PaymentProofSerializer(proof, context={"request": request}).data
            finish_idempotent(record, status.HTTP_200_OK, payload, proof)
        except Exception:
            record.delete()
            raise
        return Response(payload)


class PaymentProofImageView(APIView):
    permission_classes = (IsAdminOrCashier,)

    def get(self, request, pk):
        proof = PaymentProof.objects.filter(pk=pk).first()
        if not proof or not proof.image:
            raise DomainError("PROOF_NOT_FOUND", "Payment image unavailable.", status_code=404)
        try:
            image = proof.image.open("rb")
        except FileNotFoundError:
            raise DomainError("PROOF_NOT_FOUND", "Payment image unavailable.", status_code=404)
        return FileResponse(image, as_attachment=True, filename=proof.image.name.rsplit("/", 1)[-1], content_type=proof.mime_type)


class CashPaymentView(APIView):
    permission_classes = (IsAdminOrCashier,)

    @transaction.atomic
    def post(self, request, pk):
        order = Order.objects.filter(pk=pk).first()
        if order is None:
            raise DomainError("ORDER_NOT_FOUND", "Order not found.")
        serializer = CashPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        record, is_new = begin_idempotent(request, "record_cash_payment")
        if not is_new:
            return Response(replay_body(record), status=record.response_status)
        try:
            shift = Shift.objects.select_for_update().filter(pk=serializer.validated_data["shift_id"], status=Shift.Status.OPEN, cashier=request.user).first()
            if shift is None:
                raise DomainError("SHIFT_NOT_OPEN", "Open cashier shift not found.")
            with transaction.atomic():
                payment = record_cash_payment(order, serializer.validated_data["amount"], request.user, shift=shift, request=request)
                payload = {"id": payment.pk, "amount": payment.amount, "status": payment.status, "method": payment.method}
            finish_idempotent(record, status.HTTP_201_CREATED, payload, payment)
        except Exception:
            record.delete()
            raise
        return Response(payload, status=status.HTTP_201_CREATED)


class PaymentAllocationView(APIView):
    permission_classes = (IsAdminOrCashier,)

    @transaction.atomic
    def post(self, request, pk):
        order = Order.objects.filter(pk=pk).first()
        if order is None:
            raise DomainError("ORDER_NOT_FOUND", "Order not found.")
        serializer = AllocationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payment = Payment.objects.filter(pk=serializer.validated_data["payment_id"]).first()
        if payment is None:
            raise DomainError("PAYMENT_NOT_FOUND", "Payment not found.")
        record, is_new = begin_idempotent(request, "allocate_payment")
        if not is_new:
            return Response(replay_body(record), status=record.response_status)
        try:
            with transaction.atomic():
                allocation = allocate_payment(payment, order, serializer.validated_data["amount"], request.user, request=request)
                payload = {"id": allocation.pk, "payment_id": payment.pk, "order_id": order.pk, "amount": allocation.amount}
            finish_idempotent(record, status.HTTP_201_CREATED, payload, allocation)
        except Exception:
            record.delete()
            raise
        return Response(payload, status=status.HTTP_201_CREATED)


class RefundView(APIView):
    permission_classes = (IsAdmin,)

    @transaction.atomic
    def post(self, request, pk):
        order = Order.objects.filter(pk=pk).first()
        if order is None:
            raise DomainError("ORDER_NOT_FOUND", "Order not found.")
        serializer = RefundCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payment = Payment.objects.filter(pk=serializer.validated_data["payment_id"], order=order).first()
        if payment is None:
            raise DomainError("PAYMENT_NOT_FOUND", "Payment not found for this order.")
        record, is_new = begin_idempotent(request, "refund_payment")
        if not is_new:
            return Response(replay_body(record), status=record.response_status)
        try:
            with transaction.atomic():
                refund = refund_payment(payment, serializer.validated_data["amount"], serializer.validated_data["reason"], request.user, request=request)
                payload = RefundSerializer(refund).data
            finish_idempotent(record, status.HTTP_201_CREATED, payload, refund)
        except Exception:
            record.delete()
            raise
        return Response(payload, status=status.HTTP_201_CREATED)
