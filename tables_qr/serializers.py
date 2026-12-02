from rest_framework import serializers

from tables_qr.models import PhysicalTable, TableMembership, TableSession


class PhysicalTableSerializer(serializers.ModelSerializer):
    status = serializers.CharField(read_only=True)
    active_session_id = serializers.SerializerMethodField()

    class Meta:
        model = PhysicalTable
        fields = ("id", "label", "capacity", "is_active", "status", "active_session_id", "created_at")

    def get_active_session_id(self, obj):
        session = obj.sessions.filter(status=TableSession.Status.ACTIVE).first()
        return session.pk if session else None


class TableMembershipSerializer(serializers.ModelSerializer):
    class Meta:
        model = TableMembership
        fields = ("id", "display_name", "joined_at", "left_at")


class TableSessionSerializer(serializers.ModelSerializer):
    table = PhysicalTableSerializer(read_only=True)
    memberships = TableMembershipSerializer(many=True, read_only=True)
    draft_order = serializers.SerializerMethodField()

    class Meta:
        model = TableSession
        fields = ("id", "table", "status", "bill_requested", "version", "opened_at", "closed_at", "memberships", "draft_order")

    def get_draft_order(self, obj):
        from orders.serializers import OrderSerializer
        order = getattr(obj, "draft_order", None)
        return OrderSerializer(order, context=self.context).data if order else None


class JoinTableSerializer(serializers.Serializer):
    qr_token = serializers.CharField()
    display_name = serializers.CharField(max_length=100, required=False, allow_blank=True)


class SubmitTableSerializer(serializers.Serializer):
    payment_method = serializers.ChoiceField(choices=("CASH", "KPAY", "WAVEPAY"))
    version = serializers.IntegerField(required=False)
