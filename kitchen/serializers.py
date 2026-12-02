from rest_framework import serializers

from kitchen.models import KitchenTicket, KitchenTicketItem


class KitchenTicketItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = KitchenTicketItem
        fields = ("id", "name", "quantity", "notes", "selections", "station")


class KitchenTicketSerializer(serializers.ModelSerializer):
    items = KitchenTicketItemSerializer(many=True, read_only=True)
    order_id = serializers.IntegerField(read_only=True)
    channel = serializers.CharField(source="order.channel", read_only=True)
    table_label = serializers.SerializerMethodField()
    payment_status = serializers.SerializerMethodField()

    class Meta:
        model = KitchenTicket
        fields = ("id", "order_id", "channel", "table_label", "payment_status", "status", "station", "notes", "version", "created_at", "updated_at", "items")

    def get_table_label(self, obj):
        if obj.order.table_session_id:
            return obj.order.table_session.table.label
        return None

    def get_payment_status(self, obj):
        return [
            {"method": payment.method, "status": payment.status, "amount": payment.amount}
            for payment in obj.order.payments.all()
        ]


class AdvanceKitchenSerializer(serializers.Serializer):
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True)
    version = serializers.IntegerField(required=False)
