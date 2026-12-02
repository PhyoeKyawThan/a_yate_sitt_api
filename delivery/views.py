from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from common.idempotency import DomainError
from common.permissions import IsAdmin
from delivery.models import DeliveryDetails
from delivery.serializers import DeliveryDetailsSerializer, DeliveryStatusSerializer
from delivery.services import update_delivery_status
from orders.models import Order


class DeliveryOrderListView(APIView):
    permission_classes = (IsAdmin,)

    def get(self, request):
        queryset = DeliveryDetails.objects.select_related("order__customer", "order__table_session").prefetch_related("order__items__selections", "order__payments").all()
        delivery_status = request.query_params.get("status")
        if delivery_status:
            queryset = queryset.filter(status=delivery_status)
        return Response(DeliveryDetailsSerializer(queryset, many=True, context={"request": request}).data)


class DeliveryStatusView(APIView):
    permission_classes = (IsAdmin,)

    def patch(self, request, pk):
        order = Order.objects.filter(pk=pk, channel=Order.Channel.DELIVERY).first()
        if order is None:
            raise DomainError("DELIVERY_NOT_FOUND", "Delivery order not found.")
        serializer = DeliveryStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        details = update_delivery_status(order, serializer.validated_data["status"], request.user, request=request)
        return Response(DeliveryDetailsSerializer(details, context={"request": request}).data)
