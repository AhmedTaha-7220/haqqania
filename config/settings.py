"""All configuration comes from environment variables. See README.md."""

import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote, urlparse

from celery.schedules import crontab
from corsheaders.defaults import default_headers

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=""):
    return os.environ.get(name) or default


def env_bool(name, default=False):
    return env(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


# --- Core -----------------------------------------------------------------
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = env_bool("DJANGO_DEBUG")
FRONTEND_URL = env("FRONTEND_URL", "http://localhost:3000").rstrip("/")
# Public address of this API, e.g. https://api.example.com. An https address
# also switches on every HTTPS-only protection below.
PUBLIC_API_URL = env("PUBLIC_API_URL").rstrip("/")
HTTPS = PUBLIC_API_URL.startswith("https://")

_hosts = env_list("DJANGO_ALLOWED_HOSTS")
if not _hosts:
    # "api" and "localhost" are used by the container health check.
    _hosts = [urlparse(PUBLIC_API_URL).hostname, "localhost", "api"] if PUBLIC_API_URL else ["*"]
ALLOWED_HOSTS = _hosts

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "drf_spectacular",
    "common",
    "accounts",
    "subjects",
    "enrollments",
    "files",
    "messaging",
    "audit",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "common.middleware.ClientIPMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

# --- Database, cache, background jobs --------------------------------------
_db = urlparse(env("DATABASE_URL", "postgres://courses:courses@localhost:5432/courses"))
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _db.path.lstrip("/"),
        "USER": unquote(_db.username or ""),
        "PASSWORD": unquote(_db.password or ""),
        "HOST": _db.hostname,
        "PORT": _db.port or 5432,
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REDIS_URL = env("REDIS_URL", "redis://localhost:6379/0")
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}

CELERY_BROKER_URL = REDIS_URL
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TIMEZONE = "UTC"
CELERY_BEAT_SCHEDULE = {
    "daily-cleanup": {"task": "common.tasks.daily_cleanup", "schedule": crontab(hour=2, minute=30)},
}

# --- Accounts ---------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{name}"}
    for name in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
}
REFRESH_COOKIE_NAME = "refresh_token"
REFRESH_COOKIE_PATH = "/api/v1/auth/"
REFRESH_COOKIE_SECURE = env_bool("REFRESH_COOKIE_SECURE", HTTPS)
REFRESH_COOKIE_SAMESITE = env("REFRESH_COOKIE_SAMESITE", "Lax")

OTP_LIFETIME = timedelta(minutes=10)
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_SECONDS = int(env("OTP_RESEND_SECONDS", "60"))
OTP_MAX_PER_HOUR = int(env("OTP_MAX_PER_HOUR", "5"))
RESET_TOKEN_LIFETIME = timedelta(minutes=10)
INVITATION_LIFETIME = timedelta(days=3)
UNVERIFIED_ACCOUNT_LIFETIME = timedelta(days=7)

# --- API --------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["common.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("THROTTLE_ANON", "200/hour"),
        "user": env("THROTTLE_USER", "1000/hour"),
        "register": env("THROTTLE_REGISTER", "10/hour"),
        "otp_request": env("THROTTLE_OTP_REQUEST", "20/hour"),
        "otp_check": env("THROTTLE_OTP_CHECK", "20/hour"),
        "upload": env("THROTTLE_UPLOAD", "60/hour"),
    },
    "NUM_PROXIES": int(env("TRUSTED_PROXY_COUNT", "0")),
    "EXCEPTION_HANDLER": "common.exceptions.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}
LOGIN_FAILURES_PER_EMAIL_IP = (5, 15 * 60)
LOGIN_FAILURES_PER_IP = (int(env("LOGIN_FAILURES_PER_IP", "50")), 60 * 60)

