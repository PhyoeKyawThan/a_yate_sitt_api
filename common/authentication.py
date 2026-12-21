from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken

from common.utils import hash_token
from users.models import GuestSession


class GuestPrincipal:
    is_authenticated = True
    is_anonymous = False
    is_guest = True
    is_staff = False
    is_superuser = False
    role = "GUEST"

    def __init__(self, guest_session):
        self.guest_session = guest_session
        self.guest_session_id = guest_session.pk
        self.pk = None
        self.id = None

    def __str__(self):
        return f"GuestSession({self.guest_session_id})"


class GuestAuthentication(BaseAuthentication):
    def authenticate(self, request):
        token = request.headers.get("X-Guest-Token")
        if not token:
            return None
        session = GuestSession.objects.filter(token_hash=hash_token(token)).first()
        if session is None or not session.is_valid:
            return None
        return GuestPrincipal(session), None


class AccountAuthentication(JWTAuthentication):
    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        if settings.ADMIN_MFA_REQUIRED and user.role == "ADMIN":
            if not validated_token.get("admin_mfa") or user.email.lower() not in settings.ADMIN_TOTP_SECRETS:
                raise InvalidToken("Administrator sign-in required.")
        return user
