"""JIRA_EMAIL / JIRA_API_TOKEN: (Windows) the user environment's in the
registry, or else the process's, read at each call. The registry is faked: no
real token is read here."""
from __future__ import annotations

import base64

import pytest

from test_board import grove_mod  # noqa: F401 (fixture)


@pytest.fixture
def reg(grove_mod, monkeypatch):
    """A fake HKCU\\Environment on a Windows grove, and the names looked up in it."""
    fake = {"values": {}, "asked": []}

    def read(name):
        fake["asked"].append(name)
        return fake["values"].get(name)

    monkeypatch.delenv("GROVE_USER_ENV", raising=False)
    monkeypatch.delenv("JIRA_EMAIL", raising=False)
    monkeypatch.delenv("JIRA_API_TOKEN", raising=False)
    monkeypatch.setattr(grove_mod, "USER_ENV_REGISTRY", True)
    monkeypatch.setattr(grove_mod, "registry_user_env", read)
    return fake


def creds(hdr):
    return base64.b64decode(hdr["Authorization"].removeprefix("Basic ")).decode()


def test_registry_wins_over_a_stale_process_value(grove_mod, reg, monkeypatch):
    monkeypatch.setenv("JIRA_EMAIL", "proc@example.invalid")
    monkeypatch.setenv("JIRA_API_TOKEN", "stale-token")
    reg["values"] = {"JIRA_EMAIL": "reg@example.invalid", "JIRA_API_TOKEN": "rotated-token"}
    assert creds(grove_mod.jira_headers()) == "reg@example.invalid:rotated-token"
    assert grove_mod.env_or_user("JIRA_API_TOKEN") == "rotated-token"


def test_process_value_when_the_registry_has_none(grove_mod, reg, monkeypatch):
    monkeypatch.setenv("JIRA_EMAIL", "proc@example.invalid")
    monkeypatch.setenv("JIRA_API_TOKEN", "proc-token")
    reg["values"] = {"JIRA_EMAIL": "reg@example.invalid"}
    assert creds(grove_mod.jira_headers()) == "reg@example.invalid:proc-token"
    assert reg["asked"] == ["JIRA_EMAIL", "JIRA_API_TOKEN"]


def test_not_windows_uses_the_process_value(grove_mod, reg, monkeypatch):
    monkeypatch.setattr(grove_mod, "USER_ENV_REGISTRY", False)
    monkeypatch.setenv("JIRA_EMAIL", "proc@example.invalid")
    monkeypatch.setenv("JIRA_API_TOKEN", "proc-token")
    reg["values"] = {"JIRA_EMAIL": "reg@example.invalid", "JIRA_API_TOKEN": "reg-token"}
    assert creds(grove_mod.jira_headers()) == "proc@example.invalid:proc-token"
    assert reg["asked"] == []


def test_read_at_each_call(grove_mod, reg):
    assert grove_mod.jira_headers() is None
    reg["values"] = {"JIRA_EMAIL": "reg@example.invalid", "JIRA_API_TOKEN": "added-later"}
    assert creds(grove_mod.jira_headers()) == "reg@example.invalid:added-later"
    reg["values"]["JIRA_API_TOKEN"] = "rotated"
    assert creds(grove_mod.jira_headers()) == "reg@example.invalid:rotated"


def test_neither_is_none(grove_mod, reg):
    assert grove_mod.jira_headers() is None
    assert grove_mod.user_env("JIRA_API_TOKEN") is None


def test_not_windows_never_reads_the_registry(grove_mod, reg, monkeypatch):
    monkeypatch.setattr(grove_mod, "USER_ENV_REGISTRY", False)
    reg["values"] = {"JIRA_EMAIL": "reg@example.invalid", "JIRA_API_TOKEN": "reg-token"}
    assert grove_mod.jira_headers() is None
    assert reg["asked"] == []


def test_sandbox_switch_never_reads_the_registry(grove_mod, reg, monkeypatch):
    monkeypatch.setenv("GROVE_USER_ENV", "0")
    reg["values"] = {"JIRA_EMAIL": "reg@example.invalid", "JIRA_API_TOKEN": "reg-token"}
    assert grove_mod.jira_headers() is None
    assert reg["asked"] == []


def test_the_test_sandbox_turns_the_registry_off(sb):
    assert sb.env["GROVE_USER_ENV"] == "0"


def test_tui_picks_up_a_token_at_its_next_jira_read(grove_mod, monkeypatch):
    from conftest import CHECKOUT
    monkeypatch.syspath_prepend(str(CHECKOUT))
    import grove_tui

    token = {"hdr": None}
    monkeypatch.setattr(grove_mod, "jira_headers", lambda: token["hdr"])
    monkeypatch.setattr(grove_mod, "ticket_statuses", lambda keys, hdr: {})
    board = grove_tui.Board(grove_mod, None)
    assert board.hdr is None
    token["hdr"] = {"Authorization": "Basic fake"}
    board.read_remote()
    assert board.hdr == {"Authorization": "Basic fake"}
