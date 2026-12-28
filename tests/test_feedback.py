"""grove feedback: what a report says, pictures without their metadata, and the
filing, with a fake gh: nothing here reaches GitHub."""
from __future__ import annotations

import json
import struct
import sys
import zlib

import pytest

from conftest import CHECKOUT

sys.path.insert(0, str(CHECKOUT))
import grove_feedback as gf  # noqa: E402

FAKE_GH = r'''
import json, pathlib, shutil, sys
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
how = json.loads((here / "fb.json").read_text(encoding="utf-8")) if (here / "fb.json").exists() else {}
if args[:1] == ["api"]:
    if how.get("login") is False:
        print("gh: To get started with GitHub CLI, please run: gh auth login", file=sys.stderr)
        sys.exit(4)
    print("octo-dev")
    sys.exit(0)
if args[:3] == ["issue", "create", "--help"]:
    print("FLAGS\n  -b, --body string" + ("" if how.get("old") else "\n      --attach file   Attach an image"))
    sys.exit(0)
if args[:2] == ["issue", "create"]:
    cwd = pathlib.Path.cwd()
    sent = here / "sent"
    sent.mkdir(exist_ok=True)
    n = len(list(sent.iterdir()))
    out = sent / str(n)
    out.mkdir()
    for f in cwd.iterdir():
        shutil.copy(f, out / f.name)
    (out / "args.json").write_text(json.dumps(args), encoding="utf-8")
    repo = args[args.index("-R") + 1].replace("github.com/", "")
    if how.get("create") == "fail":
        print(how.get("says", "HTTP 422: Validation Failed"), file=sys.stderr)
        sys.exit(how.get("code", 1))
    print(f"https://github.com/{repo}/issues/{n + 7}")
    if how.get("create") == "partial":
        print("failed to upload screenshot-2.png", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
print("fake gh: not expected: " + " ".join(args), file=sys.stderr)
sys.exit(1)
'''


def png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(extra: bytes = b"") -> bytes:
    return (gf.PNG_MAGIC + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + extra
            + png_chunk(b"IDAT", zlib.compress(b"\0\0\0\0")) + png_chunk(b"IEND", b""))


