from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class PhysicalTable(models.Model):
    label = models.CharField(max_length=30, unique=True)
    capacity = models.PositiveIntegerField(default=2)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("label",)

    def __str__(self):
        return self.label

    @property
    def status(self):
        session = self.sessions.filter(status=TableSession.Status.ACTIVE).first()
        if session is None:
            return "AVAILABLE"
        if session.bill_requested:
            return "BILL_REQUESTED"
        return "OCCUPIED"


class TableQRToken(models.Model):
    table = models.ForeignKey(PhysicalTable, on_delete=models.CASCADE, related_name="qr_tokens")
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="table_qr_tokens")
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_valid(self):
        return self.revoked_at is None and self.expires_at > timezone.now()

    def __str__(self):
        return f"QR for {self.table.label}"


class TableSession(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        CLOSED = "CLOSED", "Closed"

    table = models.ForeignKey(PhysicalTable, on_delete=models.PROTECT, related_name="sessions")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    bill_requested = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)
    opened_by_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="opened_table_sessions")
    opened_by_guest = models.ForeignKey("users.GuestSession", null=True, blank=True, on_delete=models.SET_NULL, related_name="opened_table_sessions")
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="closed_table_sessions")

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("table",), condition=models.Q(status="ACTIVE"), name="one_active_session_per_table"),
        )
        ordering = ("-opened_at",)

    def __str__(self):
        return f"{self.table.label} session #{self.pk}"


class TableMembership(models.Model):
    table_session = models.ForeignKey(TableSession, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="table_memberships")
    guest_session = models.ForeignKey("users.GuestSession", null=True, blank=True, on_delete=models.CASCADE, related_name="table_memberships")
    display_name = models.CharField(max_length=100, blank=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("table_session", "user"), condition=models.Q(user__isnull=False), name="unique_user_table_membership"),
            models.UniqueConstraint(fields=("table_session", "guest_session"), condition=models.Q(guest_session__isnull=False), name="unique_guest_table_membership"),
            models.CheckConstraint(condition=models.Q(user__isnull=False) ^ models.Q(guest_session__isnull=False), name="membership_requires_user_or_guest"),
        )

    def __str__(self):
        return self.display_name or f"Membership #{self.pk}"
