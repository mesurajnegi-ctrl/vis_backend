import os
import socket
from email.utils import formataddr
from pathlib import Path
from datetime import timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlparse
from decouple import config
import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# =========================================================
# CORE
# =========================================================

TIME_ZONE = config("TIME_ZONE", default="Asia/Kolkata")
USE_TZ = True

AWS_S3_CUSTOM_DOMAIN = config(
    "CLOUDFLARE_R2_CUSTOM_DOMAIN",
    default=None
)
if AWS_S3_CUSTOM_DOMAIN:
    AWS_S3_CUSTOM_DOMAIN = AWS_S3_CUSTOM_DOMAIN.replace("https://", "")

SECRET_KEY = config("SECRET_KEY", default="unsafe-secret-key")

DEBUG = config("DEBUG", default=True, cast=bool)

ALLOWED_HOSTS = config(
    "ALLOWED_HOSTS",
    default="127.0.0.1,localhost"
).split(",")


ROOT_URLCONF = "backend.urls"
AUTH_USER_MODEL = "users.User"

CORS_ALLOWED_ORIGINS = config(
    "CORS_ALLOWED_ORIGINS",
    default="http://localhost:5173"
).split(",")

FRONTEND_URL = config("FRONTEND_URL", default="http://localhost:5173")
BACKEND_URL = config("BACKEND_URL", default="").rstrip("/")

# =========================================================
# EMAIL
# =========================================================
EMAIL_HOST = config("EMAIL_HOST", default="smtp.hostinger.com")
EMAIL_PORT = config("EMAIL_PORT", cast=int, default=465)
EMAIL_USE_TLS = config("EMAIL_USE_TLS", cast=bool, default=False)
EMAIL_USE_SSL = config("EMAIL_USE_SSL", cast=bool, default=True)
EMAIL_TIMEOUT = config("EMAIL_TIMEOUT", cast=int, default=20)
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise RuntimeError("EMAIL_USE_TLS and EMAIL_USE_SSL cannot both be enabled.")
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
if EMAIL_HOST.lower() == "smtp.gmail.com":
    EMAIL_HOST_PASSWORD = "".join(EMAIL_HOST_PASSWORD.split())
configured_default_from_email = config(
    "DEFAULT_FROM_EMAIL",
    default=EMAIL_HOST_USER,
).strip()
if EMAIL_HOST.lower() == "smtp.gmail.com" and EMAIL_HOST_USER:
    # Gmail SMTP must send as its authenticated account unless a verified alias
    # is explicitly configured in Gmail; prefer the account to avoid rejection.
    DEFAULT_FROM_EMAIL = formataddr(("Rooista", EMAIL_HOST_USER))
else:
    DEFAULT_FROM_EMAIL = (
        configured_default_from_email or EMAIL_HOST_USER or "rooistateam@gmail.com"
    )

EMAIL_BACKEND = config(
    "EMAIL_BACKEND",
    default="django.core.mail.backends.smtp.EmailBackend",
)
if EMAIL_BACKEND.endswith(".console.EmailBackend"):
    raise RuntimeError(
        "The console email backend is disabled because it prints full email contents."
    )

# Google Maps browser keys are public identifiers and must be restricted by
# allowed HTTP referrers and enabled APIs in Google Cloud.
GOOGLE_MAPS_API_KEY = config(
    "google_map_api_key",
    default=config("GOOGLE_MAPS_API_KEY", default=""),
).strip()


# =========================================================
# APPS
# =========================================================

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",

    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "storages",

    "apps.users",
    "apps.rooms",
    "apps.bookings",
    "apps.availability",
    "apps.properties",
    "apps.house_renderer",
    "apps.payments",
    "apps.achievements",
]

POLICE_VERIFICATION_BOOKED_FEE = Decimal(
    config("POLICE_VERIFICATION_BOOKED_FEE", default="89.00")
)
POLICE_VERIFICATION_STANDALONE_FEE = Decimal(
    config("POLICE_VERIFICATION_STANDALONE_FEE", default="109.00")
)

