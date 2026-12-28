"""A background service must never ask Bambu Lab for a login code: nobody is there to type it in."""
import io

import pytest
from bambulab import BambuAuthenticator
from bambulab.client import BambuAPIError
from django.core.management import CommandError, call_command

from bambu_run import mqtt_client
from bambu_run.mqtt_client import BambuLoginRequired, BambuPrinter

SAVED_TOKEN = "saved-token"
NEW_TOKEN = "new-token"


class FakeTerminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def logins(monkeypatch, tmp_path):
    """Count password logins (each one makes Bambu Lab send an email), with no saved token."""
    calls = []

    def fake_login(self, username, password, code_callback=None) -> str:
        calls.append(username)
        return NEW_TOKEN

    monkeypatch.setattr(BambuAuthenticator, "login", fake_login)
    monkeypatch.setattr(BambuAuthenticator, "load_token", lambda self: None)
    monkeypatch.setattr(BambuAuthenticator, "verify_token", lambda self, token: token == SAVED_TOKEN)
    monkeypatch.setenv("BAMBU_USERNAME", "someone@example.com")
    monkeypatch.setenv("BAMBU_PASSWORD", "password")
    monkeypatch.delenv("BAMBU_TOKEN", raising=False)
    monkeypatch.delenv("BAMBU_DEVICE_ID", raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    return calls


def test_collector_service_without_token_does_not_log_in(logins):
    with pytest.raises(CommandError, match="BAMBU_TOKEN"):
        call_command("bambu_collector")
    assert logins == []


def test_cloud_sync_without_token_does_not_log_in(logins):
    with pytest.raises(CommandError, match="BAMBU_TOKEN"):
        call_command("bambu_sync_cloud")
    assert logins == []


def test_expired_token_does_not_log_in(logins, monkeypatch):
    class ExpiredClient:
        def __init__(self, token: str) -> None:
            pass

        def get_user_info(self) -> dict:
            raise BambuAPIError("API request failed (401): token expired")

    monkeypatch.setattr(mqtt_client, "BambuClient", ExpiredClient)
    with pytest.raises(BambuLoginRequired):
        BambuPrinter(token="expired", device_id="X").connect()
    assert logins == []


def test_closed_stdin_counts_as_unattended(logins, monkeypatch):
    monkeypatch.setattr("sys.stdin", None)
    with pytest.raises(BambuLoginRequired):
        BambuPrinter()._ensure_token()
    assert logins == []


def test_service_uses_the_token_saved_by_an_earlier_login(logins, monkeypatch):
    monkeypatch.setattr(BambuAuthenticator, "load_token", lambda self: SAVED_TOKEN)
    assert BambuPrinter()._ensure_token() == SAVED_TOKEN
    assert logins == []


def test_person_at_a_terminal_can_still_log_in(logins, monkeypatch):
    monkeypatch.setattr("sys.stdin", FakeTerminal())
    assert BambuPrinter()._ensure_token() == NEW_TOKEN
    assert len(logins) == 1
