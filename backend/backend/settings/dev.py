from .base import *

DEBUG = True

CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGINS = config(
    "DEV_CORS_ALLOWED_ORIGINS",
    default=(
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:5174,http://127.0.0.1:5174"
    ),
    cast=lambda value: [origin.strip() for origin in value.split(",") if origin.strip()],
)
JWT_REFRESH_COOKIE_SECURE = config("JWT_REFRESH_COOKIE_SECURE", default=False, cast=bool)
CSRF_COOKIE_SECURE = config("CSRF_COOKIE_SECURE", default=False, cast=bool)
SESSION_COOKIE_SECURE = False
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False

ALLOWED_HOSTS = ["*"]

CSRF_TRUSTED_ORIGINS = config(
    "DEV_CSRF_TRUSTED_ORIGINS",
    default=(
        "http://localhost:51,http://127.0.0.1:51,"
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:5174,http://127.0.0.1:5174"
    ),
    cast=lambda value: [origin.strip() for origin in value.split(",") if origin.strip()],
)


EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"


