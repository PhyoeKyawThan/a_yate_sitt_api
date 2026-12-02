from rest_framework import serializers

from common.models import AuditEvent
from operations.models import CashMovement, Receipt, RestaurantProfile, Shift


class RestaurantProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = RestaurantProfile
        fields = ("id", "name", "name_mm", "phone", "address", "currency", "opening_time", "closing_time", "receipt_prefix")


class ShiftSerializer(serializers.ModelSerializer):
    expected_cash_now = serializers.SerializerMethodField()

    class Meta:
        model = Shift
        fields = ("id", "cashier", "status", "opening_float", "expected_cash", "counted_cash", "variance", "note", "opened_at", "closed_at", "expected_cash_now")

    def get_expected_cash_now(self, obj):
        from operations.services import calculate_expected_cash
        return calculate_expected_cash(obj) if obj.status == Shift.Status.OPEN else obj.expected_cash


class OpenShiftSerializer(serializers.Serializer):
    opening_float = serializers.IntegerField(min_value=0, default=0)


class CashMovementSerializer(serializers.ModelSerializer):
    class Meta:
        model = CashMovement
        fields = ("id", "shift", "kind", "amount", "reason", "created_at")


class CashMovementCreateSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=CashMovement.Kind.values)
    amount = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=300)


class CloseShiftSerializer(serializers.Serializer):
    counted_cash = serializers.IntegerField(min_value=0)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class ReceiptSerializer(serializers.ModelSerializer):
    class Meta:
        model = Receipt
        fields = ("id", "number", "issued_at", "printed_at")


class AuditEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditEvent
        fields = ("id", "action", "actor_role", "target_type", "target_id", "reason", "metadata", "request_id", "created_at")
