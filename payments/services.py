import hashlib
import subprocess
import uuid
from io import BytesIO

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from common.audit import record_audit
from common.idempotency import DomainError
from orders.models import Order
from orders.services import actor_parts, lock_order, touch_order, transition_order
from payments.models import Payment, PaymentAllocation, PaymentProof, Refund
from users.models import User


SETTLED_PAYMENT_STATUSES = {
    Payment.Status.APPROVED,
    Payment.Status.RECEIVED,
    Payment.Status.PARTIALLY_REFUNDED,
    Payment.Status.REFUNDED,
}


def create_online_payment(order, method):
    return Payment.objects.create(
        order=order,
        method=method,
        amount=order.total,
        status=Payment.Status.AWAITING_REVIEW,
    )


def settled_amount(order):
    allocated = PaymentAllocation.objects.filter(order=order, payment__status__in=SETTLED_PAYMENT_STATUSES).aggregate(total=Sum("amount"))["total"] or 0
    refunded = Refund.objects.filter(order=order, status=Refund.Status.COMPLETED).aggregate(total=Sum("amount"))["total"] or 0
    return max(allocated - refunded, 0)


def payable_balance(order):
    return max(order.total - settled_amount(order), 0)


def _validate_image(upload):
    if upload.size > settings.MAX_PAYMENT_PROOF_MB * 1024 * 1024:
        raise DomainError("FILE_VALIDATION_FAILED", "Payment proof exceeds the maximum file size.")
    allowed = {"JPEG", "PNG", "WEBP"}
    content = upload.read()
    upload.seek(0)
    try:
        image = Image.open(BytesIO(content))
        if image.width * image.height > 20_000_000:
            raise DomainError("FILE_VALIDATION_FAILED", "Payment proof dimensions are too large.")
        image_format = image.format
        image.verify()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise DomainError("FILE_VALIDATION_FAILED", "Payment proof must be a valid image.")
    if image_format not in allowed:
        raise DomainError("FILE_VALIDATION_FAILED", "Only JPEG, PNG, and WebP images are accepted.")
    if settings.PAYMENT_PROOF_SCANNER:
        try:
            result = subprocess.run(
                [settings.PAYMENT_PROOF_SCANNER], input=content, timeout=8, env={},
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise DomainError("SCAN_UNAVAILABLE", "Proof screening unavailable. Retry later.", status_code=503)
        if result.returncode == 1:
            raise DomainError("FILE_VALIDATION_FAILED", "Payment proof failed security screening.")
        if result.returncode != 0:
            raise DomainError("SCAN_UNAVAILABLE", "Proof screening unavailable. Retry later.", status_code=503)
    return content, image_format


@transaction.atomic
def upload_payment_proof(order, upload, reference, amount, principal, request=None):
    order = lock_order(order)
    if order.status not in {Order.Status.PENDING, Order.Status.AWAITING_PAYMENT_REVIEW}:
        raise DomainError("PAYMENT_PROOF_NOT_ALLOWED", "Payment proof can be uploaded only for pending payment review.")
    payment = order.payments.filter(method__in={Payment.Method.KPAY, Payment.Method.WAVEPAY}).order_by("-created_at").first()
    if payment is None:
        raise DomainError("PAYMENT_PROOF_REQUIRED", "No online payment exists for this order.")
    if payment.proofs.filter(status=PaymentProof.Status.PENDING_REVIEW).exists():
        raise DomainError("PAYMENT_PROOF_PENDING", "A payment proof is already awaiting review.")
    if int(amount) != payable_balance(order):
        raise DomainError("INVALID_PAYMENT_AMOUNT", "Proof amount must match the outstanding balance.")
    content, image_format = _validate_image(upload)
    checksum = hashlib.sha256(content).hexdigest()
    user, guest, _ = actor_parts(principal)
    payment.reference = reference[:120]
    payment.save(update_fields=("reference",))
    already_reviewing = order.status == Order.Status.AWAITING_PAYMENT_REVIEW
    if order.status == Order.Status.PENDING:
        payment.status = Payment.Status.AWAITING_REVIEW
        payment.save(update_fields=("status",))
        order = transition_order(order, Order.Status.AWAITING_PAYMENT_REVIEW, principal, metadata={"payment_id": payment.pk})
    original_name = upload.name[:200]
    upload.name = f"{uuid.uuid4().hex}.{image_format.lower()}"
    proof = PaymentProof.objects.create(
        payment=payment,
        image=upload,
        original_name=original_name,
        mime_type=Image.MIME.get(image_format, "application/octet-stream"),
        size=len(content),
        checksum=checksum,
        uploaded_by=user,
    )
    if request is not None:
        record_audit(request, "PAYMENT_PROOF_UPLOADED", proof, metadata={"payment_id": payment.pk, "order_id": order.pk})
    from notifications.services import notify_payment_proof
    if already_reviewing:
        notify_payment_proof(order)
    return proof


@transaction.atomic
def review_payment_proof(proof, approve, admin, note="", request=None):
    lock_order(proof.payment.order)
    proof = PaymentProof.objects.select_for_update().select_related("payment__order").get(pk=proof.pk)
    if proof.status != PaymentProof.Status.PENDING_REVIEW:
        raise DomainError("PROOF_ALREADY_REVIEWED", "This proof has already been reviewed.")
    payment = proof.payment
    order = payment.order
    proof.reviewed_by = admin
    proof.reviewed_at = timezone.now()
    proof.review_note = note
    if approve:
        if not note:
            raise DomainError("NOTE_REQUIRED", "Add a short review note.")
        proof.status = PaymentProof.Status.APPROVED
        payment.status = Payment.Status.APPROVED
        payment.reviewed_by = admin
        payment.reviewed_at = timezone.now()
        payment.review_note = note
        proof.save()
        payment.save(update_fields=("status", "reviewed_by", "reviewed_at", "review_note"))
        allocate_payment(payment, order, payment.amount, admin)
        order = transition_order(order, Order.Status.CONFIRMED, admin, metadata={"payment_id": payment.pk, "proof_id": proof.pk}, request=request)
        action = "PAYMENT_PROOF_APPROVED"
    else:
        if not note:
            raise DomainError("REASON_REQUIRED", "A rejection reason is required.")
        proof.status = PaymentProof.Status.REJECTED
        payment.status = Payment.Status.REJECTED
        payment.reviewed_by = admin
        payment.reviewed_at = timezone.now()
        payment.review_note = note
        proof.save()
        payment.save(update_fields=("status", "reviewed_by", "reviewed_at", "review_note"))
        order = transition_order(order, Order.Status.PENDING, admin, reason=note, metadata={"proof_id": proof.pk}, request=request)
        action = "PAYMENT_PROOF_REJECTED"
    if request is not None:
        record_audit(request, action, proof, reason=note, metadata={"payment_id": payment.pk, "order_id": order.pk})
    return proof


@transaction.atomic
def allocate_payment(payment, order, amount, actor, request=None):
    order = lock_order(order)
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.order_id != order.pk:
        raise DomainError("PAYMENT_ORDER_MISMATCH", "Payment belongs to a different order.")
    if order.status in {Order.Status.DRAFT, Order.Status.CANCELLED}:
        raise DomainError("ORDER_NOT_PAYABLE", "Payments can be allocated only to submitted, non-cancelled orders.")
    amount = int(amount)
    if amount <= 0:
        raise DomainError("INVALID_PAYMENT_ALLOCATION", "Allocation amount must be positive.")
    if payment.status not in {Payment.Status.APPROVED, Payment.Status.RECEIVED, Payment.Status.PARTIALLY_REFUNDED, Payment.Status.REFUNDED}:
        raise DomainError("PAYMENT_NOT_SETTLED", "Only approved or received payments can be allocated.")
    already_allocated = payment.allocations.aggregate(total=Sum("amount"))["total"] or 0
    if already_allocated + amount > payment.amount:
        raise DomainError("INVALID_PAYMENT_ALLOCATION", "Allocation exceeds the payment amount.")
    if amount > payable_balance(order):
        raise DomainError("INVALID_PAYMENT_ALLOCATION", "Allocation exceeds the outstanding order balance.")
    allocation, created = PaymentAllocation.objects.get_or_create(
        payment=payment,
        order=order,
        defaults={"amount": amount, "created_by": actor},
    )
    if not created:
        raise DomainError("INVALID_PAYMENT_ALLOCATION", "This payment is already allocated to the order.")
    touch_order(order)
    if request is not None:
        record_audit(request, "PAYMENT_ALLOCATED", allocation, metadata={"payment_id": payment.pk, "order_id": order.pk, "amount": amount})
    return allocation


@transaction.atomic
def record_cash_payment(order, amount, actor, shift=None, request=None):
    if actor.role not in {User.Role.ADMIN, User.Role.CASHIER}:
        raise DomainError("PERMISSION_DENIED", "Only admins and cashiers can record cash.", status_code=403)
    order = lock_order(order)
    if order.status in {Order.Status.DRAFT, Order.Status.CANCELLED}:
        raise DomainError("ORDER_NOT_PAYABLE", "Cash can be recorded only for submitted, non-cancelled orders.")
    if order.status == Order.Status.AWAITING_PAYMENT_REVIEW:
        raise DomainError("ONLINE_PAYMENT_REVIEW_REQUIRED", "Resolve the online payment review before recording cash.")
    if order.channel == Order.Channel.DINE_IN_QR and order.status == Order.Status.PENDING:
        raise DomainError("ACCEPTANCE_REQUIRED", "Accept the table ticket first.")
    if order.payment_method in {Order.PaymentMethod.KPAY, Order.PaymentMethod.WAVEPAY}:
        raise DomainError("ONLINE_PAYMENT_REVIEW_REQUIRED", "Resolve the wallet payment through review.")
    amount = int(amount)
    if amount <= 0 or amount > payable_balance(order):
        raise DomainError("INVALID_PAYMENT_ALLOCATION", "Cash amount must be positive and cannot exceed the balance.")
    payment = Payment.objects.create(
        order=order,
        method=Payment.Method.CASH,
        amount=amount,
        status=Payment.Status.RECEIVED,
        shift=shift,
        created_by=actor,
    )
    allocate_payment(payment, order, amount, actor, request=None)
    if request is not None:
        record_audit(request, "CASH_PAYMENT_RECORDED", payment, metadata={"order_id": order.pk, "amount": amount})
    return payment


@transaction.atomic
def refund_payment(payment, amount, reason, admin, request=None):
    if admin.role != User.Role.ADMIN:
        raise DomainError("PERMISSION_DENIED", "Only admins can issue refunds.", status_code=403)
    order = lock_order(payment.order)
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status not in SETTLED_PAYMENT_STATUSES:
        raise DomainError("PAYMENT_NOT_REFUNDABLE", "Only settled payments can be refunded.")
    if not payment.allocations.exists():
        raise DomainError("PAYMENT_NOT_ALLOCATED", "Payment must be allocated before it can be refunded.")
    amount = int(amount)
    already_refunded = payment.refunds.filter(status=Refund.Status.COMPLETED).aggregate(total=Sum("amount"))["total"] or 0
    allocated = payment.allocations.aggregate(total=Sum("amount"))["total"] or 0
    if amount <= 0 or already_refunded + amount > min(allocated, payment.amount):
        raise DomainError("INVALID_REFUND_AMOUNT", "Refund exceeds the refundable amount.")
    if not reason:
        raise DomainError("REASON_REQUIRED", "A refund reason is required.")
    refund = Refund.objects.create(payment=payment, order=payment.order, amount=amount, reason=reason, created_by=admin)
    if already_refunded + amount == payment.amount:
        payment.status = Payment.Status.REFUNDED
    else:
        payment.status = Payment.Status.PARTIALLY_REFUNDED
    payment.save(update_fields=("status",))
    touch_order(order)
    if request is not None:
        record_audit(request, "REFUND_CREATED", refund, reason=reason, metadata={"payment_id": payment.pk, "amount": amount})
    return refund
