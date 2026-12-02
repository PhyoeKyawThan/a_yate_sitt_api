from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from common.idempotency import DomainError
from common.permissions import IsStaff
from kitchen.models import KitchenTicket
from kitchen.serializers import AdvanceKitchenSerializer, KitchenTicketSerializer
from kitchen.services import advance_kitchen_ticket
from orders.models import Order


class KitchenTicketListView(APIView):
    permission_classes = (IsStaff,)

    def get(self, request):
        queryset = KitchenTicket.objects.select_related("order__table_session__table").prefetch_related("items", "order__payments").exclude(status=KitchenTicket.Status.CANCELLED)
        ticket_status = request.query_params.get("status")
        if ticket_status:
            queryset = queryset.filter(status=ticket_status)
        return Response(KitchenTicketSerializer(queryset, many=True).data)


class KitchenTicketAdvanceView(APIView):
    permission_classes = (IsStaff,)

    def post(self, request, pk):
        serializer = AdvanceKitchenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ticket = KitchenTicket.objects.filter(pk=pk).first()
        if ticket is None:
            raise DomainError("TICKET_NOT_FOUND", "Kitchen ticket not found.")
        expected = serializer.validated_data.get("version")
        if expected is not None and expected != ticket.version:
            raise DomainError("VERSION_CONFLICT", "Kitchen ticket changed. Refresh and try again.", status_code=status.HTTP_409_CONFLICT)
        ticket = advance_kitchen_ticket(ticket, request.user, serializer.validated_data.get("notes", ""), request=request)
        return Response(KitchenTicketSerializer(ticket).data)