# =========================================================
# MIDDLEWARE
# =========================================================

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
CORS_EXPOSE_HEADERS = [
    "content-length",
    "content-disposition",
    "X-Dashboard-Cache-Revision",
]

# =========================================================
# DATABASE
# =========================================================

# Always use the Neon/Postgres database. Local SQLite files are intentionally disabled.
USE_LOCAL_DATABASE = False
DATABASE_URL = config("DATABASE_URL", default="")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is required and local SQLite fallback is disabled. Configure your Neon/Postgres connection string.")

parsed_database_url = urlparse(DATABASE_URL)
if parsed_database_url.scheme.lower() not in {"postgres", "postgresql"}:
    raise RuntimeError("DATABASE_URL must point to a Neon PostgreSQL database. Local SQLite databases are not supported.")
if not parsed_database_url.hostname or not parsed_database_url.hostname.lower().endswith(".neon.tech"):
    raise RuntimeError("DATABASE_URL must use a Neon PostgreSQL hostname ending in .neon.tech.")

DATABASES = {
    "default": dj_database_url.parse(
        DATABASE_URL,
        conn_max_age=600,
        ssl_require=True,
    )
}


# =========================================================
# Cache
# =========================================================

API_DASHBOARD_CACHE_ENABLED = config(
    "API_DASHBOARD_CACHE_ENABLED",
    default=config("API_RESPONSE_CACHE_ENABLED", default=True, cast=bool),
    cast=bool,
)
# Keep the former setting name available for callers during deployment migration.
API_RESPONSE_CACHE_ENABLED = API_DASHBOARD_CACHE_ENABLED
REDIS_URL = config("REDIS_URL", default="").strip()
REDIS_KEY_PREFIX = config("REDIS_KEY_PREFIX", default="rooista").strip()
if not REDIS_KEY_PREFIX or len(REDIS_KEY_PREFIX) > 64:
    raise RuntimeError("REDIS_KEY_PREFIX must contain 1 to 64 characters.")

REDIS_SOCKET_CONNECT_TIMEOUT = 2
REDIS_SOCKET_TIMEOUT = 2
REDIS_HEALTH_CHECK_INTERVAL = 30
REDIS_MAX_CONNECTIONS = 50

API_DASHBOARD_CACHE_TTL_SECONDS = config(
    "API_DASHBOARD_CACHE_TTL_SECONDS",
    default=10,
    cast=int,
)
if not 1 <= API_DASHBOARD_CACHE_TTL_SECONDS <= 60:
    raise RuntimeError("API_DASHBOARD_CACHE_TTL_SECONDS must be between 1 and 60.")

parsed_redis_url = None
if REDIS_URL and API_DASHBOARD_CACHE_ENABLED:
    parsed_redis_url = urlparse(REDIS_URL)
    if parsed_redis_url.scheme not in {"redis", "rediss"} or not parsed_redis_url.hostname:
        raise RuntimeError("REDIS_URL must be a valid redis:// or rediss:// URL.")
    try:
        parsed_redis_url.port
    except ValueError as error:
        raise RuntimeError("REDIS_URL must contain a valid port.") from error
    redis_query = parse_qs(parsed_redis_url.query)
    if (
        parsed_redis_url.scheme == "rediss"
        and (
            redis_query.get("ssl_cert_reqs", ["required"])[-1].lower()
            != "required"
            or redis_query.get("ssl_check_hostname", ["true"])[-1].lower()
            != "true"
        )
    ):
        raise RuntimeError(
            "REDIS_URL must require TLS certificate and hostname verification."
        )


# =========================================================
# REST FRAMEWORK
# =========================================================

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
}


# =========================================================
# JWT
# =========================================================

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=5),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
    "AUTH_HEADER_TYPES": ("Bearer",),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}

