import csv
from urllib.parse import urlparse

from decouple import config

from .base import *

DEBUG = config("DEBUG", default=False, cast=bool)
if DEBUG:
    raise RuntimeError("DEBUG must be False when using production settings.")

if (
    len(SECRET_KEY) < 50
    or len(set(SECRET_KEY)) < 5
    or SECRET_KEY.startswith("django-insecure-")
):
    raise RuntimeError(
        "SECRET_KEY must be a unique, randomly generated value of at least 50 characters."
    )

REQUIRE_REDIS_CACHE = config("REQUIRE_REDIS_CACHE", default=True, cast=bool)
if API_DASHBOARD_CACHE_ENABLED and not REQUIRE_REDIS_CACHE:
    raise RuntimeError(
        "Disable API_DASHBOARD_CACHE_ENABLED instead of allowing production "
        "response caching without required Redis."
    )
if not REDIS_URL:
    raise RuntimeError(
        "REDIS_URL is required in production for OTP challenge storage."
    )
production_redis_url = urlparse(REDIS_URL)
if (
    production_redis_url.scheme != "rediss"
    or not production_redis_url.hostname
):
    raise RuntimeError(
        "Production Valkey connections must use a valid TLS rediss:// URL."
    )
try:
    production_redis_url.port
except ValueError as error:
    raise RuntimeError("REDIS_URL must contain a valid port.") from error

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
if not EMAIL_HOST_USER or not EMAIL_HOST_PASSWORD:
    raise RuntimeError("EMAIL_HOST_USER and EMAIL_HOST_PASSWORD must be configured for production email delivery.")
if not (EMAIL_USE_TLS or EMAIL_USE_SSL):
    raise RuntimeError("Production email delivery must use TLS or SSL.")

cashfree_credentials = (
    CASHFREE_CLIENT_ID,
    CASHFREE_CLIENT_SECRET,
    CASHFREE_WEBHOOK_SECRET,
)
if any(cashfree_credentials) and not all(cashfree_credentials):
    raise RuntimeError(
        "Configure CASHFREE_CLIENT_ID, CASHFREE_CLIENT_SECRET, and "
        "CASHFREE_WEBHOOK_SECRET together, or leave all three empty."
    )
if all(cashfree_credentials):
    cashfree_api_url = urlparse(CASHFREE_API_BASE_URL)
    if (
        cashfree_api_url.scheme != "https"
        or cashfree_api_url.hostname != "api.cashfree.com"
        or cashfree_api_url.path.rstrip("/") != "/pg"
    ):
        raise RuntimeError(
            "Production Cashfree credentials require the live https://api.cashfree.com/pg endpoint."
        )

JWT_REFRESH_COOKIE_SECURE = True

CORS_ALLOW_ALL_ORIGINS = False

SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

if SECURE_HSTS_SECONDS < 0:
    raise RuntimeError("SECURE_HSTS_SECONDS cannot be negative.")
if SECURE_HSTS_PRELOAD and (
    not SECURE_HSTS_INCLUDE_SUBDOMAINS or SECURE_HSTS_SECONDS < 31536000
):
    raise RuntimeError(
        "HSTS preload requires includeSubDomains and a max-age of at least one year."
    )

ALLOWED_HOSTS = config(
    "ALLOWED_HOSTS",
    cast=lambda v: [host.strip() for host in v.split(",") if host.strip()],
)
if not ALLOWED_HOSTS or any(
    "*" in host or host.startswith(".") for host in ALLOWED_HOSTS
):
    raise RuntimeError(
        "ALLOWED_HOSTS must contain the exact production hostnames; wildcards are not allowed."
    )

CORS_ALLOW_CREDENTIALS = True
CORS_URLS_REGEX = r"^/api(?:/.*)?$"
REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    "DEFAULT_RENDERER_CLASSES": (
        "rest_framework.renderers.JSONRenderer",
    ),
}


def is_https_origin(origin):
    parsed_origin = urlparse(origin)
    try:
        parsed_origin.port
    except ValueError:
        return False
    return (
        parsed_origin.scheme == "https"
        and bool(parsed_origin.netloc)
        and bool(parsed_origin.hostname)
        and "*" not in parsed_origin.netloc
        and not parsed_origin.username
        and not parsed_origin.password
        and not parsed_origin.path
        and not parsed_origin.params
        and not parsed_origin.query
        and not parsed_origin.fragment
    )


