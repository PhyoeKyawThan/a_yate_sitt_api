from rest_framework import serializers

from orders.models import Order, OrderEvent, OrderItem, OrderItemSelection


class OrderItemSelectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderItemSelection
        fields = ("id", "kind", "option_id", "name", "quantity", "price_delta")


class OrderItemSerializer(serializers.ModelSerializer):
    selections = OrderItemSelectionSerializer(many=True, read_only=True)
    added_by = serializers.SerializerMethodField()

    class Meta:
        model = OrderItem
        fields = ("id", "menu_item", "name_snapshot", "unit_price", "quantity", "line_total", "notes", "selections", "added_by")

    def get_added_by(self, obj):
        if obj.added_by_membership_id is None:
            return None
        membership = obj.added_by_membership
        return {"id": membership.pk, "display_name": membership.display_name}


class PaymentSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    method = serializers.CharField()
    amount = serializers.IntegerField()
    status = serializers.CharField()
    reference = serializers.CharField(allow_blank=True)


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    events = serializers.SerializerMethodField()
    payments = serializers.SerializerMethodField()
    delivery = serializers.SerializerMethodField()
    receipt = serializers.SerializerMethodField()
    payable_balance = serializers.SerializerMethodField()
    table = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    def get_can_cancel(self, obj):
        from orders.services import owns_order
        principal = getattr(self.context.get("request"), "user", None)
        return obj.status == Order.Status.PENDING and owns_order(principal, obj)

    class Meta:
        model = Order
        fields = (
            "id", "channel", "status", "payment_method", "subtotal", "delivery_fee", "total", "currency",
            "customer_note", "cancellation_reason", "version", "submitted_at", "completed_at", "cancelled_at",
            "created_at", "items", "events", "payments", "delivery", "receipt", "payable_balance", "table", "can_cancel",
        )

    def get_events(self, obj):
        return [{
            "id": event.pk,
            "from_status": event.from_status,
            "to_status": event.to_status,
            "actor_role": event.actor_role,
            "reason": event.reason,
            "created_at": event.created_at,
        } for event in obj.events.all()]

    def get_payments(self, obj):
        result = []
        for payment in obj.payments.all():
            allocations = list(payment.allocations.all())
            allocated = sum(entry.amount for entry in allocations)
            refunded = sum(entry.amount for entry in payment.refunds.all() if entry.status == "COMPLETED")
            settled = payment.status in {"RECEIVED", "APPROVED", "PARTIALLY_REFUNDED"}
            result.append({
                "id": payment.pk, "method": payment.method, "amount": payment.amount,
                "status": payment.status, "reference": payment.reference,
                "refundable_amount": max(0, min(payment.amount, allocated) - refunded) if settled else 0,
                "allocatable_amount": payment.amount if settled and not allocations else 0,
                "proof_pending": any(proof.status == "PENDING_REVIEW" for proof in payment.proofs.all()),
            })
        return result

    def get_delivery(self, obj):
        if not hasattr(obj, "delivery_details"):
            return None
        details = obj.delivery_details
        return {
            "id": details.pk,
            "contact_name": details.contact_name,
            "phone": details.phone,
            "address": details.address,
            "landmark": details.landmark,
            "notes": details.notes,
            "status": details.status,
        }

    def get_receipt(self, obj):
        if not hasattr(obj, "receipt"):
            return None
        receipt = obj.receipt
        return {"id": receipt.pk, "number": receipt.number, "issued_at": receipt.issued_at}

    def get_payable_balance(self, obj):
        if obj.status == Order.Status.DRAFT:
            return obj.total
        from payments.services import SETTLED_PAYMENT_STATUSES, payable_balance
        prefetched = getattr(obj, "_prefetched_objects_cache", {})
        if "payment_allocations" in prefetched and "refunds" in prefetched:
            allocated = sum(a.amount for a in obj.payment_allocations.all() if a.payment.status in SETTLED_PAYMENT_STATUSES)
            refunded = sum(r.amount for r in obj.refunds.all() if r.status == "COMPLETED")
            return max(0, obj.total - max(0, allocated - refunded))
        return payable_balance(obj)

    def get_table(self, obj):
        if obj.table_session_id is None:
            return None
        return {"id": obj.table_session.table_id, "label": obj.table_session.table.label, "session_id": obj.table_session_id,
                    "version": obj.table_session.version, "bill_requested": obj.table_session.bill_requested,
                    "status": obj.table_session.status}


class ModifierInputSerializer(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=20)


class OrderItemInputSerializer(serializers.Serializer):
    menu_item_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, max_value=99, default=1)
    variant_option_ids = serializers.ListField(child=serializers.IntegerField(), required=False, default=list)
    modifier_options = ModifierInputSerializer(many=True, required=False, default=list)
    notes = serializers.CharField(max_length=300, required=False, allow_blank=True)

    def validate_modifier_options(self, value):
        for option in value:
            if "id" not in option or "quantity" not in option:
                raise serializers.ValidationError("Each modifier needs id and quantity.")
        if len({option["id"] for option in value}) != len(value):
            raise serializers.ValidationError("Select each modifier once.")
        return value


class DeliveryInputSerializer(serializers.Serializer):
    contact_name = serializers.CharField(max_length=150)
    phone = serializers.CharField(max_length=30)
    address = serializers.CharField(max_length=500)
    landmark = serializers.CharField(max_length=200, required=False, allow_blank=True)
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True)


class OrderCreateSerializer(serializers.Serializer):
    expected_total = serializers.IntegerField(required=False, min_value=0)
    channel = serializers.ChoiceField(choices=(Order.Channel.PICKUP, Order.Channel.DELIVERY))
    items = serializers.ListField(child=OrderItemInputSerializer(), allow_empty=False)
    payment_method = serializers.ChoiceField(choices=Order.PaymentMethod.values)
    delivery = DeliveryInputSerializer(required=False)
    customer_note = serializers.CharField(max_length=500, required=False, allow_blank=True)

    def validate(self, attrs):
        if attrs["channel"] == Order.Channel.DELIVERY and not attrs.get("delivery"):
            raise serializers.ValidationError({"delivery": "Delivery details are required."})
        return attrs


class CancelOrderSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True)