JWT_REFRESH_COOKIE_NAME = "refresh_token"
JWT_REFRESH_COOKIE_PATH = "/api/token/"
JWT_REFRESH_COOKIE_SECURE = config("JWT_REFRESH_COOKIE_SECURE", default=not DEBUG, cast=bool)
JWT_REFRESH_COOKIE_SAMESITE = config("JWT_REFRESH_COOKIE_SAMESITE", default="Lax")
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_PATH = "/"
CSRF_COOKIE_SAMESITE = config("CSRF_COOKIE_SAMESITE", default="Lax")
CSRF_COOKIE_SECURE = config("CSRF_COOKIE_SECURE", default=not DEBUG, cast=bool)
CSRF_TRUSTED_ORIGINS = config(
    "CSRF_TRUSTED_ORIGINS",
    default="http://localhost:51,http://127.0.0.1:51,http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174",
    cast=lambda value: [origin.strip() for origin in value.split(",") if origin.strip()],
)

# =========================================================
# CORS
# =========================================================

CORS_ALLOWED_ORIGINS = config("CORS_ALLOWED_ORIGINS").split(",")
CORS_ALLOW_CREDENTIALS = True

# =========================================================
# STATIC
# =========================================================

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# =========================================================
# CLOUDFLARE R2 STORAGE
# =========================================================

# Cloudflare account API settings are used only by the optional bucket setup
# command. Runtime uploads use the separate R2 S3 credentials below.
CLOUDFLARE_API_TOKEN = config("CLOUDFLARE_API_TOKEN", default="")
CLOUDFLARE_ACCOUNT_ID = config(
    "CLOUDFLARE_ACCOUNT_ID",
    default="",
)

# Cloudflare R2 Configuration
# Room media and KYC documents deliberately have separate credential slots.
# KYC falls back to the room credentials during development until dedicated
# least-privilege credentials are supplied in .env.
_legacy_r2_endpoint = config("CLOUDFLARE_R2_ENDPOINT", default="")
_legacy_r2_access_key = config("CLOUDFLARE_R2_ACCESS_KEY", default="")
_legacy_r2_secret_key = config("CLOUDFLARE_R2_SECRET_KEY", default="")
_legacy_r2_bucket = config("CLOUDFLARE_R2_BUCKET_NAME", default="")
_legacy_r2_public_url = config("CLOUDFLARE_R2_PUBLIC_URL", default="")

CLOUDFLARE_R2_ROOM_ENDPOINT = config(
    "CLOUDFLARE_R2_ROOM_ENDPOINT", default=_legacy_r2_endpoint
)
CLOUDFLARE_R2_ROOM_ACCESS_KEY = config(
    "CLOUDFLARE_R2_ROOM_ACCESS_KEY", default=_legacy_r2_access_key
)
CLOUDFLARE_R2_ROOM_SECRET_KEY = config(
    "CLOUDFLARE_R2_ROOM_SECRET_KEY", default=_legacy_r2_secret_key
)
CLOUDFLARE_R2_ROOM_BUCKET_NAME = config(
    "CLOUDFLARE_R2_ROOM_BUCKET_NAME", default=_legacy_r2_bucket
)
CLOUDFLARE_R2_ROOM_PUBLIC_URL = config(
    "CLOUDFLARE_R2_ROOM_PUBLIC_URL", default=_legacy_r2_public_url
)

CLOUDFLARE_R2_KYC_ENDPOINT = config(
    "CLOUDFLARE_R2_KYC_ENDPOINT", default=CLOUDFLARE_R2_ROOM_ENDPOINT
)
CLOUDFLARE_R2_KYC_ACCESS_KEY = config(
    "CLOUDFLARE_R2_KYC_ACCESS_KEY", default=CLOUDFLARE_R2_ROOM_ACCESS_KEY
)
CLOUDFLARE_R2_KYC_SECRET_KEY = config(
    "CLOUDFLARE_R2_KYC_SECRET_KEY", default=CLOUDFLARE_R2_ROOM_SECRET_KEY
)
CLOUDFLARE_R2_KYC_BUCKET_NAME = config(
    "CLOUDFLARE_R2_KYC_BUCKET_NAME",
    default=config("CLOUDFLARE_R2_PRIVATE_BUCKET_NAME", default=""),
)

