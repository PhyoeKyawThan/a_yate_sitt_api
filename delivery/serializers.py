from rest_framework import serializers

from delivery.models import DeliveryDetails
from orders.serializers import OrderSerializer


class DeliveryDetailsSerializer(serializers.ModelSerializer):
    order = OrderSerializer(read_only=True)

    class Meta:
        model = DeliveryDetails
        fields = ("id", "order", "contact_name", "phone", "address", "landmark", "notes", "status", "created_at", "updated_at")


class DeliveryStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=(DeliveryDetails.Status.OUT_FOR_DELIVERY, DeliveryDetails.Status.COMPLETED))