SPECTACULAR_SETTINGS = {
    "TITLE": "Courses Platform API",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": "/api/v1",
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "RoleEnum": "accounts.models.Role",
        "UserStatusEnum": "accounts.models.UserStatus",
        "SubjectStatusEnum": "subjects.models.SubjectStatus",
        "LectureStatusEnum": "subjects.models.LectureStatus",
        "EnrollmentStatusEnum": "enrollments.models.EnrollmentStatus",
        "RecipientStatusEnum": "messaging.models.RecipientStatus",
        "ProfileFileKindEnum": "accounts.models.ProfileFileKind",
        "SubjectFileKindEnum": "files.models.FileKind",
    },
}

CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", FRONTEND_URL)
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = (*default_headers, "idempotency-key")
CORS_EXPOSE_HEADERS = ["Retry-After"]
CSRF_TRUSTED_ORIGINS = [PUBLIC_API_URL] if PUBLIC_API_URL else []

# --- Files ------------------------------------------------------------------
MB = 1024 * 1024
MAX_SUBJECT_FILE_SIZE = 50 * MB
MAX_PROFILE_FILE_SIZE = 10 * MB
MAX_IMAGE_SIZE = 5 * MB
MAX_PROFILE_FILES = 20
DOWNLOAD_LINK_SECONDS = 300

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_ROOT = Path(env("MEDIA_ROOT", str(BASE_DIR / "media")))
USE_S3 = bool(env("AWS_STORAGE_BUCKET_NAME"))

if USE_S3:
    _s3 = {
        "bucket_name": env("AWS_STORAGE_BUCKET_NAME"),
        "endpoint_url": env("AWS_S3_ENDPOINT_URL") or None,
        "region_name": env("AWS_S3_REGION_NAME") or None,
        "access_key": env("AWS_ACCESS_KEY_ID") or None,
        "secret_key": env("AWS_SECRET_ACCESS_KEY") or None,
        "signature_version": "s3v4",
        "default_acl": None,
        "file_overwrite": False,
    }
    _private = {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": {**_s3, "location": "private"}}
    # The bucket stays private; avatars and covers get day-long signed links.
    _public = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {**_s3, "location": "public", "querystring_expire": 24 * 3600},
    }
else:
    _local = "django.core.files.storage.FileSystemStorage"
    _private = {"BACKEND": _local, "OPTIONS": {"location": MEDIA_ROOT / "private", "base_url": None}}
    _public = {"BACKEND": _local, "OPTIONS": {"location": MEDIA_ROOT / "public", "base_url": "/media/"}}

STORAGES = {
    "default": _private,
    "public": _public,
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# --- Email --------------------------------------------------------------------
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = env("EMAIL_HOST")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD")
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True) and not EMAIL_USE_SSL
EMAIL_TIMEOUT = 20
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Courses Platform <no-reply@example.com>")
PLATFORM_NAME = env("PLATFORM_NAME", "منصة الدراسات القانونية والاقتصادية")
MESSAGES_PER_DAY = 20

# --- Language and time ----------------------------------------------------------
# English by default; Django's own validation messages follow Accept-Language.
LANGUAGE_CODE = "en"
LANGUAGES = [("en", "English"), ("ar", "Arabic")]
USE_I18N = True
USE_TZ = True
TIME_ZONE = "UTC"

# --- Security ---------------------------------------------------------------------
ADMIN_URL = env("DJANGO_ADMIN_URL", "platform-console").strip("/") + "/"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if HTTPS else None
SECURE_SSL_REDIRECT = HTTPS
SECURE_REDIRECT_EXEMPT = [r"^api/v1/health/$"]
SECURE_HSTS_SECONDS = 31536000 if HTTPS else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = HTTPS
SECURE_HSTS_PRELOAD = HTTPS
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_SECURE = HTTPS
X_FRAME_OPTIONS = "DENY"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "common.logging.JsonFormatter"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
}

if env("SENTRY_DSN"):
    import sentry_sdk

    sentry_sdk.init(
        dsn=env("SENTRY_DSN"),
        send_default_pii=False,
        max_request_body_size="never",
        include_local_variables=False,
    )
