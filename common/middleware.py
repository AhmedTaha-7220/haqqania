from contextvars import ContextVar

from rest_framework.throttling import BaseThrottle

_client_ip = ContextVar("client_ip", default=None)


def client_ip(request):
    """The caller's address, honouring TRUSTED_PROXY_COUNT."""
    return BaseThrottle().get_ident(request)


def current_ip():
    return _client_ip.get()


class ClientIPMiddleware:
    """Makes the client address available to the audit log."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _client_ip.set(client_ip(request))
        try:
            return self.get_response(request)
        finally:
            _client_ip.reset(token)
