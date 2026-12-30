"""The Settings page: only for superusers, and the only place where a key is shown."""
import re

import pytest
from django.db import DatabaseError
from django.urls import reverse

from bambu_run.models import AccessKey, AISettings

PAGE = "/settings/"


@pytest.fixture
def owner(client, django_user_model):
    user = django_user_model.objects.create_superuser(username="owner", password="pw")
    client.force_login(user)
    return user


@pytest.fixture
def mcp_on(db):
    AISettings.objects.create(is_mcp_on=True)


def act(client, view, *args, **data):
    return client.post(reverse(f"bambu_run:{view}", args=args), data)


@pytest.mark.parametrize("name, args", [
    ("settings", []), ("mcp_switch", []), ("access_key_create", []), ("access_key_revoke", [1]),
    ("access_key_used", [1]), ("connect", []), ("models_refresh", []), ("tool_status", [])])
def test_only_superusers_get_in(client, django_user_model, name, args):
    url = reverse(f"bambu_run:{name}", args=args)
    send = client.get if name in ("settings", "access_key_used", "connect", "tool_status") else client.post
    assert send(url).status_code == 302
    client.force_login(django_user_model.objects.create_user(username="guest", password="pw", is_staff=True))
    assert send(url).status_code == 403
    assert "Settings" not in client.get("/").content.decode()


def test_the_switch(client, owner):
    assert "nothing can connect" in client.get(PAGE).content.decode()
    act(client, "mcp_switch", is_on="true")
    assert AISettings.load().is_mcp_on
    assert "http://testserver/mcp" in client.get(PAGE).content.decode()
    act(client, "mcp_switch", is_on="false")
    assert not AISettings.load().is_mcp_on and AISettings.objects.count() == 1


def test_a_key_is_shown_once(client, owner, mcp_on):
    response = act(client, "access_key_create", name="Laptop", can_add="true")
    html = response.content.decode()
    key = re.search(r"Bearer (br_[\w-]+)", html).group(1)
    assert "no-store" in response["Cache-Control"]
    assert AccessKey.find(key).can_add
    assert key not in client.get(PAGE).content.decode()

    act(client, "access_key_revoke", AccessKey.objects.get().pk)
    assert AccessKey.find(key) is None
    assert "Laptop" not in client.get(PAGE).content.decode()


def test_a_key_is_read_only_unless_asked(client, owner, mcp_on):
    act(client, "access_key_create", name="<b>Laptop</b>")
    assert not AccessKey.objects.get().can_add
    assert "<b>Laptop" not in client.get(PAGE).content.decode()
    assert act(client, "access_key_create", name=" ").status_code == 400


def test_a_database_that_cannot_change_is_no_error_page(client, owner, mcp_on, monkeypatch):
    def fail(*args, **kwargs):
        raise DatabaseError("read-only")
    monkeypatch.setattr(AccessKey, "make", fail)
    response = act(client, "access_key_create", name="Laptop")
    assert response.status_code == 400 and "Not saved" in response.content.decode()
    monkeypatch.setattr(AISettings, "load", fail)
    assert "migrate" in client.get(PAGE).content.decode()


def test_every_page_links_to_settings_when_the_project_has_it(client, owner, settings):
    assert 'href="/settings/"' in client.get("/").content.decode()
    settings.ROOT_URLCONF = "tests.urls_without_stock"
    assert "Settings" not in client.get("/").content.decode()


def test_the_connect_page_leads_from_off_to_connected(client, owner):
    page = reverse("bambu_run:connect")
    html = client.get(page).content.decode()
    assert "Turn on" in html and "Make a key" not in html
    assert act(client, "access_key_create", name="Codex").status_code == 400 and not AccessKey.objects.exists()
    response = act(client, "mcp_switch", is_on="true", back="connect", app="codex&x=//evil.example")
    assert response.url == f"{page}?app=codex%26x%3D%2F%2Fevil.example"

    html = act(client, "access_key_create", name="Codex", app="codex", can_add="false").content.decode()
    key = AccessKey.objects.get()
    used = reverse("bambu_run:access_key_used", args=[key.pk])
    assert 'data-app="codex"' in html and used in html
    assert client.get(used).json() == {"is_used": False}
    secret = re.search(r"Bearer (br_[\w-]+)", html).group(1)
    client.post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"}, content_type="application/json",
                HTTP_AUTHORIZATION=f"Bearer {secret}")
    assert client.get(used).json() == {"is_used": True}


def test_the_look_can_be_picked_without_the_tables(client, owner, monkeypatch):
    def fail(*args, **kwargs):
        raise DatabaseError("no such table")
    monkeypatch.setattr(AISettings, "load", fail)
    html = client.get(PAGE).content.decode()
    assert "RunLit Midnight Navy Coral" in html and "In the dashboard" in html
