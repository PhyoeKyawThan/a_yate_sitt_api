from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from common.models import AuditEvent
from orders.models import Order
from payments.models import PaymentProof
from payments.services import payable_balance


class Command(BaseCommand):
    help = "Preview old reviewed images on fully settled, completed orders. Require --apply for deletion."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        days = settings.PAYMENT_PROOF_RETENTION_DAYS
        if days < 1:
            raise CommandError("Retention disabled. Obtain owner approval and set PAYMENT_PROOF_RETENTION_DAYS.")
        cutoff = timezone.now() - timedelta(days=days)
        candidates = PaymentProof.objects.filter(
            reviewed_at__lt=cutoff, payment__order__completed_at__lt=cutoff,
            payment__order__status=Order.Status.COMPLETED,
        ).exclude(status=PaymentProof.Status.PENDING_REVIEW).exclude(image="")
        count = 0
        for pk, order_id in candidates.values_list("pk", "payment__order_id").iterator():
            with transaction.atomic():
                order = Order.objects.select_for_update().get(pk=order_id)
                proof = candidates.select_for_update().filter(pk=pk).first()
                if not proof or payable_balance(order) or order.refunds.exists():
                    continue
                count += 1
                if options["apply"]:
                    # Missing files are safe to retry after an interrupted run.
                    proof.image.delete(save=False)
                    proof.original_name = ""
                    proof.save(update_fields=("image", "original_name"))
                    AuditEvent.objects.create(
                        action="PAYMENT_IMAGE_PURGED", actor_role="SYSTEM", target_type="PaymentProof",
                        target_id=str(pk), metadata={"retention_days": days},
                    )
        self.stdout.write(f"{'Purged' if options['apply'] else 'Would purge'} {count} image(s).")
