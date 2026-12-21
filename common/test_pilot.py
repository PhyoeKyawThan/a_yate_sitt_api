import io
import secrets
from datetime import timedelta
from unittest.mock import patch

import pyotp
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import OperationalError
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from common.idempotency import DomainError
from common.models import AuditEvent
from orders.models import Order
from payments.models import Payment, PaymentAllocation, PaymentProof
from payments.services import _validate_image
from payments.tests import create_pending_proof
from users.models import User


@pytest.mark.django_db
def test_busy_guest_does_not_block_other_diners(monkeypatch):
    from django.core.cache.backends.locmem import LocMemCache
    from common.throttling import PrincipalRateThrottle, PublicAuthRateThrottle

    first, second = APIClient(), APIClient()
    for client in (first, second):
        session = client.post("/api/v1/auth/guest-sessions", {}, format="json")
        assert session.status_code == 201
        client.credentials(HTTP_X_GUEST_TOKEN=session.data["token"])

    # Apply the single-request budget only after both guest sessions exist.
    cache = LocMemCache("pilot-guest-limits", {})
    cache.clear()
    for throttle in (PrincipalRateThrottle, PublicAuthRateThrottle):
        monkeypatch.setattr(throttle, "cache", cache)
        monkeypatch.setattr(throttle, "get_rate", lambda self: "1/minute")
    assert first.get("/api/v1/notifications").status_code == 200
    assert first.get("/api/v1/notifications").status_code == 429
    assert second.get("/api/v1/notifications").status_code == 200

    # Changing guest identities cannot bypass the recovery budget for an IP.
    path = "/api/v1/auth/password-reset"
    assert first.post(path, {"email": "unknown@example.com"}).status_code == 200
    assert second.post(path, {"email": "unknown@example.com"}).status_code == 429


@pytest.mark.django_db
def test_admin_login_challenge_replay_and_legacy_token(settings):
    secret = pyotp.random_base32()
    email = "pilot-admin@example.com"
    password = secrets.token_urlsafe(24)
    admin = User.objects.create_user(email, password, role=User.Role.ADMIN)
    old = RefreshToken.for_user(admin).access_token
    settings.ADMIN_MFA_REQUIRED = True
    settings.ADMIN_TOTP_SECRETS = {}
    credentials = {"email": email, "password": password}
    client = APIClient()
    path = "/api/v1/auth/login"
    assert client.post(path, credentials).data["code"] == "ADMIN_OTP_UNAVAILABLE"
    settings.ADMIN_TOTP_SECRETS = {email: secret}
    challenge = client.post(path, credentials)
    assert challenge.status_code == 403 and challenge.data["code"] == "ADMIN_OTP_REQUIRED"
    assert "refresh" not in challenge.data and "access" not in challenge.data
    now = timezone.now()
    credentials["otp"] = pyotp.TOTP(secret).at(now)
    with patch("users.views.timezone.now", return_value=now):
        response = client.post(path, credentials)
        assert response.status_code == 200
        assert client.post(path, credentials).data["code"] == "ADMIN_OTP_INVALID"
    assert client.get("/api/v1/auth/me", HTTP_AUTHORIZATION=f"Bearer {old}").status_code == 401
    client.credentials(HTTP_AUTHORIZATION="Bearer " + response.data["access"])
    assert client.get("/api/v1/auth/me").status_code == 200
    settings.ADMIN_TOTP_SECRETS = {}
    assert client.get("/api/v1/auth/me").status_code == 401


@pytest.mark.django_db
def test_readiness_and_origin_restrictions(settings):
    client = APIClient()
    settings.CORS_ALLOWED_ORIGINS = ["https://menu.example"]
    path = "/api/v1/health/"
    response = client.get(path, HTTP_ORIGIN="https://menu.example")
    assert response.status_code == 200
    assert response["Access-Control-Allow-Origin"] == "https://menu.example"
    assert "no-store" in response["Cache-Control"]
    assert not client.get(path, HTTP_ORIGIN="https://unrelated.example").has_header("Access-Control-Allow-Origin")
    with patch("config.urls.connection.cursor", side_effect=OperationalError("private details")):
        unavailable = client.get(path)
    assert unavailable.status_code == 503 and unavailable.json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_retention_preview_and_apply_keep_audit_and_pending_images(settings):
    proof = create_pending_proof()
    image = proof.image
    name = image.name
    settings.PAYMENT_PROOF_RETENTION_DAYS = 0
    with pytest.raises(CommandError):
        call_command("purge_payment_proofs", apply=True)
    settings.PAYMENT_PROOF_RETENTION_DAYS = 7
    old = timezone.now() - timedelta(days=8)
    order = proof.payment.order
    order.status = Order.Status.COMPLETED
    order.completed_at = old
    order.save()
    call_command("purge_payment_proofs", apply=True)
    assert image.storage.exists(name)
    proof.status = PaymentProof.Status.APPROVED
    proof.reviewed_at = old
    proof.save()
    call_command("purge_payment_proofs", apply=True)
    assert image.storage.exists(name)
    payment = proof.payment
    payment.status = Payment.Status.APPROVED
    payment.save()
    PaymentAllocation.objects.create(payment=payment, order=order, amount=order.total)
    out = io.StringIO()
    call_command("purge_payment_proofs", stdout=out)
    assert "Would purge 1" in out.getvalue() and image.storage.exists(name)
    call_command("purge_payment_proofs", apply=True)
    call_command("purge_payment_proofs", apply=True)
    proof.refresh_from_db()
    assert not proof.image and not image.storage.exists(name)
    assert proof.checksum and proof.reviewed_at and proof.status == PaymentProof.Status.APPROVED
    assert AuditEvent.objects.filter(action="PAYMENT_IMAGE_PURGED").count() == 1
    client = APIClient()
    client.force_authenticate(User.objects.create_user("ops@example.com", role=User.Role.ADMIN))
    assert client.get(f"/api/v1/admin/payment-proofs/{proof.pk}/image").status_code == 404


def test_configured_scanner_fails_closed(settings):
    from orders.tests import png_upload

    settings.PAYMENT_PROOF_SCANNER = "/private/scanner"
    with patch("payments.services.subprocess.run") as scan:
        scan.return_value.returncode = 0
        assert _validate_image(png_upload())[1] == "PNG"
        scan.return_value.returncode = 1
        with pytest.raises(DomainError) as rejected:
            _validate_image(png_upload())
        assert rejected.value.code == "FILE_VALIDATION_FAILED"
        scan.side_effect = OSError("offline")
        with pytest.raises(DomainError) as unavailable:
            _validate_image(png_upload())
        assert unavailable.value.status_code == 503


def test_same_host_web_routes_keep_api_and_media_private(tmp_path, settings):
    import importlib
    from django.urls import Resolver404, resolve
    from config import urls

    (tmp_path / "index.html").write_text("<html>local web</html>")
    original = settings.FRONTEND_DIST_ROOT
    try:
        settings.FRONTEND_DIST_ROOT = str(tmp_path)
        importlib.reload(urls)
        patterns = tuple(urls.urlpatterns)
        for path in ("/", "/qr/example-token", "/register", "/reset-password", "/order/12", "/staff-admin/catalog"):
            assert resolve(path, urlconf=patterns).func is urls.frontend
        for path in ("/api/v1/unknown", "/media/payment_proofs/secret.jpg", "/.env"):
            with pytest.raises(Resolver404):
                resolve(path, urlconf=patterns)
    finally:
        settings.FRONTEND_DIST_ROOT = original
        importlib.reload(urls)