# Backward-compatible aliases used by django-storages and existing code.
CLOUDFLARE_R2_ENDPOINT = CLOUDFLARE_R2_ROOM_ENDPOINT
CLOUDFLARE_R2_ACCESS_KEY = CLOUDFLARE_R2_ROOM_ACCESS_KEY
CLOUDFLARE_R2_SECRET_KEY = CLOUDFLARE_R2_ROOM_SECRET_KEY
CLOUDFLARE_R2_BUCKET_NAME = CLOUDFLARE_R2_ROOM_BUCKET_NAME
CLOUDFLARE_R2_PUBLIC_URL = CLOUDFLARE_R2_ROOM_PUBLIC_URL
CLOUDFLARE_R2_PRIVATE_BUCKET_NAME = CLOUDFLARE_R2_KYC_BUCKET_NAME

# Cashfree is intentionally disabled until all production credentials exist.
CASHFREE_CLIENT_ID = config("CASHFREE_CLIENT_ID", default="")
CASHFREE_CLIENT_SECRET = config("CASHFREE_CLIENT_SECRET", default="")
CASHFREE_API_BASE_URL = config("CASHFREE_API_BASE_URL", default="https://sandbox.cashfree.com/pg")
CASHFREE_API_VERSION = config("CASHFREE_API_VERSION", default="2025-01-01")
CASHFREE_WEBHOOK_SECRET = config("CASHFREE_WEBHOOK_SECRET", default="")

# Use Cloudflare R2 as default storage
USE_R2 = config("USE_CLOUDFLARE_R2", default=True, cast=bool)

if USE_R2 and CLOUDFLARE_R2_ENDPOINT and CLOUDFLARE_R2_ACCESS_KEY:
    AWS_ACCESS_KEY_ID = CLOUDFLARE_R2_ACCESS_KEY
    AWS_SECRET_ACCESS_KEY = CLOUDFLARE_R2_SECRET_KEY
    AWS_STORAGE_BUCKET_NAME = CLOUDFLARE_R2_BUCKET_NAME
    AWS_S3_ENDPOINT_URL = CLOUDFLARE_R2_ENDPOINT

    AWS_S3_CUSTOM_DOMAIN = config(
        "CLOUDFLARE_R2_CUSTOM_DOMAIN",
        default=CLOUDFLARE_R2_PUBLIC_URL.replace("https://", "") if CLOUDFLARE_R2_PUBLIC_URL else None
    )

    AWS_DEFAULT_ACL = "public-read"
    AWS_S3_FILE_OVERWRITE = False
    AWS_QUERYSTRING_AUTH = False

    DEFAULT_FILE_STORAGE = "backend.storage.R2Storage"
else:
    DEFAULT_FILE_STORAGE = "django.core.files.storage.FileSystemStorage"

STORAGES = {
    "default": {
        "BACKEND": (
            "backend.storage.R2Storage"
            if USE_R2 and CLOUDFLARE_R2_ENDPOINT and CLOUDFLARE_R2_ACCESS_KEY
            else "django.core.files.storage.FileSystemStorage"
        ),
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}
    
# =========================================================
# SECURITY
# =========================================================

SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True

SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = config("SECURE_HSTS_SECONDS", default=31536000, cast=int)
SECURE_HSTS_INCLUDE_SUBDOMAINS = config(
    "SECURE_HSTS_INCLUDE_SUBDOMAINS",
    default=False,
    cast=bool,
)
SECURE_HSTS_PRELOAD = config(
    "SECURE_HSTS_PRELOAD",
    default=False,
    cast=bool,
)

# =========================================================

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# template

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",

        "DIRS": [],  # you can add custom template dirs later

        "APP_DIRS": True,

        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]