from types import SimpleNamespace

from rest_framework.authentication import BaseAuthentication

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
