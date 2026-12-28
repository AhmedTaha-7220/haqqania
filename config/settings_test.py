import os
import tempfile

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-secret-key-that-is-long-enough")

from .settings import *  # noqa: E402,F403

DEBUG = False
ALLOWED_HOSTS = ["*"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
EMAIL_HOST = "test"
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = False
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
OTP_RESEND_SECONDS = 60
OTP_MAX_PER_HOUR = 5

_media = tempfile.mkdtemp(prefix="courses-test-")
_fs = "django.core.files.storage.FileSystemStorage"
MEDIA_ROOT = Path(_media)  # noqa: F405
STORAGES = {
    "default": {"BACKEND": _fs, "OPTIONS": {"location": f"{_media}/private", "base_url": None}},
    "public": {"BACKEND": _fs, "OPTIONS": {"location": f"{_media}/public", "base_url": "/media/"}},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
LOGGING = {"version": 1, "disable_existing_loggers": True}
