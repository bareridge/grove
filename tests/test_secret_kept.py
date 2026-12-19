"""grove secret keep / kept / drop (GH-121): the review bot's keys, encrypted at rest through systemd-creds.
A fake systemd-creds stands in: the real one and this machine's host key are never touched."""
from __future__ import annotations

import base64
import json
import os
import stat
import sys

import pytest

from conftest import CHECKOUT, WINDOWS
from test_board import grove_mod  # noqa: F401 (fixture)

sys.path.insert(0, str(CHECKOUT))

APP, TRI = "GROVE_REVIEW_APP_KEY", "GROVE_REVIEW_TRIAGE_KEY"
VALUE = "fake-" + "kept-value-for-tests-7f3a"

FAKE = r'''#!/usr/bin/env python3
import base64, os, sys
a = sys.argv[1:]
log = os.environ["FAKE_CREDS_LOG"]
open(log, "a").write(" ".join(a) + "\n")
if a[:1] == ["--version"]:
    print("systemd " + os.environ.get("FAKE_CREDS_VERSION", "257") + " (257.1)"); sys.exit(0)
assert a[0] == "--user", a
verb, name = a[1], [x for x in a if x.startswith("--name=")][0][7:]
rest = [x for x in a[2:] if not x.startswith("--")]
if verb == "encrypt":
    if os.environ.get("FAKE_CREDS_FAIL"): sys.exit(1)
    data = sys.stdin.buffer.read()
    open(rest[1], "wb").write(b"CRED:" + name.encode() + b":" + base64.b64encode(data[::-1]))
else:
    assert rest[1] == "-", "decrypt must go to a pipe"
    if os.environ.get("FAKE_CREDS_FAIL"): sys.exit(1)
    blob = open(rest[0], "rb").read()
    tag, n, b = blob.split(b":", 2)
    if n.decode() != name: sys.exit(1)
    sys.stdout.buffer.write(base64.b64decode(b)[::-1])
'''


@pytest.fixture
def creds(sb, grove_mod, monkeypatch):  # noqa: F811
    sb._stub("systemd-creds", FAKE)  # a .bat beside it on Windows
    hostkey = sb.root / "credential.secret"
    hostkey.write_text("not a real key", encoding="utf-8")
    log = sb.root / "creds.log"
    for k, v in {"GROVE_CRED_HOST_KEY": str(hostkey), "FAKE_CREDS_LOG": str(log)}.items():
        monkeypatch.setenv(k, v)
        sb.env[k] = v
    gs = grove_mod.sibling_module("grove_secret")
    monkeypatch.setattr(gs, "_on_linux", lambda: True)  # the fake stands in for systemd on any platform
    asked = []
    monkeypatch.setattr(gs, "obtain", lambda name, source, reason, sock, say, stored=True: asked.append(name) or VALUE)
    gs.asked, gs.hostkey, gs.log = asked, hostkey, log
    return gs


def test_keep_use_and_drop(creds, capsys):
    gs = creds
    path = gs.keep(APP)
    assert gs.asked == [APP]
    assert path == gs.kept_path(APP)
    if not WINDOWS:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert VALUE.encode() not in path.read_bytes()  # nothing in plain text
    assert [n for n, _ in gs.kept_list()] == [APP]
    assert gs.kept_value(APP) == VALUE
    assert gs.kept_value(TRI) == ""  # another name is not kept
    assert [p.name for p in path.parent.iterdir()] == [f"{APP}.cred"]  # no temp or plain file left, and decrypt wrote none
    assert gs.drop(APP) is True and gs.kept_value(APP) == "" and gs.kept_list() == []
    assert gs.drop(APP) is False
    out = capsys.readouterr()
    assert VALUE not in out.out + out.err
    assert VALUE not in gs.log.read_text()  # not on any command line either


@pytest.mark.parametrize("name", ["GITHUB_TOKEN", "grove_review_app_key", "", "GROVE_REVIEW_APP_KEY/../x"])
def test_a_name_off_the_list_is_refused_and_nothing_is_asked(creds, name):
    with pytest.raises(creds.SecretError) as e:
        creds.keep(name)
    assert "cannot be kept" in str(e.value)
    with pytest.raises(creds.SecretError):
        creds.drop(name)
    assert creds.asked == [] and not creds.creds_dir().exists()
    assert creds.kept_value(name) == ""


def test_no_host_key_says_what_to_run_and_stores_nothing(creds):
    creds.hostkey.unlink()
    with pytest.raises(creds.SecretError) as e:
        creds.keep(TRI)
    assert "sudo systemd-creds setup" in str(e.value)
    assert creds.asked == [] and not creds.creds_dir().exists()  # the phone was not even asked


def test_an_old_systemd_a_missing_program_or_another_os_refuses(creds, monkeypatch, sb):
    monkeypatch.setenv("FAKE_CREDS_VERSION", "255")
    with pytest.raises(creds.SecretError, match="256"):
        creds.keep(APP)
    monkeypatch.delenv("FAKE_CREDS_VERSION")
    monkeypatch.setattr(creds.shutil, "which", lambda n: None)
    with pytest.raises(creds.SecretError, match="not installed"):
        creds.keep(APP)
    assert creds.asked == []


