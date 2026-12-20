from django.db import transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from common.audit import record_audit
from common.idempotency import DomainError, begin_idempotent, finish_idempotent, replay_body
from common.permissions import IsAdmin, IsAdminOrCashier
from orders.serializers import OrderItemInputSerializer, OrderSerializer
from orders.services import submit_order
from tables_qr.models import PhysicalTable, TableSession
from tables_qr.serializers import JoinTableSerializer, PhysicalTableSerializer, SubmitTableSerializer, TableSessionSerializer
from tables_qr.services import (
    can_access_session,
    close_table_session,
    generate_table_qr,
    join_table_session,
    mutate_table_order,
    request_bill,
)


class AdminTableViewSet(viewsets.ModelViewSet):
    queryset = PhysicalTable.objects.prefetch_related("sessions").all()
    serializer_class = PhysicalTableSerializer
    permission_classes = (IsAdmin,)

    def perform_create(self, serializer):
        table = serializer.save()
        record_audit(self.request, "TABLE_CREATED", table)

    def perform_update(self, serializer):
        table = serializer.save()
        record_audit(self.request, "TABLE_UPDATED", table)

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=("is_active",))
        record_audit(self.request, "TABLE_DEACTIVATED", instance)

    @action(detail=True, methods=["post"], url_path="rotate-qr")
    def rotate_qr(self, request, pk=None):
        table = self.get_object()
        qr, raw_token, qr_url = generate_table_qr(table, request)
        record_audit(request, "TABLE_QR_ROTATED", table, metadata={"qr_id": qr.pk, "expires_at": qr.expires_at.isoformat()})
        return Response({"qr_token": raw_token, "qr_url": qr_url, "expires_at": qr.expires_at})


class JoinTableView(APIView):
    permission_classes = (AllowAny,)

    def post(self, request):
        serializer = JoinTableSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session, membership = join_table_session(
            serializer.validated_data["qr_token"],
            request.user,
            serializer.validated_data.get("display_name", ""),
        )
        record_audit(request, "TABLE_SESSION_JOINED", session, metadata={"membership_id": membership.pk})
        return Response({
            "table_session": TableSessionSerializer(session, context={"request": request}).data,
            "membership_id": membership.pk,
        })


class TableSessionDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, pk):
        session = TableSession.objects.select_related("table").prefetch_related("memberships", "draft_order__items__selections").filter(pk=pk).first()
        if session is None or not can_access_session(request.user, session):
            raise DomainError("PERMISSION_DENIED", "You cannot view this table session.", status_code=403)
        return Response(TableSessionSerializer(session, context={"request": request}).data)


class TableItemView(APIView):
    permission_classes = (IsAuthenticated,)

    def _session(self, request, pk):
        session = TableSession.objects.select_related("table").filter(pk=pk).first()
        if session is None or not can_access_session(request.user, session):
            raise DomainError("PERMISSION_DENIED", "You cannot modify this table session.", status_code=403)
        return session

    def post(self, request, pk):
        serializer = OrderItemInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session = self._session(request, pk)
        session, item = mutate_table_order(session, request.user, request.data.get("version"), "add", data=serializer.validated_data)
        record_audit(request, "TABLE_ITEM_ADDED", item)
        return Response(TableSessionSerializer(session, context={"request": request}).data)

    def patch(self, request, pk, item_id):
        serializer = OrderItemInputSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        session = self._session(request, pk)
        session, item = mutate_table_order(session, request.user, request.data.get("version"), "update", data=serializer.validated_data, item_id=item_id)
        record_audit(request, "TABLE_ITEM_UPDATED", item)
        return Response(TableSessionSerializer(session, context={"request": request}).data)

    def delete(self, request, pk, item_id):
        session = self._session(request, pk)
        session, item = mutate_table_order(session, request.user, request.data.get("version"), "remove", item_id=item_id)
        record_audit(request, "TABLE_ITEM_REMOVED", item)
        return Response(TableSessionSerializer(session, context={"request": request}).data)


class SubmitTableView(APIView):
    permission_classes = (IsAuthenticated,)

    @transaction.atomic
    def post(self, request, pk):
        serializer = SubmitTableSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session = TableSession.objects.select_related("table").filter(pk=pk).first()
        if session is None or not can_access_session(request.user, session):
            raise DomainError("PERMISSION_DENIED", "You cannot submit this table ticket.", status_code=403)
        order = getattr(session, "draft_order", None)
        if order is None:
            raise DomainError("ORDER_NOT_FOUND", "Table ticket not found.")
        record, is_new = begin_idempotent(request, "submit_table_order")
        if not is_new:
            return Response(replay_body(record), status=record.response_status)
        try:
            with transaction.atomic():
                if "version" not in serializer.validated_data:
                    raise DomainError("VERSION_CONFLICT", "Refresh the table before submitting.", details={"version": session.version}, status_code=409)
                order = submit_order(
                    order,
                    serializer.validated_data["payment_method"],
                    request.user,
                    request=request,
                    table_version=serializer.validated_data.get("version"),
                )
                payload = OrderSerializer(order, context={"request": request}).data
            finish_idempotent(record, status.HTTP_201_CREATED, payload, order)
        except Exception:
            record.delete()
            raise
        return Response(payload, status=status.HTTP_201_CREATED)


class RequestBillView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        session = TableSession.objects.filter(pk=pk).first()
        if session is None or not can_access_session(request.user, session):
            raise DomainError("PERMISSION_DENIED", "You cannot request this bill.", status_code=403)
        session = request_bill(session, request.user, request.data.get("version"), request=request)
        return Response(TableSessionSerializer(session, context={"request": request}).data)


class CloseTableView(APIView):
    permission_classes = (IsAdminOrCashier,)

    def post(self, request, pk):
        session = TableSession.objects.select_related("table").filter(pk=pk).first()
        if session is None:
            raise DomainError("TABLE_SESSION_CLOSED", "Table session not found.")
        session = close_table_session(session, request.user, request=request, version=request.data.get("version"))
        return Response(TableSessionSerializer(session, context={"request": request}).data)