def configured_https_origin(setting_name, value):
    origin = value.strip().rstrip("/")
    if not is_https_origin(origin):
        raise RuntimeError(
            f"{setting_name} must be an explicit HTTPS origin without a path."
        )
    return origin


def configured_https_origins(setting_name, default):
    origins = config(
        setting_name,
        default=default,
        cast=lambda value: [origin.strip() for origin in value.split(",") if origin.strip()],
    )
    if not origins or any(not is_https_origin(origin) for origin in origins):
        raise RuntimeError(
            f"{setting_name} must contain explicit HTTPS origins without trailing slashes."
        )
    return origins


FRONTEND_URL = configured_https_origin("FRONTEND_URL", FRONTEND_URL)
BACKEND_URL = configured_https_origin("BACKEND_URL", BACKEND_URL)
if urlparse(BACKEND_URL).hostname not in ALLOWED_HOSTS:
    raise RuntimeError("BACKEND_URL hostname must be included in ALLOWED_HOSTS.")

CORS_ALLOWED_ORIGINS = configured_https_origins(
    "CORS_ALLOWED_ORIGINS",
    FRONTEND_URL,
)
CSRF_TRUSTED_ORIGINS = configured_https_origins(
    "CSRF_TRUSTED_ORIGINS",
    FRONTEND_URL,
)
if FRONTEND_URL not in CORS_ALLOWED_ORIGINS:
    raise RuntimeError("FRONTEND_URL must be included in CORS_ALLOWED_ORIGINS.")
if FRONTEND_URL not in CSRF_TRUSTED_ORIGINS:
    raise RuntimeError("FRONTEND_URL must be included in CSRF_TRUSTED_ORIGINS.")

if not USE_R2:
    raise RuntimeError("Cloudflare R2 must be enabled when using production settings.")

required_r2_settings = {
    "CLOUDFLARE_R2_ROOM_ENDPOINT": CLOUDFLARE_R2_ROOM_ENDPOINT,
    "CLOUDFLARE_R2_ROOM_ACCESS_KEY": CLOUDFLARE_R2_ROOM_ACCESS_KEY,
    "CLOUDFLARE_R2_ROOM_SECRET_KEY": CLOUDFLARE_R2_ROOM_SECRET_KEY,
    "CLOUDFLARE_R2_ROOM_BUCKET_NAME": CLOUDFLARE_R2_ROOM_BUCKET_NAME,
    "CLOUDFLARE_R2_ROOM_PUBLIC_URL": CLOUDFLARE_R2_ROOM_PUBLIC_URL,
    "CLOUDFLARE_R2_KYC_ENDPOINT": CLOUDFLARE_R2_KYC_ENDPOINT,
    "CLOUDFLARE_R2_KYC_ACCESS_KEY": CLOUDFLARE_R2_KYC_ACCESS_KEY,
    "CLOUDFLARE_R2_KYC_SECRET_KEY": CLOUDFLARE_R2_KYC_SECRET_KEY,
    "CLOUDFLARE_R2_KYC_BUCKET_NAME": CLOUDFLARE_R2_KYC_BUCKET_NAME,
}
missing_r2_settings = [
    name for name, value in required_r2_settings.items() if not value
]
if missing_r2_settings:
    raise RuntimeError(
        "Missing production R2 settings: " + ", ".join(missing_r2_settings)
    )
invalid_r2_urls = [
    name
    for name in (
        "CLOUDFLARE_R2_ROOM_ENDPOINT",
        "CLOUDFLARE_R2_ROOM_PUBLIC_URL",
        "CLOUDFLARE_R2_KYC_ENDPOINT",
    )
    if not required_r2_settings[name].startswith("https://")
    or "<" in required_r2_settings[name]
    or ">" in required_r2_settings[name]
]
if invalid_r2_urls:
    raise RuntimeError(
        "Production R2 URLs must be real HTTPS URLs: " + ", ".join(invalid_r2_urls)
    )
if (
    CLOUDFLARE_R2_ROOM_ACCESS_KEY == CLOUDFLARE_R2_KYC_ACCESS_KEY
    or CLOUDFLARE_R2_ROOM_SECRET_KEY == CLOUDFLARE_R2_KYC_SECRET_KEY
    or CLOUDFLARE_R2_ROOM_BUCKET_NAME == CLOUDFLARE_R2_KYC_BUCKET_NAME
):
    raise RuntimeError(
        "Production room media and KYC storage must use separate credentials and buckets."
    )

MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
STORAGES = {
    **STORAGES,
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