def seg(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


EXIF = b"Exif\0\0MM\0*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, 6, 0, 0) + b"SECRET-GPS"


def jpeg() -> bytes:
    scan = seg(0xDA, b"\x01\x01\0\0\x3f\0") + b"\x12\xff\x00\x34\xff\xd0\x56"
    return (b"\xff\xd8" + seg(0xE0, b"JFIF\0\x01\x02\0\0\x01\0\x01\x01\x01abc") + seg(0xE1, EXIF)
            + seg(0xE1, b"http://ns.adobe.com/xap/1.0/\0SECRET-XMP") + seg(0xFE, b"SECRET-COMMENT") + seg(0xE2, b"ICC_PROFILE\0SECRET-ICC")
            + seg(0xDB, b"\0" + bytes(64)) + seg(0xC2, b"\x08\0\x01\0\x01\x01\x01\x11\0") + scan + seg(0xFE, b"SECRET-BETWEEN") + scan
            + b"\xff\xd9" + b"SECRET-TRAILER")


def webp() -> bytes:
    body = (b"WEBP" + gf.riff_chunk(b"VP8X", bytes((0x2C, 0, 0, 0)) + bytes(6)) + gf.riff_chunk(b"ICCP", b"SECRET-ICC")
            + gf.riff_chunk(b"VP8 ", b"picture") + gf.riff_chunk(b"EXIF", b"SECRET-GPS") + gf.riff_chunk(b"XMP ", b"SECRET-XMP"))
    return b"RIFF" + struct.pack("<I", len(body)) + body + b"SECRET-TRAILER"


# --- pictures ---------------------------------------------------------------------

@pytest.mark.parametrize("make,ext", [
    (lambda: png(png_chunk(b"tEXt", b"Comment\0SECRET") + png_chunk(b"eXIf", b"SECRET") + png_chunk(b"iCCP", b"SECRET")) + b"SECRET", "png"),
    (jpeg, "jpg"), (webp, "webp")], ids=["png", "jpeg", "webp"])
def test_a_picture_loses_its_metadata_and_stays_a_picture(make, ext):
    clean, got = gf.clean_picture(make())
    assert got == ext and b"SECRET" not in clean
    assert gf.clean_picture(clean) == (clean, ext)


def test_a_jpeg_keeps_which_way_up_it_is_and_its_scans():
    clean, _ = gf.clean_picture(jpeg())
    at = clean.index(b"Exif\0\0")
    assert gf.exif_orientation(clean[at + 6:]) == 6
    assert clean.count(b"\x12\xff\x00\x34\xff\xd0\x56") == 2 and clean.endswith(b"\xff\xd9")


@pytest.mark.parametrize("data", [b"hello", gf.PNG_MAGIC + b"junk", b"\xff\xd8\xff\xe0junk", b"RIFF\x04\0\0\0WEBP",
                                  b"GIF89a....", png()[:-12]], ids=["text", "png", "jpeg", "webp", "gif", "cut-short"])
def test_what_is_not_a_picture_is_refused(data):
    with pytest.raises(ValueError):
        gf.clean_picture(data)


# --- the command ------------------------------------------------------------------

@pytest.fixture
def fb(sb):
    """The sandbox with the fake gh above; .how(...) sets how it behaves, .sent() what it was asked to create."""
    sb._stub("gh", FAKE_GH)

    class Fb:
        def how(self, **how):
            (sb.bin / "fb.json").write_text(json.dumps(how), encoding="utf-8")

        def sent(self):
            folder = sb.bin / "sent"
            if not folder.exists():
                return []
            return [{"args": json.loads((d / "args.json").read_text(encoding="utf-8")), "body": (d / "body.md").read_text(encoding="utf-8"),
                     "files": {f.name: f.read_bytes() for f in d.iterdir() if f.name.startswith("screenshot")}}
                    for d in sorted(folder.iterdir())]

        def run(self, *args, ok=True):
            r = sb.grove("feedback", *args, ok=ok)
            return r

        def json(self, *args, ok=True):
            return json.loads(sb.grove("feedback", "--json", *args, ok=ok).out)

    f = Fb()
    f.sb = sb
    return f


def shot(sb, name="holiday photo of my desk.png", data=None):
    path = sb.root / name
    path.write_bytes(data or png(png_chunk(b"tEXt", b"Comment\0SECRET")))
    return path


def test_yes_files_it_with_neutral_copies(fb):
    a, b = shot(fb.sb), shot(fb.sb, "b.jpg", jpeg())
    before = a.read_bytes()
    doc = fb.json("--yes", "--bug", "--screenshot", str(a), "--screenshot", str(b), "The board stays empty\nafter a reconnect.")
    assert doc["ok"] and doc["url"] == "https://github.com/bareridge/grove/issues/7" and doc["pictures"] == 2
    [sent] = fb.sent()
    assert sent["args"][:6] == ["issue", "create", "-R", "github.com/bareridge/grove", "--title=The board stays empty", "--body-file"]
    assert sent["args"][-4:] == ["--attach", "./screenshot-1.png#Screenshot 1", "--attach", "./screenshot-2.jpg#Screenshot 2"]
    assert sorted(sent["files"]) == ["screenshot-1.png", "screenshot-2.jpg"]
    assert not any(b"SECRET" in data for data in sent["files"].values())
    assert a.read_bytes() == before
    body = sent["body"]
    assert body.startswith("The board stays empty\nafter a reconnect.\n\n---\nSent with `grove feedback`.\n- grove: ")
    assert "- System: " in body and "- Kind: bug" in body
    assert str(fb.sb.root) not in body and "holiday" not in body


def test_the_app_and_a_title_and_secrets_are_masked(fb):
    token = "ghp_" + "a1" * 18
    fb.run("--yes", "--app", "--idea", "--title", f"Show {token}", f"text with {token}")
    [sent] = fb.sent()
    assert "github.com/bareridge/grove-mobile" in sent["args"]
    assert token not in sent["body"] and token not in " ".join(sent["args"]) and "<redacted>" in sent["body"]


def test_dry_run_and_no_terminal_send_nothing(fb):
    a = shot(fb.sb)
    out = fb.run("--dry-run", "--screenshot", str(a), "Something is off").out
    for want in ("bareridge/grove", "PUBLIC", "Title: Something is off", str(a.resolve()), "screenshot-1.png", "KB"):
        assert want in out, want
    r = fb.run("Something is off", ok=False)
    assert "PUBLIC" in r.out and "--yes" in r.err
    assert fb.sent() == [] and not (fb.sb.bin / "gh-calls.log").exists()


@pytest.mark.parametrize("args,why", [
    (["--yes"], "no text"),
    (["--yes", "--screenshot", "nope.png", "x"], "no such file"),
    (["--yes", "--request", "../../x", "x"], "--request"),
    (["--yes", "x" * 16_001], "over 16,000"),
])
def test_refusals_send_nothing(fb, args, why):
    r = fb.run(*args, ok=False)
    assert why in r.err and fb.sent() == []


def test_a_file_that_is_not_a_picture_is_refused(fb):
    r = fb.run("--yes", "--screenshot", str(shot(fb.sb, "notes.png", b"just words")), "x", ok=False)
    assert "isn't a PNG, JPEG or WebP" in r.err and fb.sent() == []


def test_the_same_request_is_filed_once(fb):
    first = fb.json("--yes", "--request", "req-0000-0001", "Once")
    again = fb.json("--yes", "--request", "req-0000-0001", "Once")
    assert again["duplicate"] and again["url"] == first["url"] and len(fb.sent()) == 1


def test_a_failed_try_can_be_sent_again_and_a_cut_short_one_cannot(fb):
    fb.how(create="fail")
    doc = fb.json("--yes", "--request", "req-0000-0002", "x", ok=False)
    assert doc["reason"] == "failed" and "422" in doc["message"]
    fb.how()
    assert fb.json("--yes", "--request", "req-0000-0002", "x")["ok"]
    record = fb.sb.home / ".grove" / "feedback" / "req-0000-0003.json"
    record.write_text(json.dumps({"at": 0}), encoding="utf-8")
    assert fb.json("--yes", "--request", "req-0000-0003", "x", ok=False)["reason"] == "unknown"
    assert len(fb.sent()) == 2


@pytest.mark.parametrize("says", [
    "HTTP 502: Bad Gateway (https://api.github.com/graphql)",
    'Post "https://api.github.com/graphql": read: connection reset by peer',
    "error connecting to api.github.com",
    "HTTP 408: Request Timeout",
    "GraphQL: Something went wrong while executing your query.",
    "unexpected EOF",
    "",
], ids=["502", "reset", "offline", "408", "graphql-broke", "eof", "silent"])
def test_a_failure_that_may_have_filed_it_is_never_sent_twice(fb, says):
    fb.how(create="fail", says=says)
    doc = fb.json("--yes", "--request", "req-0000-0004", "x", ok=False)
    assert doc["reason"] == "unknown" and gf.MAYBE in doc["message"]
    fb.how()
    assert fb.json("--yes", "--request", "req-0000-0004", "x", ok=False)["reason"] == "unknown"
    assert len(fb.sent()) == 1


@pytest.mark.parametrize("says,code", [
    ("HTTP 403: API rate limit exceeded", 1),
    ("GraphQL: was submitted too quickly (createIssue)", 1),
    ("the 'bareridge/grove' repository has disabled issues", 1),
    ("To get started, please run: gh auth login", 4),
], ids=["403", "graphql", "disabled", "auth"])
def test_a_refusal_can_be_sent_again(fb, says, code):
    fb.how(create="fail", says=says, code=code)
    assert fb.json("--yes", "--request", "req-0000-0005", "x", ok=False)["reason"] == "failed"
    fb.how()
    assert fb.json("--yes", "--request", "req-0000-0005", "x")["ok"]


@pytest.mark.parametrize("where", ["gh", "cleanup"])
def test_an_interrupt_once_gh_has_started_keeps_the_request(fb, monkeypatch, where):
    real = gf.gh_run

    def gh_run(g, args, **kw):
        if args[:2] == ["issue", "create"] and "--help" not in args:
            if where == "gh":
                raise KeyboardInterrupt
        return real(g, args, **kw)

    def rmtree(*a, **kw):
        raise KeyboardInterrupt

    g = module(fb, monkeypatch)
    monkeypatch.setattr(gf, "gh_run", gh_run)
    if where == "cleanup":
        monkeypatch.setattr(gf.tempfile, "tempdir", str(fb.sb.root))  # the folder left behind goes with the sandbox
        monkeypatch.setattr(gf.shutil, "rmtree", rmtree)
    report = gf.build(g, "x", "", "", "grove", [])
    with pytest.raises(gf.Problem if where == "gh" else KeyboardInterrupt) as e:
        gf.send(g, report, "req-0000-0006")
    if where == "gh":
        assert e.value.reason == "unknown"
    with pytest.raises(gf.Problem) as again:
        gf.claim(g, "req-0000-0006")
    assert again.value.reason == "unknown"


def test_some_pictures_failing_is_said_with_the_url(fb):
    fb.how(create="partial")
    r = fb.run("--yes", "--screenshot", str(shot(fb.sb)), "x")
    assert "not every picture" in r.out and "issues/7" in r.out


def test_an_old_gh_is_said_and_text_only_goes(fb):
    fb.how(old=True)
    a = str(shot(fb.sb))
    doc = fb.json("--yes", "--screenshot", a, "x", ok=False)
    assert doc["reason"] == "gh-too-old" and "--text-only" in doc["message"] and fb.sent() == []
    assert fb.json("--yes", "--text-only", "--screenshot", a, "x")["pictures"] == 0
    assert "--attach" not in fb.sent()[0]["args"]
    doc = fb.json("--check")
    assert doc["ready"] and not doc["attach"] and doc["reason"] == "gh-too-old"


def test_check_says_whether_and_where(fb):
    doc = fb.json("--check")
    assert doc["ready"] and doc["attach"] and doc["login"] == "octo-dev"
    assert [r["repo"] for r in doc["repos"]] == ["bareridge/grove", "bareridge/grove-mobile"]
    fb.how(login=False)
    doc = fb.json("--check")
    assert not doc["ready"] and doc["reason"] == "no-login" and "gh auth login" in doc["message"]
    assert fb.json("--yes", "x", ok=False)["reason"] == "no-login"


# --- at a terminal ----------------------------------------------------------------

def module(fb, monkeypatch):
    """grove's module, the sandbox's, loaded in this process with the sandbox's environment."""
    import importlib.util
    for k, v in fb.sb.env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location("grove_for_feedback", fb.sb.tool / "grove.py")
    g = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, g)
    spec.loader.exec_module(g)
    return g