def test_another_os_refuses_before_asking(creds, monkeypatch):
    for plat in ("darwin", "win32"):
        monkeypatch.setattr(creds, "_on_linux", lambda: False)
        monkeypatch.setattr(creds.sys, "platform", plat)
        with pytest.raises(creds.SecretError, match="Linux"):
            creds.keep(APP)
    assert creds.asked == [] and not creds.creds_dir().exists()


def test_the_real_platform_check():
    import grove_secret
    for plat, want in (("linux", True), ("darwin", False), ("win32", False)):
        with pytest.MonkeyPatch.context() as m:
            m.setattr(grove_secret.sys, "platform", plat)
            assert grove_secret._on_linux() is want


def test_each_keep_has_its_own_temp_file(creds):
    creds.keep(APP)
    creds.keep(APP)
    outs = [ln.split()[-1] for ln in creds.log.read_text().splitlines() if " encrypt " in ln]
    assert len(outs) == 2 and outs[0] != outs[1] and all(str(creds.creds_dir()) in o for o in outs)
    assert [p.name for p in creds.creds_dir().iterdir()] == [f"{APP}.cred"] and creds.kept_value(APP) == VALUE


def test_an_encrypt_failure_stores_nothing_and_says_nothing_of_the_value(creds, monkeypatch):
    monkeypatch.setenv("FAKE_CREDS_FAIL", "1")
    with pytest.raises(creds.SecretError) as e:
        creds.keep(APP)
    assert VALUE not in str(e.value)
    assert list(creds.creds_dir().iterdir()) == []


def test_a_kept_secret_that_will_not_open_falls_back_without_a_value(creds, monkeypatch):
    creds.keep(APP)
    monkeypatch.setenv("FAKE_CREDS_FAIL", "1")
    said = []
    assert creds.kept_value(APP, say=said.append) == ""
    assert said and VALUE not in " ".join(said) and f"grove secret keep {APP}" in said[0]


def test_review_uses_the_kept_app_key_without_the_phone_and_the_environment_stays_clean(creds, grove_mod, monkeypatch, capsys):
    creds.keep(APP)
    creds.keep(TRI)
    creds.asked.clear()
    gr = grove_mod.sibling_module("grove_review")
    monkeypatch.setattr(grove_mod, "config_data", lambda: {"reviewApp": {"appId": 5, "installationId": 7}})
    poster = grove_mod.review_app_poster(gr, True)
    assert poster.pem == VALUE and creds.asked == []
    assert grove_mod.review_triage_env(gr) == {TRI: VALUE}
    assert not [k for k in os.environ if k.startswith(gr.ENV_PREFIX) and k != "GROVE_REVIEW_TRIAGE_MODEL"]
    assert not any(v == VALUE for v in gr.agent_env().values()) and not any(k.startswith(gr.ENV_PREFIX) for k in gr.agent_env())
    out = capsys.readouterr()
    assert VALUE not in out.out + out.err


def test_a_key_from_grove_secret_run_still_wins_and_is_taken_out(creds, grove_mod, monkeypatch):
    creds.keep(APP)
    gr = grove_mod.sibling_module("grove_review")
    monkeypatch.setattr(grove_mod, "config_data", lambda: {"reviewApp": {"appId": 5, "installationId": 7}})
    monkeypatch.setenv(APP, "from-the-phone")
    monkeypatch.setenv(TRI, "triage-from-the-phone")
    assert grove_mod.review_app_poster(gr, True).pem == "from-the-phone" and APP not in os.environ
    assert grove_mod.review_triage_env(gr) is None  # the process's own


def test_without_a_kept_secret_everything_is_as_before(creds, grove_mod, monkeypatch):
    gr = grove_mod.sibling_module("grove_review")
    monkeypatch.setattr(grove_mod, "config_data", lambda: {"reviewApp": {"appId": 5, "installationId": 7}})
    assert grove_mod.review_triage_env(gr) is None
    with pytest.raises(grove_mod.Fail, match="grove secret run --env GROVE_REVIEW_APP_KEY"):
        grove_mod.review_app_poster(gr, True)


def test_the_commands(sb, creds):
    r = sb.grove("secret", "kept")
    assert "No secret is kept" in r.out
    creds.keep(TRI)
    r = sb.grove("secret", "kept")
    assert TRI in r.out and VALUE not in r.out + r.err
    assert sb.grove("secret", "drop", "OTHER", ok=None).code == 1
    assert sb.grove("secret", "drop", TRI).code == 0
    assert "No secret is kept" in sb.grove("secret", "kept").out


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the subprocess runs the real platform check")
def test_keep_on_a_machine_without_the_host_key_refuses_before_asking(sb, creds):
    creds.hostkey.unlink()
    r = sb.grove("secret", "keep", APP, "--for", "review", ok=None)
    assert r.code == 1 and "sudo systemd-creds setup" in r.err
    assert sb.grove("secret", "keep", "GITHUB_TOKEN", ok=None).code == 1
    assert not creds.creds_dir().exists()
