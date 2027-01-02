"""The MCP address: who gets in, and what it answers in the new and the older protocol."""
import json

import pytest
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from bambu_run.ai import protocol
from bambu_run.models import AccessKey, AISettings, FilamentType

META = "io.modelcontextprotocol/"
NEW = {f"{META}protocolVersion": protocol.VERSION, f"{META}clientCapabilities": {}}


@pytest.fixture
def owner(db, django_user_model):
    AISettings.objects.create(is_mcp_on=True)
    return django_user_model.objects.create_superuser(username="owner", password="pw")


@pytest.fixture
def key(owner):
    protocol._limiter._times.clear()
    return AccessKey.make(owner, "Test", can_add=False)


@pytest.fixture
def post(client, key):
    def _post(method, params=None, key=key, headers=None, **extra):
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}, **extra}
        all_headers = {"Authorization": f"Bearer {key}", **(headers or {})}
        return client.post(
            "/mcp", json.dumps(message), content_type="application/json",
            **{f"HTTP_{name.upper().replace('-', '_')}": value for name, value in all_headers.items()})
    return _post


@pytest.fixture
def ask(post):
    """Send a message the way the new protocol wants it."""
    def _ask(method, headers=None, **params):
        sent = {"MCP-Protocol-Version": protocol.VERSION, "Mcp-Method": method}
        if "name" in params:
            sent["Mcp-Name"] = params["name"]
        return post(method, {**params, "_meta": NEW}, headers={**sent, **(headers or {})})
    return _ask


# ---------- who gets in ----------

def test_it_is_off_until_the_owner_turns_it_on(post):
    AISettings.objects.update(is_mcp_on=False)
    assert post("tools/list").status_code == 404
    AISettings.objects.all().delete()
    assert post("tools/list").status_code == 404


@pytest.mark.parametrize("header", ["", "Bearer", "Bearer ", "Bearer br_wrong", "Basic abc"])
def test_a_wrong_key_is_refused(post, header):
    response = post("tools/list", headers={"Authorization": header})
    assert (response.status_code, response["WWW-Authenticate"]) == (401, "Bearer")


def test_the_browser_login_does_not_count(client, owner):
    client.force_login(owner)
    assert client.post("/mcp", "{}", content_type="application/json").status_code == 401


def test_a_key_stops_with_its_user_or_when_revoked(post, owner):
    assert post("tools/list").status_code == 200
    for change in ({"is_superuser": False}, {"is_superuser": True, "is_active": False}):
        type(owner).objects.filter(pk=owner.pk).update(**change)
        assert post("tools/list").status_code == 401
    type(owner).objects.filter(pk=owner.pk).update(is_active=True)
    AccessKey.objects.update(revoked_at=timezone.now())
    assert post("tools/list").status_code == 401


def test_only_a_hash_of_the_key_is_saved(key):
    saved = AccessKey.objects.values().get()
    assert key not in str(saved) and saved["last_four"] == key[-4:]
    assert len(key) > 40


def test_other_sites_are_refused(post):
    assert post("tools/list", headers={"Origin": "https://evil.example"}).status_code == 403
    assert post("tools/list", headers={"Origin": "null"}).status_code == 403
    assert post("tools/list", headers={"Origin": "http://testserver"}).status_code == 200


def test_a_key_has_a_limit_per_minute(monkeypatch):
    limiter = protocol._Limiter()
    assert all(limiter.allows(1, now=0) for _ in range(protocol.MAX_REQUESTS))
    assert not limiter.allows(1, now=59)
    assert limiter.allows(2, now=59)
    assert limiter.allows(1, now=61)


def test_when_a_key_was_used_is_saved_once_a_minute(post, django_assert_num_queries):
    post("ping")
    assert AccessKey.objects.get().last_used_at
    with django_assert_num_queries(2):  # the switch and the key
        post("ping")


def test_reading_is_all_a_read_only_key_can_do(post, owner):
    names = {tool["name"] for tool in post("tools/list").json()["result"]["tools"]}
    assert "bambu_query_data" in names and "bambu_add_stock" not in names
    call = {"name": "bambu_add_filament_type", "arguments": {"type": "PC"}}
    assert "Unknown tool" in post("tools/call", call).json()["error"]["message"]
    assert not FilamentType.objects.exists()

    adder = AccessKey.make(owner, "Adder", can_add=True)
    assert post("tools/call", call, key=adder).json()["result"]["isError"] is False
    assert FilamentType.objects.filter(type="PC").exists()


# ---------- the new protocol ----------