def at_terminal(fb, monkeypatch, answers, **flags):
    """main() with a person answering, in process."""
    import argparse
    g = module(fb, monkeypatch)
    a = argparse.Namespace(text=[], title=None, bug=False, idea=False, app=False, screenshot=None, text_only=False,
                           dry_run=False, yes=False, check=False, json=False, request=None)
    vars(a).update(flags)
    left = list(answers)
    return gf.main(g, a, ask=lambda q: left.pop(0))


def test_without_text_it_asks_and_files_only_on_a_yes(fb, monkeypatch, capsys):
    a = shot(fb.sb)
    assert at_terminal(fb, monkeypatch, ["It broke", "", "b", str(a), "", "n"]) == 1
    assert fb.sent() == [] and "PUBLIC" in capsys.readouterr().out
    assert at_terminal(fb, monkeypatch, ["It broke", "", "b", str(a), "", "y"]) == 0
    [sent] = fb.sent()
    assert "- Kind: bug" in sent["body"] and list(sent["files"]) == ["screenshot-1.png"]


def test_an_old_gh_offers_the_text_alone(fb, monkeypatch):
    fb.how(old=True)
    a = str(shot(fb.sb))
    assert at_terminal(fb, monkeypatch, ["n"], text=["x"], screenshot=[a]) == 1
    assert at_terminal(fb, monkeypatch, ["y", "y"], text=["x"], screenshot=[a]) == 0
    [sent] = fb.sent()
    assert sent["files"] == {}


def test_a_broken_pack_does_not_stop_a_report(fb):
    (fb.sb.tool / "pack.json").write_text("{not json", encoding="utf-8")
    assert fb.json("--yes", "x")["ok"]
