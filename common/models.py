from django.db import models


class AuditEvent(models.Model):
    action = models.CharField(max_length=100)
    actor_user = models.ForeignKey("users.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_events")
    actor_guest = models.ForeignKey("users.GuestSession", null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_events")
    actor_role = models.CharField(max_length=30)
    target_type = models.CharField(max_length=100)
    target_id = models.CharField(max_length=100)
    reason = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    request_id = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = (
            models.Index(fields=("target_type", "target_id")),
            models.Index(fields=("action", "created_at")),
        )

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("Audit events are append-only")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Audit events cannot be deleted")


class IdempotencyRecord(models.Model):
    actor_key = models.CharField(max_length=150)
    operation = models.CharField(max_length=100)
    key = models.CharField(max_length=100)
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField(null=True, blank=True)
    response_body = models.JSONField(null=True, blank=True)
    resource_type = models.CharField(max_length=100, blank=True)
    resource_id = models.CharField(max_length=100, blank=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("actor_key", "operation", "key"), name="unique_idempotency_record"),
        )
        indexes = (models.Index(fields=("expires_at",)),)
