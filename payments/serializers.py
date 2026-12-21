from rest_framework import serializers

from payments.models import Payment, PaymentAllocation, PaymentProof, Refund


class PaymentProofSerializer(serializers.ModelSerializer):
    order_id = serializers.IntegerField(source="payment.order_id", read_only=True)
    order_total = serializers.IntegerField(source="payment.order.total", read_only=True)
    payment_method = serializers.CharField(source="payment.method", read_only=True)
    reference = serializers.CharField(source="payment.reference", read_only=True)
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = PaymentProof
        fields = (
            "id", "payment", "order_id", "order_total", "payment_method", "reference", "status", "original_name",
            "mime_type", "size", "review_note", "created_at", "reviewed_at", "image_url",
        )

    def get_image_url(self, obj):
        request = self.context.get("request")
        if request is None or not obj.image:
            return None
        return request.build_absolute_uri(f"/api/v1/admin/payment-proofs/{obj.pk}/image")


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = ("id", "order", "method", "amount", "status", "reference", "review_note", "created_at", "reviewed_at")


class PaymentAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentAllocation
        fields = ("id", "payment", "order", "amount", "created_at")


class RefundSerializer(serializers.ModelSerializer):
    class Meta:
        model = Refund
        fields = ("id", "payment", "order", "amount", "reason", "status", "created_at")


class PaymentProofUploadSerializer(serializers.Serializer):
    image = serializers.FileField()
    reference = serializers.CharField(max_length=120, required=False, allow_blank=True)
    amount = serializers.IntegerField(min_value=1)


class ProofReviewSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class CashPaymentSerializer(serializers.Serializer):
    amount = serializers.IntegerField(min_value=1)
    shift_id = serializers.IntegerField()


class AllocationSerializer(serializers.Serializer):
    payment_id = serializers.IntegerField()
    amount = serializers.IntegerField(min_value=1)


class RefundCreateSerializer(serializers.Serializer):
    payment_id = serializers.IntegerField()
    amount = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=500)
