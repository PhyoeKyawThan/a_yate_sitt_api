import base64
import binascii
import json
import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
CLIENT_DEMO = os.environ.get("DJANGO_SETTINGS_MODULE") == "config.render_demo"
if not CLIENT_DEMO:
    load_dotenv(BASE_DIR / ".env")

DEV_SECRET_KEY = "dev-only-change-me-in-production"


def env_bool(name, default=False):
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "on"}


def env_list(name, default):
    return [item.strip() for item in os.getenv(name, ",".join(default)).split(",") if item.strip()]


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", DEV_SECRET_KEY)
DEBUG = env_bool("DJANGO_DEBUG", True)
if not DEBUG and SECRET_KEY == DEV_SECRET_KEY:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is disabled.")
CORS_ALLOW_ALL_ORIGINS = False
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", ["localhost", "127.0.0.1", "0.0.0.0"])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "django_filters",
    "channels",
    "common",
    "users",
    "catalog",
    "tables_qr",
    "orders",
    "payments",
    "kitchen",
    "delivery",
    "operations",
    "notifications",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "common.middleware.RequestIdMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASE_URL = os.getenv("DATABASE_URL", "")
if DATABASE_URL and urlparse(DATABASE_URL).scheme not in {"postgres", "postgresql"}:
    raise ImproperlyConfigured("DATABASE_URL must be a PostgreSQL URL.")
if DATABASE_URL:
    parsed = urlparse(DATABASE_URL)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed.path.lstrip("/")),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "localhost",
            "PORT": str(parsed.port or 5432),
            "OPTIONS": {"sslmode": os.getenv("DJANGO_DB_SSLMODE", "prefer"), "connect_timeout": 8},
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": Path(os.getenv("DJANGO_SQLITE_PATH") or BASE_DIR / "db.sqlite3"),
        }
    }

AUTH_USER_MODEL = "users.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Yangon"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = Path(os.getenv("PRIVATE_MEDIA_ROOT") or BASE_DIR / "private_media")
FILE_UPLOAD_PERMISSIONS = 0o600
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o700
PAYMENT_PROOF_RETENTION_DAYS = int(os.getenv("PAYMENT_PROOF_RETENTION_DAYS") or 0)
PAYMENT_PROOF_SCANNER = os.getenv("PAYMENT_PROOF_SCANNER", "").strip()
if PAYMENT_PROOF_SCANNER and not Path(PAYMENT_PROOF_SCANNER).is_absolute():
    raise ImproperlyConfigured("The upload scanner must be an absolute executable path.")
ADMIN_TOTP_SECRETS = json.loads(os.getenv("ADMIN_TOTP_SECRETS") or "{}")
if not isinstance(ADMIN_TOTP_SECRETS, dict):
    raise ImproperlyConfigured("ADMIN_TOTP_SECRETS must map admin emails to authenticator secrets.")
for email, seed in ADMIN_TOTP_SECRETS.items():
    try:
        if not isinstance(seed, str) or email != email.lower() or len(base64.b32decode(seed)) < 20:
            raise ValueError
    except (ValueError, binascii.Error):
        raise ImproperlyConfigured("Use lowercase admin emails and individual Base32 secrets of at least 160 bits.") from None
if len(set(ADMIN_TOTP_SECRETS.values())) != len(ADMIN_TOTP_SECRETS):
    raise ImproperlyConfigured("Each administrator needs a different authenticator secret.")
ADMIN_MFA_REQUIRED = not DEBUG or bool(ADMIN_TOTP_SECRETS)
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "common.authentication.AccountAuthentication",
        "common.authentication.GuestAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_FILTER_BACKENDS": ("django_filters.rest_framework.DjangoFilterBackend",),
    "DEFAULT_RENDERER_CLASSES": ("rest_framework.renderers.JSONRenderer",),
    "EXCEPTION_HANDLER": "common.exceptions.api_exception_handler",
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.AnonRateThrottle",
        "common.throttling.PrincipalRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {"anon": "120/minute", "user": "240/minute", "login": "20/minute", "recovery": "6/minute", "register": "10/minute"},
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=60 if DEBUG else 15),
    "CHECK_REVOKE_TOKEN": True,
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

