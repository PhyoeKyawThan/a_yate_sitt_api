from datetime import date

from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from common.audit import record_audit
from common.idempotency import DomainError
from common.models import AuditEvent
from common.permissions import IsAdmin, IsAdminOrCashier
from operations.models import CashMovement, Shift
from operations.serializers import (
    AuditEventSerializer,
    CashMovementCreateSerializer,
    CashMovementSerializer,
    CloseShiftSerializer,
    OpenShiftSerializer,
    ReceiptSerializer,
    RestaurantProfileSerializer,
    ShiftSerializer,
)
from operations.services import add_cash_movement, close_shift, ensure_receipt, get_current_shift, get_restaurant_profile, open_shift, sales_report
from orders.models import Order
from orders.serializers import OrderSerializer
from orders.views import can_view_order
from users.models import User


class RestaurantProfileView(APIView):
    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAdmin()]

    def get(self, request):
        return Response(RestaurantProfileSerializer(get_restaurant_profile()).data)

    def patch(self, request):
        profile = get_restaurant_profile()
        serializer = RestaurantProfileSerializer(profile, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        record_audit(request, "RESTAURANT_PROFILE_UPDATED", profile)
        return Response(serializer.data)


class OpenShiftView(APIView):
    permission_classes = (IsAdminOrCashier,)

    def post(self, request):
        serializer = OpenShiftSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shift = open_shift(request.user, serializer.validated_data["opening_float"])
        record_audit(request, "SHIFT_OPENED", shift, metadata={"opening_float": shift.opening_float})
        return Response(ShiftSerializer(shift).data, status=201)


class CurrentShiftView(APIView):
    permission_classes = (IsAdminOrCashier,)

    def get(self, request):
        shift = get_current_shift(request.user)
        return Response(ShiftSerializer(shift).data if shift else None)


class CashMovementView(APIView):
    permission_classes = (IsAdminOrCashier,)

    def post(self, request, pk):
        shift = Shift.objects.filter(pk=pk).first()
        if shift is None or (shift.cashier_id != request.user.pk and request.user.role != User.Role.ADMIN):
            raise DomainError("PERMISSION_DENIED", "You cannot access this shift.", status_code=403)
        serializer = CashMovementCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        movement = add_cash_movement(shift, serializer.validated_data["kind"], serializer.validated_data["amount"], serializer.validated_data["reason"], request.user)
        record_audit(request, "CASH_MOVEMENT_CREATED", movement, reason=movement.reason, metadata={"amount": movement.amount})
        return Response(CashMovementSerializer(movement).data, status=201)


class CloseShiftView(APIView):
    permission_classes = (IsAdminOrCashier,)

    def post(self, request, pk):
        shift = Shift.objects.filter(pk=pk).first()
        if shift is None or (shift.cashier_id != request.user.pk and request.user.role != User.Role.ADMIN):
            raise DomainError("PERMISSION_DENIED", "You cannot access this shift.", status_code=403)
        serializer = CloseShiftSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shift = close_shift(shift, serializer.validated_data["counted_cash"], serializer.validated_data.get("note", ""))
        record_audit(request, "SHIFT_CLOSED", shift, metadata={"expected_cash": shift.expected_cash, "counted_cash": shift.counted_cash, "variance": shift.variance})
        return Response(ShiftSerializer(shift).data)


class ReceiptView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, pk):
        order = Order.objects.select_related("table_session__table").prefetch_related("items__selections", "payments__allocations", "events").filter(pk=pk).first()
        if order is None or not can_view_order(request.user, order):
            raise DomainError("PERMISSION_DENIED", "You cannot view this receipt.", status_code=403)
        receipt = ensure_receipt(order)
        return Response({
            "receipt": ReceiptSerializer(receipt).data,
            "restaurant": RestaurantProfileSerializer(get_restaurant_profile()).data,
            "order": OrderSerializer(order, context={"request": request}).data,
        })


class SalesReportView(APIView):
    permission_classes = (IsAdmin,)

    def get(self, request):
        try:
            date_from = date.fromisoformat(request.query_params["from"]) if request.query_params.get("from") else None
            date_to = date.fromisoformat(request.query_params["to"]) if request.query_params.get("to") else None
        except ValueError:
            raise DomainError("INVALID_DATE", "Dates must use YYYY-MM-DD.")
        return Response(sales_report(date_from, date_to))


class AuditEventListView(APIView):
    permission_classes = (IsAdmin,)

    def get(self, request):
        queryset = AuditEvent.objects.select_related("actor_user").all()
        action = request.query_params.get("action")
        if action:
            queryset = queryset.filter(action=action)
        return Response(AuditEventSerializer(queryset[:500], many=True).data)
