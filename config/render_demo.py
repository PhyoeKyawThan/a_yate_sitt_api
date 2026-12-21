"""Private Render client demo. Production continues to use config.settings."""
import json
import os
import re
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

_host = os.getenv("RENDER_EXTERNAL_HOSTNAME", "")
if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.onrender\.com", _host):
    raise ImproperlyConfigured("The demo needs its Render service hostname.")

# Blueprint-generated values contain 256 random bits encoded as 44 characters.
_key = os.getenv("DEMO_SIGNING_KEY", "")
DEMO_ACCESS_CODE = os.getenv("DEMO_ACCESS_CODE", "")
DEMO_PASSWORDS = {
    role: os.getenv(f"DEMO_{role}_PASSWORD", "") for role in ("ADMIN", "KITCHEN", "CASHIER", "CUSTOMER")
}
_credentials = [_key, DEMO_ACCESS_CODE, *DEMO_PASSWORDS.values()]
if len(set(_credentials)) != len(_credentials) or any(len(value) < 32 for value in _credentials):
    raise ImproperlyConfigured("Use independent generated secrets for all demo credentials.")

os.environ.update(
    PYTHON_DOTENV_DISABLED="1", DJANGO_DEBUG="False", DJANGO_SECRET_KEY=_key.encode().hex(),
    DJANGO_ALLOWED_HOSTS=_host, FRONTEND_BASE_URL=f"https://{_host}", CORS_ALLOWED_ORIGINS=f"https://{_host}",
    FRONTEND_DIST_ROOT=os.getenv("DEMO_WEB_EXPORT") or str(Path(__file__).resolve().parents[2] / "frontend" / "dist"),
    DJANGO_DB_SSLMODE="require", DJANGO_EMAIL_BACKEND="django.core.mail.backends.dummy.EmailBackend",
    ADMIN_TOTP_SECRETS=json.dumps({"admin@demo.example": os.getenv("DEMO_ADMIN_TOTP", "")}),
)

from .settings import *  # noqa: E402,F403

if not CLIENT_DEMO or DEBUG or DATABASES["default"]["PORT"] == "6543":
    raise ImproperlyConfigured("Use config.render_demo and a session-mode database connection.")

INSTALLED_APPS = [*INSTALLED_APPS, "client_demo"]
MIDDLEWARE = [*MIDDLEWARE, "client_demo.access.DemoAccess"]
STORAGES = {
    "default": {"BACKEND": "client_demo.storage.PrivateStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
SECURE_SSL_REDIRECT = True
# Render's internal readiness check may arrive over plain HTTP.
SECURE_REDIRECT_EXEMPT = [r"^api/v1/health/$"]
