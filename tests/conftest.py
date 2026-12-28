import re
import threading

import pytest
from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.db import connection
from rest_framework.test import APIClient

from rest_framework_simplejwt.tokens import AccessToken

API = "/api/v1"
ORIGIN = settings.FRONTEND_URL


class ApiClient(APIClient):
    """Short paths, and callbacks run as they would after a real commit."""

    def generic(self, method, path, *args, **kwargs):
        if not path.startswith(("/", "http")):
            path = f"{API}/{path}"
        kwargs.setdefault("HTTP_ORIGIN", ORIGIN)
        return super().generic(method, path, *args, **kwargs)


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def db_commit(db, django_capture_on_commit_callbacks):
    """Run on_commit callbacks inside the wrapped block."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def client_for(db):
    def make(user=None):
        client = ApiClient()
        if user:
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")
        return client

    return make


@pytest.fixture
def anon(client_for):
    return client_for()


def last_code():
    return re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)


def error_code(response):
    return response.json()["error"]["code"]


def run_together(*functions):
    """Run functions at the same moment in separate database connections."""
    barrier = threading.Barrier(len(functions))
    results = [None] * len(functions)

    def work(index, function):
        try:
            barrier.wait(timeout=10)
            results[index] = function()
        except Exception as exc:
            results[index] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=work, args=item) for item in enumerate(functions)]
    [t.start() for t in threads]
    [t.join(timeout=30) for t in threads]
    return results