CORS_ALLOWED_ORIGINS = env_list(
    "CORS_ALLOWED_ORIGINS", ["http://localhost:8081", "http://127.0.0.1:8081", "http://localhost:19006", "http://localhost:3000"] if DEBUG else []
)
CORS_ALLOW_HEADERS = (
    "accept",
    "authorization",
    "content-type",
    "idempotency-key",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-guest-token",
    "x-requested-with",
)
CORS_ALLOW_CREDENTIALS = False
CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS

CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

EMAIL_BACKEND = os.getenv("DJANGO_EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_TIMEOUT = 10
EMAIL_HOST = os.getenv("DJANGO_EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("DJANGO_EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("DJANGO_EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("DJANGO_EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("DJANGO_EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "no-reply@ayatesit.local")

GUEST_SESSION_DAYS = 30
FRONTEND_BASE_URL = os.getenv("FRONTEND_BASE_URL", "http://localhost:8081").rstrip("/")
# Optional same-host Expo single-page export. Only index.html is served by Django.
FRONTEND_DIST_ROOT = os.getenv("FRONTEND_DIST_ROOT", "")
if FRONTEND_DIST_ROOT and (not Path(FRONTEND_DIST_ROOT).is_absolute()
                           or not (Path(FRONTEND_DIST_ROOT) / "index.html").is_file()):
    raise ImproperlyConfigured("FRONTEND_DIST_ROOT must point at the built web client.")
TABLE_QR_HOURS = 24
IDEMPOTENCY_HOURS = 24
MAX_PAYMENT_PROOF_MB = 5
EXPO_PUSH_URL = os.getenv("EXPO_PUSH_URL", "https://exp.host/--/api/v2/push/send")
EXPO_ACCESS_TOKEN = os.getenv("EXPO_ACCESS_TOKEN", "")

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True

if not DEBUG:
    if len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or SECRET_KEY.startswith("django-insecure-"):
        raise ImproperlyConfigured("Set an independent high-entropy DJANGO_SECRET_KEY of at least 50 characters.")
    if not os.getenv("DJANGO_ALLOWED_HOSTS") or not ALLOWED_HOSTS or any(
        "*" in host or host.startswith(".") or "/" in host or ":" in host for host in ALLOWED_HOSTS
    ):
        raise ImproperlyConfigured("Set explicit production host names.")
    if FRONTEND_BASE_URL not in CORS_ALLOWED_ORIGINS:
        raise ImproperlyConfigured("Include FRONTEND_BASE_URL in CORS_ALLOWED_ORIGINS.")
    for origin in CORS_ALLOWED_ORIGINS:
        parsed = urlparse(origin)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or "*" in origin or origin != f"https://{parsed.netloc}"):
            raise ImproperlyConfigured("Use exact HTTPS frontend origins without paths.")
    if not DATABASE_URL or not DATABASES["default"]["NAME"] or not urlparse(DATABASE_URL).hostname:
        raise ImproperlyConfigured("Production requires explicit PostgreSQL for transactional row locking.")
    if not CLIENT_DEMO and (not os.getenv("PRIVATE_MEDIA_ROOT") or not MEDIA_ROOT.is_absolute() or MEDIA_ROOT.resolve().is_relative_to(STATIC_ROOT.resolve())):
        raise ImproperlyConfigured("Set an absolute PRIVATE_MEDIA_ROOT outside public static files.")
    if FRONTEND_DIST_ROOT and MEDIA_ROOT.resolve().is_relative_to(Path(FRONTEND_DIST_ROOT).resolve()):
        raise ImproperlyConfigured("Keep uploads outside the web export.")
    if not CLIENT_DEMO and (
        EMAIL_BACKEND != "django.core.mail.backends.smtp.EmailBackend" or not EMAIL_USE_TLS
        or EMAIL_HOST == "localhost" or DEFAULT_FROM_EMAIL.endswith(".local")
    ):
        raise ImproperlyConfigured("Configure production SMTP with TLS and a sender address.")
    if not ADMIN_TOTP_SECRETS:
        raise ImproperlyConfigured("Enroll at least one administrator before enabling production.")
    SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_HSTS_SECONDS", "3600"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_HSTS_INCLUDE_SUBDOMAINS")
    SECURE_HSTS_PRELOAD = env_bool("DJANGO_HSTS_PRELOAD")
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