def test_new_apps_need_no_session(ask):
    found = ask("server/discover").json()["result"]
    assert found["supportedVersions"][0] == protocol.VERSION and found["resultType"] == "complete"
    tools = ask("tools/list").json()["result"]
    assert tools["ttlMs"] and tools["cacheScope"] == "private"
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools["tools"])
    question = {"table": "spools", "fields": ["id"]}
    answer = ask("tools/call", name="bambu_query_data", arguments=question).json()["result"]
    assert json.loads(answer["content"][0]["text"]) == {"columns": ["id"], "rows": [], "has_more": False}


def test_headers_have_to_match_the_message(ask):
    wrong = ask("tools/list", headers={"Mcp-Method": "tools/call"})
    assert (wrong.status_code, wrong.json()["error"]["code"]) == (400, protocol.HEADER_MISMATCH)
    wrong = ask("tools/call", name="bambu_describe_data", headers={"Mcp-Name": "other"})
    assert wrong.json()["error"]["code"] == protocol.HEADER_MISMATCH


def test_an_unknown_version_is_told_what_works(post):
    meta = {**NEW, f"{META}protocolVersion": "2099-01-01"}
    response = post("tools/list", {"_meta": meta}, headers={
        "MCP-Protocol-Version": "2099-01-01", "Mcp-Method": "tools/list"})
    assert response.status_code == 400
    assert protocol.VERSION in response.json()["error"]["data"]["supported"]


def test_new_apps_get_404_for_what_does_not_exist(ask):
    assert ask("prompts/list").status_code == 404
    assert ask("initialize").status_code == 404


# ---------- the older protocol ----------

def test_older_apps_shake_hands_first(post):
    hello = post("initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert hello["protocolVersion"] == "2025-06-18" and "resultType" not in hello
    assert post("initialize", {"protocolVersion": "1999"}).json()["result"]["protocolVersion"] == "2025-11-25"
    assert post("ping").json()["result"] == {}
    assert post("prompts/list").json()["error"]["code"] == protocol.METHOD_NOT_FOUND


# ---------- bad messages ----------

@pytest.mark.parametrize("body, code", [
    ("{", protocol.PARSE_ERROR), ("[]", protocol.INVALID_REQUEST), ('{"id": 1}', protocol.INVALID_REQUEST),
    ('{"id": 1, "method": "ping", "params": []}', protocol.INVALID_REQUEST), ("\xff", protocol.PARSE_ERROR),
    ("[" * 100_000, protocol.PARSE_ERROR),
])
def test_nonsense_gets_an_error(client, key, body, code):
    response = client.post(
        "/mcp", body.encode("latin-1"), content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {key}")
    assert (response.status_code, response.json()["error"]["code"]) == (400, code)


def test_a_long_message_is_refused(client, key):
    response = client.post(
        "/mcp", b" " * (protocol.MAX_BODY_BYTES + 1), content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {key}")
    assert response.status_code == 413


def test_only_post_is_answered(client, key):
    assert client.get("/mcp", HTTP_AUTHORIZATION=f"Bearer {key}").status_code == 405


def test_a_notification_gets_no_answer(client, key):
    response = client.post(
        "/mcp", '{"method": "notifications/initialized"}', content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {key}")
    assert (response.status_code, response.content) == (202, b"")


@override_settings(BAMBU_RUN_AI_TOOLS=["tests.other_app_tools"])
def test_an_unexpected_error_stays_in_the_log(post, caplog):
    answer = post("tools/call", {"name": "weather_broken"}).content.decode()
    assert "hunter2" not in answer and "isError" in answer
    assert "hunter2" in caplog.text


def test_adding_is_logged_without_the_key(post, owner, caplog):
    adder = AccessKey.make(owner, "Desk", can_add=True)
    with caplog.at_level("INFO", logger="bambu_run"):
        post("tools/call", {"name": "bambu_add_filament_type", "arguments": {"type": "PC"}}, key=adder)
    assert "Desk" in caplog.text and "bambu_add_filament_type" in caplog.text and adder not in caplog.text


def test_the_address_has_no_slash():
    assert reverse("bambu_run:mcp") == "/mcp"


@override_settings(BAMBU_RUN_AI_ABOUT="The weather_ tools know the garden.")
def test_the_ai_is_told_about_the_tools_of_other_apps(post, ask):
    for told in (post("initialize").json(), ask("server/discover").json()):
        assert told["result"]["instructions"] == f"{protocol.INSTRUCTIONS} The weather_ tools know the garden."


def test_the_ai_is_told_nothing_extra_by_default(post):
    assert post("initialize").json()["result"]["instructions"] == protocol.INSTRUCTIONS
