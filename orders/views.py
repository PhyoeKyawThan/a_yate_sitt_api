from django.db import transaction
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from common.idempotency import DomainError, begin_idempotent, finish_idempotent, replay_body
from orders.models import Order
from orders.serializers import CancelOrderSerializer, OrderCreateSerializer, OrderSerializer
from common.permissions import IsAdminOrCashier
from orders.services import handoff, cancel_order, create_draft_order, submit_order
from users.models import User


def can_view_order(principal, order):
    if getattr(principal, "is_guest", False):
        return order.guest_session_id == principal.guest_session_id
    if not getattr(principal, "is_authenticated", False):
        return False
    if principal.role == User.Role.CUSTOMER:
        return order.customer_id == principal.pk
    return principal.role in {User.Role.ADMIN, User.Role.CASHIER}


class OrderCreateView(APIView):
    permission_classes = (IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        serializer = OrderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        record, is_new = begin_idempotent(request, "create_order")
        if not is_new:
            return Response(replay_body(record), status=record.response_status)
        try:
            with transaction.atomic():
                order = create_draft_order(request.user, data["channel"], customer_note=data.get("customer_note", ""))
                from orders.services import add_item_to_order
                for item_data in data["items"]:
                    add_item_to_order(order, item_data)
                if "expected_total" in data and data["expected_total"] != order.total:
                    raise DomainError("PRICE_CHANGED", "Menu prices changed. Review the updated total.",
                                      details={"total": order.total}, status_code=409)
                order = submit_order(
                    order,
                    data["payment_method"],
                    request.user,
                    request=request,
                    delivery_data=data.get("delivery"),
                )
                payload = OrderSerializer(order, context={"request": request}).data
            finish_idempotent(record, status.HTTP_201_CREATED, payload, order)
        except Exception:
            record.delete()
            raise
        return Response(payload, status=status.HTTP_201_CREATED)


class OrderListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        principal = request.user
        queryset = Order.objects.select_related("table_session__table").prefetch_related("items__selections", "payments__allocations", "payments__refunds", "payments__proofs", "events").all()
        if getattr(principal, "is_guest", False):
            queryset = queryset.filter(guest_session=principal.guest_session)
        elif principal.role == User.Role.CUSTOMER:
            queryset = queryset.filter(customer=principal)
        elif principal.role not in {User.Role.ADMIN, User.Role.CASHIER}:
            return Response({"code": "PERMISSION_DENIED", "message": "You cannot list orders.", "details": {}}, status=403)
        order_status = request.query_params.get("status")
        channel = request.query_params.get("channel")
        if order_status:
            queryset = queryset.filter(status=order_status)
        if channel:
            queryset = queryset.filter(channel=channel)
        return Response(OrderSerializer(queryset, many=True, context={"request": request}).data)


class OrderCollectionView(OrderCreateView, OrderListView):
    pass


class OrderDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, pk):
        order = Order.objects.select_related("table_session__table").prefetch_related("items__selections", "payments__allocations", "payments__refunds", "payments__proofs", "events").filter(pk=pk).first()
        from tables_qr.services import can_access_session
        if order is None or not (can_view_order(request.user, order) or
                                 (order.table_session_id and can_access_session(request.user, order.table_session))):
            raise DomainError("PERMISSION_DENIED", "You cannot view this order.", status_code=403)
        return Response(OrderSerializer(order, context={"request": request}).data)


class OrderCancelView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        serializer = CancelOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order = Order.objects.filter(pk=pk).first()
        if order is None or not can_view_order(request.user, order):
            raise DomainError("PERMISSION_DENIED", "You cannot cancel this order.", status_code=403)
        order = cancel_order(order, request.user, reason=serializer.validated_data.get("reason", ""), request=request)
        return Response(OrderSerializer(order, context={"request": request}).data)


class HandoffSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=("ACCEPT", "SERVE", "COMPLETE_PICKUP"))
    version = serializers.IntegerField(min_value=1, required=False)


class OrderHandoffView(APIView):
    permission_classes = (IsAdminOrCashier,)

    @transaction.atomic
    def post(self, request, pk):
        form = HandoffSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        record, fresh = begin_idempotent(request, "order_handoff")
        if not fresh:
            return Response(replay_body(record), status=record.response_status)
        order = Order.objects.filter(pk=pk).first()
        if order is None:
            raise DomainError("ORDER_NOT_FOUND", "Order not found.", status_code=404)
        order = handoff(order, form.validated_data["action"], form.validated_data.get("version"), request.user, request)
        payload = OrderSerializer(order, context={"request": request}).data
        finish_idempotent(record, 200, payload, order)
        return Response(payload)
