from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone


def send_password_reset_email(user, token):
    base_url = getattr(settings, "FRONTEND_BASE_URL", "http://localhost:8081")
    reset_url = f"{base_url.rstrip('/')}/reset-password?token={token}"
    send_mail(
        subject="Reset your A Yate Sit password",
        message=f"Reset your password using this link:\n{reset_url}\n\nIf you did not ask for this, you can ignore the message.",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )


def send_verification_email(profile, token):
    base_url = getattr(settings, "FRONTEND_BASE_URL", "http://localhost:8081")
    verification_url = f"{base_url.rstrip('/')}/auth/verify?token={token}"
    send_mail(
        subject="Verify your A Yate Sit account",
        message=f"Verify your email using this link:\n{verification_url}\n\nThis link is for account verification only.",
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[profile.user.email],
        fail_silently=False,
    )
    profile.verification_sent_at = timezone.now()
    profile.save(update_fields=("verification_sent_at",))
