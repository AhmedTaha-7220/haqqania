import pytest
from django.core.management import call_command

from .factories import PASSWORD, AdminFactory, UserFactory

pytestmark = pytest.mark.django_db


def test_health_and_unknown_paths(anon):
    assert anon.get("health/").json() == {"status": "ok"}
    response = anon.get("nothing/")
    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"


def test_docs_are_for_admins_in_production(anon, client_for):
    for path in ("schema/", "docs/"):
        assert anon.get(path).status_code in (401, 403)
        assert client_for(UserFactory()).get(path).status_code == 403
        assert client_for(AdminFactory()).get(path).status_code == 200


def test_schema_is_valid():
    call_command("spectacular", "--validate", "--fail-on-warn", "--file", "/tmp/schema.yml")


def test_no_missing_migrations():
    call_command("makemigrations", "--check", "--dry-run")


def test_cors(anon):
    response = anon.options(
        "auth/login/",
        HTTP_ORIGIN="http://localhost:3000",
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
        HTTP_ACCESS_CONTROL_REQUEST_HEADERS="idempotency-key",
    )
    assert response["Access-Control-Allow-Origin"] == "http://localhost:3000"
    assert response["Access-Control-Allow-Credentials"] == "true"
    assert "idempotency-key" in response["Access-Control-Allow-Headers"]
    assert "Access-Control-Allow-Origin" not in anon.get("health/", HTTP_ORIGIN="https://evil.example")


def test_django_admin_is_read_only_and_admin_only(client, settings):
    admin = AdminFactory(is_superuser=True)
    user = UserFactory()
    base = f"/{settings.ADMIN_URL}"
    assert client.post(f"{base}login/", {"username": user.email, "password": PASSWORD}).status_code == 200
    assert client.post(f"{base}login/", {"username": admin.email, "password": PASSWORD}).status_code == 302
    assert client.get(f"{base}accounts/user/").status_code == 200
    page = client.get(f"{base}accounts/user/{user.pk}/change/")
    assert page.status_code == 200 and user.password not in page.content.decode()
    assert client.post(f"{base}accounts/user/{user.pk}/delete/").status_code == 403


def test_seed_command(settings):
    settings.DEBUG = True
    call_command("seed_demo")
    call_command("seed_demo")  # Safe to repeat.
