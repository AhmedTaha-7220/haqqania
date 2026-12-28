import time

from django.conf import settings
from django.core.cache import cache
from rest_framework.exceptions import Throttled
from rest_framework.throttling import SimpleRateThrottle

from .middleware import client_ip


class Counter:
    """Fixed-window counter in the shared cache."""

    def __init__(self, name, ident, limit, window):
        self.key = f"limit:{name}:{ident}"
        self.limit, self.window = limit, window

    def check(self):
        value = cache.get(self.key)
        if value and value[0] >= self.limit:
            remaining = value[1] - time.time()
            if remaining > 0:
                raise Throttled(wait=remaining)

    def hit(self):
        now = time.time()
        count, expires = cache.get(self.key) or (0, now + self.window)
        if expires <= now:
            count, expires = 0, now + self.window
        cache.set(self.key, (count + 1, expires), max(1, int(expires - now) + 1))

    def reset(self):
        cache.delete(self.key)


class LoginGuard:
    """Counts failed sign ins per email and address, and per address."""

    def __init__(self, request, email):
        ip = client_ip(request)
        self.pair = Counter("login", f"{email}:{ip}", *settings.LOGIN_FAILURES_PER_EMAIL_IP)
        self.address = Counter("login-ip", ip, *settings.LOGIN_FAILURES_PER_IP)

    def check(self):
        self.pair.check()
        self.address.check()

    def failed(self):
        self.pair.hit()
        self.address.hit()

    def succeeded(self):
        self.pair.reset()


class _PerIP(SimpleRateThrottle):
    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class RegisterThrottle(_PerIP):
    scope = "register"


class OtpRequestThrottle(_PerIP):
    scope = "otp_request"


class OtpCheckThrottle(_PerIP):
    scope = "otp_check"


class UploadThrottle(SimpleRateThrottle):
    scope = "upload"

    def get_cache_key(self, request, view):
        if request.method not in ("POST", "PUT") or not request.user.is_authenticated:
            return None
        return self.cache_format % {"scope": self.scope, "ident": request.user.pk}
