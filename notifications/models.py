from django.conf import settings
from django.db import models


class Device(models.Model):
    class Platform(models.TextChoices):
        WEB = "web", "Web"
        ANDROID = "android", "Android"
        IOS = "ios", "iOS"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="notification_devices")
    guest_session = models.ForeignKey("users.GuestSession", null=True, blank=True, on_delete=models.CASCADE, related_name="notification_devices")
    platform = models.CharField(max_length=20, choices=Platform.choices)
    installation_id = models.CharField(max_length=64, unique=True)
    expo_push_token = models.CharField(max_length=255, blank=True)
    enabled = models.BooleanField(default=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.CheckConstraint(
                condition=models.Q(user__isnull=False) ^ models.Q(guest_session__isnull=False),
                name="device_requires_user_or_guest",
            ),
            models.UniqueConstraint(
                fields=("expo_push_token",),
                condition=~models.Q(expo_push_token=""),
                name="unique_expo_push_token",
            ),
        )

    def __str__(self):
        return f"{self.platform}:{self.installation_id}"


class Notification(models.Model):
    class PushStatus(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        INBOX = "INBOX", "Inbox only"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    recipient_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="notifications")
    recipient_guest = models.ForeignKey("users.GuestSession", null=True, blank=True, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=140)
    body = models.TextField()
    kind = models.CharField(max_length=40)
    data = models.JSONField(default=dict, blank=True)
    push_status = models.CharField(max_length=20, choices=PushStatus.choices, default=PushStatus.QUEUED)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "id")
        constraints = (
            models.CheckConstraint(
                condition=models.Q(recipient_user__isnull=False) ^ models.Q(recipient_guest__isnull=False),
                name="notification_requires_one_recipient",
            ),
        )
        indexes = (
            models.Index(fields=("recipient_user", "created_at")),
            models.Index(fields=("recipient_guest", "created_at")),
            models.Index(fields=("recipient_user", "read_at")),
            models.Index(fields=("recipient_guest", "read_at")),
        )

    def __str__(self):
        return self.title


class NotificationDispatch(models.Model):
    class Status(models.TextChoices):
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name="dispatches")
    device = models.ForeignKey(Device, null=True, blank=True, on_delete=models.SET_NULL, related_name="dispatches")
    status = models.CharField(max_length=20, choices=Status.choices)
    provider_id = models.CharField(max_length=120, blank=True)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "id")

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("Notification dispatches are append-only")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Notification dispatches cannot be deleted")
