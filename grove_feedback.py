"""grove feedback: a problem or an idea, with pictures, filed as a GitHub issue.

    grove feedback ["text"] [--bug|--idea] [--app] [--title <t>] [--screenshot <path>]...

The issue goes to grove's repository, or with --app to the phone app's (grove-mobile):
one of those two, never one a caller names. Both are PUBLIC, so the whole report is
shown first and nothing leaves this machine before a yes (--yes: a caller that already
asked, such as the bridge).

The body is the user's text, grove's version and channel, and the system: no machine,
repo, branch, folder, account or agent name of grove's own. Text goes through grove's
redact(). A picture is sent as a copy rebuilt from the parts that draw it (location,
camera, comments and anything appended are left behind) under a neutral name; the
original is only read. It is filed with the person's own `gh`.

With --request <id> the same report sent twice is filed once: grove records the id
before it calls gh, under ~/.grove/feedback/. Once `gh issue create` has started, only
GitHub refusing it counts as "nothing was filed"; anything else is "unknown".
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

VERSION = 1  # feedback --json's document
TARGETS = {"grove": "bareridge/grove", "app": "bareridge/grove-mobile"}
MAX_PICTURES = 6
MAX_PICTURE_BYTES = 10 * 1024 * 1024  # GitHub's own limit for an image
MAX_TITLE = 200
MAX_TEXT = 16_000
TITLE_FROM_TEXT = 72
GH_TIMEOUT = 180
BUSY_SECONDS = GH_TIMEOUT + 60
KEEP_REQUESTS = 30 * 24 * 3600
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
TOO_OLD = "This gh is too old to send pictures (no `gh issue create --attach`): update GitHub CLI, or send only the text (--text-only)."
PARTIAL = "The issue was made, but not every picture was uploaded: check it and add the missing ones there."
MAYBE = "The issue may or may not have been made. Look in the repository's issues before sending it again."
# How `gh issue create` says GitHub made nothing. A dropped connection, a 5xx or anything
# not known to be a refusal may have come after the issue was made.
REFUSED = re.compile(r"\bHTTP (?!408|499)4\d\d\b|\bGraphQL: (?!Something went wrong|.*(?:timeout|timed out))"
                     r"|\bhas disabled issues\b|^unknown (?:shorthand )?flag|\bgh auth login\b", re.I | re.M)
NO_GH = "GitHub CLI (gh) isn't installed or isn't on PATH: install it from https://cli.github.com, then `gh auth login`."


class Problem(Exception):
    """Why a report was not filed: a reason code a program reads, and a line for a person."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


# --- pictures ---------------------------------------------------------------------

BROKEN = "it is damaged, or not really a picture"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"cHRM", b"gAMA", b"sRGB", b"sBIT", b"cICP", b"bKGD", b"pHYs",
            b"acTL", b"fcTL", b"fdAT"}


def clean_png(data: bytes) -> bytes:
    out, at, seen = [PNG_MAGIC], len(PNG_MAGIC), []
    while at + 12 <= len(data):
        size = struct.unpack(">I", data[at:at + 4])[0]
        kind = data[at + 4:at + 8]
        end = at + 12 + size
        if end > len(data) or struct.unpack(">I", data[end - 4:end])[0] != zlib.crc32(data[at + 4:end - 4]):
            raise ValueError(BROKEN)
        seen.append(kind)
        if kind in PNG_KEEP:
            out.append(data[at:end])
        at = end
        if kind == b"IEND":
            break
    if not seen or seen[0] != b"IHDR" or b"IDAT" not in seen or seen[-1] != b"IEND":
        raise ValueError(BROKEN)
    return b"".join(out)  # anything after IEND is left behind


def exif_orientation(tiff: bytes) -> int:
    """The orientation (1-8) in an Exif block's first directory, else 1."""
    order = {b"II": "<", b"MM": ">"}.get(tiff[:2])
    if not order:
        return 1
    try:
        at = struct.unpack(order + "I", tiff[4:8])[0]
        for i in range(struct.unpack(order + "H", tiff[at:at + 2])[0]):
            entry = tiff[at + 2 + 12 * i:at + 14 + 12 * i]
            if struct.unpack(order + "H", entry[:2])[0] == 0x0112:
                value = struct.unpack(order + "H", entry[8:10])[0]
                return value if 1 <= value <= 8 else 1
    except struct.error:
        pass
    return 1


def jpeg_segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def clean_jpeg(data: bytes) -> bytes:
    out, at, frame, scan = [b"\xff\xd8"], 2, False, False
    while True:
        if at >= len(data) or data[at] != 0xFF:
            raise ValueError(BROKEN)
        while at < len(data) and data[at] == 0xFF:
            at += 1
        if at >= len(data):
            raise ValueError(BROKEN)
        marker = data[at]
        at += 1
        if marker == 0xD9:
            break  # what follows (a second picture, a motion photo's video) is left behind
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if at + 2 > len(data):
            raise ValueError(BROKEN)
        size = struct.unpack(">H", data[at:at + 2])[0]
        if size < 2 or at + size > len(data):
            raise ValueError(BROKEN)
        body = data[at + 2:at + size]
        at += size
        if marker == 0xE0 and body.startswith(b"JFIF\0") and len(body) >= 12:
            out.append(jpeg_segment(marker, body[:12] + b"\0\0"))  # without its thumbnail
        elif marker == 0xEE and body.startswith(b"Adobe"):
            out.append(jpeg_segment(marker, body[:12]))  # how to read its colours
        elif marker == 0xE1 and body.startswith(b"Exif\0\0"):
            turn = exif_orientation(body[6:])
            if turn != 1:  # only which way up, or a phone's photo lies on its side
                tiff = b"MM\0*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, turn, 0, 0)
                out.append(jpeg_segment(marker, b"Exif\0\0" + tiff))
        elif 0xC0 <= marker <= 0xCF or marker in (0xDB, 0xDC, 0xDD):
            frame = frame or (0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC))
            out.append(jpeg_segment(marker, body))
        elif marker == 0xDA:
            scan = True
            out.append(jpeg_segment(marker, body))
            start = at
            while True:  # the scan's own data, up to the next real marker
                at = data.find(b"\xff", at)
                if at < 0 or at + 1 >= len(data):
                    raise ValueError(BROKEN)
                if data[at + 1] == 0x00 or 0xD0 <= data[at + 1] <= 0xD7:
                    at += 2
                    continue
                if data[at + 1] == 0xFF:
                    at += 1
                    continue
                break
            out.append(data[start:at])
    if not (frame and scan):
        raise ValueError(BROKEN)
    out.append(b"\xff\xd9")
    return b"".join(out)


def riff_chunks(data: bytes):
    at = 0
    while at + 8 <= len(data):
        kind, size = data[at:at + 4], struct.unpack("<I", data[at + 4:at + 8])[0]
        if at + 8 + size > len(data):
            raise ValueError(BROKEN)
        yield kind, data[at + 8:at + 8 + size]
        at += 8 + size + (size & 1)


def riff_chunk(kind: bytes, body: bytes) -> bytes:
    return kind + struct.pack("<I", len(body)) + body + (b"\0" if len(body) & 1 else b"")


def clean_webp(data: bytes) -> bytes:
    size = struct.unpack("<I", data[4:8])[0]
    if size < 4 or size + 8 > len(data):
        raise ValueError(BROKEN)
    out, picture = [], False
    for kind, body in riff_chunks(data[12:size + 8]):
        if kind == b"VP8X" and body:
            body = bytes((body[0] & ~0x2C,)) + body[1:]  # no colour profile, Exif or XMP
        elif kind == b"ANMF":
            frames = [riff_chunk(k, b) for k, b in riff_chunks(body[16:]) if k in (b"ALPH", b"VP8 ", b"VP8L")]
            body = body[:16] + b"".join(frames)
        elif kind not in (b"VP8 ", b"VP8L", b"ALPH", b"ANIM"):
            continue
        picture = picture or kind in (b"VP8 ", b"VP8L", b"ANMF")
        out.append(riff_chunk(kind, body))
    if not picture:
        raise ValueError(BROKEN)
    joined = b"WEBP" + b"".join(out)
    return b"RIFF" + struct.pack("<I", len(joined)) + joined


def clean_picture(data: bytes) -> tuple[bytes, str]:
    """(the picture without its metadata, its extension); ValueError says why not."""
    if data.startswith(PNG_MAGIC):
        return clean_png(data), "png"
    if data.startswith(b"\xff\xd8\xff"):
        return clean_jpeg(data), "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return clean_webp(data), "webp"
    raise ValueError("it isn't a PNG, JPEG or WebP picture")


def load_pictures(paths: list[str]) -> list[dict]:
    if len(paths) > MAX_PICTURES:
        raise Problem("bad-picture", f"At most {MAX_PICTURES} pictures in one report ({len(paths)} given).")
    pictures = []
    for n, raw in enumerate(paths, 1):
        path = Path(raw).expanduser()
        try:
            if not path.is_file():
                raise Problem("bad-picture", f"{raw}: no such file.")
            too_big = f"{raw}: over {MAX_PICTURE_BYTES // (1024 * 1024)} MB."
            if path.stat().st_size > MAX_PICTURE_BYTES:
                raise Problem("bad-picture", too_big)
            data, ext = clean_picture(path.read_bytes())
        except OSError as e:
            raise Problem("bad-picture", f"{raw}: could not be read ({e.strerror or e}).") from None
        except ValueError as e:
            raise Problem("bad-picture", f"{raw}: {e}.") from None
        pictures.append({"path": str(path.resolve()), "name": f"screenshot-{n}.{ext}", "alt": f"Screenshot {n}", "data": data})
    return pictures


# --- the report -------------------------------------------------------------------

def system_line() -> tuple[str, str]:
    """(grove's environment name, the system as the report says it): version numbers
    only, since a custom kernel's or build's own suffix can name a machine."""
    number = lambda text: (re.match(r"[\d.]*\d", text or "") or [""])[0]  # noqa: E731
    if os.name == "nt":
        kind, version = "Windows", f"{platform.release()} ({number(platform.version())})"
    elif sys.platform == "darwin":
        kind, version = "macOS", number(platform.mac_ver()[0])
    else:
        wsl = os.environ.get("WSL_DISTRO_NAME") or "microsoft" in platform.uname().release.lower()
        kind, version = ("WSL" if wsl else "Linux"), "kernel " + number(platform.release())
    return kind, f"{kind}, {version}, {platform.machine()}"


def footer(g, kind: str = "") -> str:
    version = g.grove_build_version()
    lines = ["Sent with `grove feedback`.", f"- grove: {version} ({'edge' if '-edge' in version else 'stable'})",
             f"- System: {system_line()[1]}"]
    if kind:
        lines.append(f"- Kind: {kind}")
    return "\n".join(lines)


def title_from(text: str) -> str:
    line = next((l.strip().lstrip("#").strip() for l in text.splitlines() if l.strip().lstrip("#").strip()), "")
    if len(line) <= TITLE_FROM_TEXT:
        return line
    cut = line[:TITLE_FROM_TEXT].rsplit(" ", 1)[0]
    return (cut if len(cut) > TITLE_FROM_TEXT // 2 else line[:TITLE_FROM_TEXT]).rstrip() + "…"


def build(g, text: str, title: str, kind: str, target: str, pictures: list[str]) -> dict:
    text = g.redact(text.replace("\r\n", "\n").replace("\x00", "").strip())
    if not text:
        raise Problem("bad-input", "There is no text: say what is wrong or what you would like.")
    if len(text) > MAX_TEXT:
        raise Problem("bad-input", f"The text is over {MAX_TEXT:,} characters.")
    title = " ".join(g.redact(title or "").split()) or title_from(text)
    if not title:
        raise Problem("bad-input", "There is no title: give one with --title.")
    if len(title) > MAX_TITLE:
        raise Problem("bad-input", f"The title is over {MAX_TITLE} characters.")
    return {"target": target, "repo": TARGETS[target], "title": title,
            "body": f"{text}\n\n---\n{footer(g, kind)}\n", "pictures": load_pictures(pictures)}


def preview(report: dict) -> str:
    lines = [f"This report will be filed on github.com/{report['repo']}, a PUBLIC repository: anyone can read it.", "",
             f"Title: {report['title']}", "Body:"]
    lines += ["  " + l for l in report["body"].rstrip("\n").split("\n")]
    if report["pictures"]:
        lines += ["", "Pictures, sent as copies without their metadata. Anything private in them must already be covered:"]
        lines += [f"  {p['path']}  ({size_of(len(p['data']))}) as {p['name']}" for p in report["pictures"]]
    else:
        lines += ["", "No pictures."]
    return "\n".join(lines)


def size_of(n: int) -> str:
    return f"{n / (1024 * 1024):.1f} MB" if n >= 1024 * 1024 else f"{max(1, round(n / 1024))} KB"


# --- gh ---------------------------------------------------------------------------

def gh_run(g, args: list[str], timeout: float = 60, cwd: str | None = None) -> subprocess.CompletedProcess:
    gh = g.gh_exe()
    if not gh:
        raise Problem("no-gh", NO_GH)
    env = {**os.environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"}
    return subprocess.run([gh, *args], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)


def last_line(g, text: str) -> str:
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return g.redact(lines[-1])[:300] if lines else ""


def gh_ready(g) -> dict:
    """{"login", "attach"}, or Problem: is gh there, logged in, and able to attach. Reads only."""
    try:
        r = gh_run(g, ["api", "--hostname", "github.com", "user", "--jq", ".login"], timeout=30)
        if r.returncode:
            raise Problem("no-login", "gh can't reach your GitHub account: log in with `gh auth login`"
                          + (f" ({last_line(g, r.stderr)})." if last_line(g, r.stderr) else "."))
        help_text = gh_run(g, ["issue", "create", "--help"], timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Problem("no-gh", f"gh could not be run ({e.__class__.__name__}).") from None
    return {"login": r.stdout.strip(), "attach": "--attach" in help_text.stdout}


def request_file(g, request: str) -> Path:
    return Path(g.STATE_DIR) / "feedback" / f"{request}.json"


def claim(g, request: str) -> dict | None:
    """Takes this request id for one filing: None when it is ours, the result
    already filed under it, or Problem while another is filing it (or one was cut
    short, so it may have been filed)."""
    path = request_file(g, request)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    for old in path.parent.glob("*.json"):
        try:
            if time.time() - old.stat().st_mtime > KEEP_REQUESTS:
                old.unlink()
        except OSError:
            pass
    try:
        with open(path, "x", encoding="utf-8") as f:
            json.dump({"at": int(time.time())}, f)
        return None
    except FileExistsError:
        pass
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    if kept.get("result"):
        return {**kept["result"], "duplicate": True}
    if time.time() - kept.get("at", 0) < BUSY_SECONDS and not kept.get("unknown"):
        raise Problem("in-progress", "This report is being filed already.")
    raise Problem("unknown", "An earlier try was cut short and may have filed this report: look in the repository's issues before sending it again.")


def keep(g, request: str, doc: dict | None) -> None:
    """What became of a claimed request: its result, "unknown" (doc {}), or nothing
    filed (None), which lets the same id try again."""
    path = request_file(g, request)
    try:
        if doc is None:
            path.unlink()
        else:
            path.write_text(json.dumps({"at": int(time.time()), "result": doc} if doc else {"unknown": True}), encoding="utf-8")
    except OSError:
        pass


def file_issue(g, report: dict, started: list) -> tuple[dict | None, bool, str]:
    """(result, may_exist, why); started gets an entry once `gh issue create` runs. The copies live in a folder of their own, so gh
    is given neutral names and nothing else is in reach of a reference."""
    title = report["title"]
    gh = g.gh_exe() or ""
    if gh.lower().endswith((".bat", ".cmd")):
        title = re.sub(r'[&|<>^%"!]', " ", title)  # cmd.exe would read these from a shim's arguments
    folder = tempfile.mkdtemp(prefix="grove-feedback-")
    try:
        Path(folder, "body.md").write_text(report["body"], encoding="utf-8")
        args = ["issue", "create", "-R", f"github.com/{report['repo']}", f"--title={title}", "--body-file", "body.md"]
        for p in report["pictures"]:
            Path(folder, p["name"]).write_bytes(p["data"])
            args += ["--attach", f"./{p['name']}#{p['alt']}"]
        try:
            started.append(True)
            r = gh_run(g, args, timeout=GH_TIMEOUT, cwd=folder)
        except subprocess.TimeoutExpired:
            return None, True, f"gh did not answer in time. {MAYBE}"
        except KeyboardInterrupt:
            return None, True, f"Interrupted while gh was filing it. {MAYBE}"
        except (OSError, Problem) as e:  # gh never started
            started.clear()
            if isinstance(e, Problem):
                raise
            return None, False, f"gh could not be run ({e.strerror or e})."
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    urls = re.findall(rf"https://github\.com/{re.escape(report['repo'])}/issues/\d+", r.stdout or "")
    if not urls:
        why = last_line(g, r.stderr) or f"gh exit {r.returncode}"
        # 4: gh's own "log in first"; below 0: killed by a signal, whatever it had said.
        if r.returncode == 4 or (r.returncode > 0 and REFUSED.search(r.stderr or "")):
            return None, False, why
        return None, True, f"gh did not say what became of it ({why}). {MAYBE}"
    result = {"target": report["target"], "repo": report["repo"], "url": urls[-1], "pictures": len(report["pictures"])}
    if r.returncode:
        result["warning"] = f"{PARTIAL} {last_line(g, r.stderr)}".strip()
    return result, False, ""


def send(g, report: dict, request: str = "") -> dict:
    """Files a report the user has agreed to: the result, or Problem."""
    if request:
        done = claim(g, request)
        if done:
            return done
    started: list = []
    try:
        state = gh_ready(g)
        if report["pictures"] and not state["attach"]:
            raise Problem("gh-too-old", TOO_OLD)
        result, may_exist, why = file_issue(g, report, started)
    except BaseException:
        if request:
            keep(g, request, {} if started else None)
        raise
    if request:
        keep(g, request, result if result else {} if may_exist else None)
    if not result:
        raise Problem("unknown" if may_exist else "failed", why)
    return result


def check(g) -> dict:
    """Whether a report can be sent from here, and where to: what the bridge asks first."""
    doc = {"ready": False, "attach": False, "repos": [{"target": t, "repo": r} for t, r in TARGETS.items()],
           "footer": footer(g), "limits": {"pictures": MAX_PICTURES, "pictureBytes": MAX_PICTURE_BYTES, "title": MAX_TITLE, "text": MAX_TEXT}}
    try:
        state = gh_ready(g)
    except Problem as e:
        return {**doc, "reason": e.reason, "message": str(e)}
    doc.update(ready=True, attach=state["attach"], login=state["login"])
    if not state["attach"]:
        doc.update(reason="gh-too-old", message=TOO_OLD)
    return doc


# --- the command ------------------------------------------------------------------

def terminal_ask():
    """input, when a person is at a terminal; else None."""
    try:
        return input if sys.stdin.isatty() and sys.stdout.isatty() else None
    except (AttributeError, ValueError):
        return None


def ask_line(ask, question: str) -> str:
    try:
        return ask(question).strip()
    except EOFError:
        return ""


def ask_report(ask, say, a) -> str:
    """The text, and what else was not given, asked at the terminal."""
    say("What is wrong, or what would you like? An empty line ends it.")
    lines = []
    while True:
        try:
            line = ask("> ")
        except EOFError:
            break
        if not line.strip():
            break
        lines.append(line)
    if lines and not (a.bug or a.idea):
        kind = ask_line(ask, "A bug or an idea? [b/i, Enter to skip] ").lower()
        a.bug, a.idea = kind.startswith("b"), kind.startswith("i")
    if lines and not a.screenshot:
        a.screenshot = []
        while len(a.screenshot) < MAX_PICTURES:
            path = ask_line(ask, "A picture's path (Enter for none or no more): ").strip("'\"")
            if not path:
                break
            a.screenshot.append(path)
    return "\n".join(lines)


def main(g, a, ask=None) -> int:
    ask = ask or terminal_ask()
    # With --json the document is all of stdout.
    say = (lambda line="": print(line, file=sys.stderr)) if a.json else (lambda line="": print(line))

    def finish(doc: dict) -> int:
        if a.json:
            print(json.dumps({"version": VERSION, **doc}))
        return 0 if doc["ok"] else 1

    try:
        if a.check:
            doc = check(g)
            if not a.json:
                say(f"Ready: gh is logged in as {doc['login']}" + (" and can attach pictures." if doc["attach"] else "; " + TOO_OLD)
                    if doc["ready"] else doc["message"])
                return 0 if doc["ready"] else 1
            return finish({"ok": True, **doc})
        if a.request and not REQUEST_ID.fullmatch(a.request):
            raise Problem("bad-input", "--request takes 8 to 64 letters, digits, _ or -.")
        text = " ".join(a.text)
        if not text.strip() and ask and not a.yes:
            text = ask_report(ask, say, a)
        report = build(g, text, a.title or "", "bug" if a.bug else "idea" if a.idea else "",
                       "app" if a.app else "grove", [] if a.text_only else list(a.screenshot or []))
        if a.dry_run:
            say(preview(report))
            say("\nDry run: nothing was sent.")
            return finish({"ok": True, "dryRun": True, **{k: report[k] for k in ("target", "repo", "title", "body")},
                           "pictures": [{"path": p["path"], "name": p["name"], "bytes": len(p["data"])} for p in report["pictures"]]})
        if not a.yes:
            say(preview(report))
            say()
            if not ask:
                raise Problem("needs-yes", "Nothing was sent: there is no terminal to ask at. Run it in one, or pass --yes once the user has agreed.")
            if report["pictures"] and not gh_ready(g)["attach"]:
                say(TOO_OLD)
                if ask_line(ask, "Send only the text? [y/N] ").lower() not in ("y", "yes"):
                    say("Nothing was sent.")
                    return finish({"ok": False, "reason": "gh-too-old", "message": TOO_OLD})
                report["pictures"] = []
            if ask_line(ask, f"File it on {report['repo']} (public)? [y/N] ").lower() not in ("y", "yes"):
                say("Nothing was sent.")
                return finish({"ok": False, "reason": "declined", "message": "Nothing was sent."})
        result = send(g, report, a.request or "")
        if result.get("warning"):
            say(result["warning"])
        say(f"{'Already filed' if result.get('duplicate') else 'Filed'}: {result['url']}")
        return finish({"ok": True, **result})
    except Problem as e:
        print(str(e), file=sys.stderr)
        return finish({"ok": False, "reason": e.reason, "message": str(e)})


# --- grove tui --------------------------------------------------------------------

async def tui_flow(app, tui) -> None:
    """grove tui's "Send feedback": the same questions, then `grove feedback` itself,
    first as a dry run to show the report and then, on a yes, to file it."""
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import ModalScreen
    from textual.widgets import Button, Static

    class Report(ModalScreen):
        BINDINGS = [tui.Binding("y", "yes", "yes"), tui.Binding("n", "no", "no"), tui.Binding("escape", "no", "no")]
        DEFAULT_CSS = "#feedback-report { height: auto; max-height: 24; }"

        def __init__(self, report: str):
            super().__init__()
            self.report = report

        def compose(self):
            with Vertical(classes="dialog wide"):
                yield Static(tui.Text("Send this report?", style=f"bold {tui.BLUE}"), classes="title")
                with VerticalScroll(id="feedback-report"):
                    yield Static(tui.Text(self.report))
                with Horizontal(classes="buttons"):
                    yield Button("File it publicly (y)", id="yes", variant="primary")
                    yield Button("Cancel (n)", id="no")

        def on_mount(self):
            self.query_one("#feedback-report").focus()

        def on_button_pressed(self, event):
            self.dismiss(event.button.id == "yes")

        def action_yes(self):
            self.dismiss(True)

        def action_no(self):
            self.dismiss(False)

    target = await app.ask(tui.Choose("Send feedback · about what", [
        ("grove", "grove", TARGETS["grove"] + ", public"), ("app", "The phone app", TARGETS["app"] + ", public")]))
    if not target:
        return
    kind = await app.ask(tui.Choose("Send feedback · a bug or an idea", [("bug", "A bug", ""), ("idea", "An idea", ""), ("none", "Neither", "")]))
    if not kind:
        return
    text = await app.ask(tui.Write("Send feedback · what", "The first line becomes the title.", skip="Cancel"))
    if not text:
        return
    pictures: list[str] = []
    while len(pictures) < MAX_PICTURES:
        path = await app.ask(tui.Ask(f"Send feedback · picture {len(pictures) + 1}", "A screenshot's path; empty when there are no more.",
                                        check=lambda v: "" if not v or Path(v.strip("'\"")).expanduser().is_file() else "no such file"))
        if path is None:
            return
        if not path:
            break
        pictures.append(path.strip("'\""))
    args = ["feedback", *([] if kind == "none" else [f"--{kind}"]), *(["--app"] if target == "app" else [])]
    for p in pictures:
        args.append(f"--screenshot={p}")

    async def run(extra: list[str], title: str):
        return await app.grove([*args, *extra, "--", text], title)

    code, out = await run(["--dry-run"], "grove feedback --dry-run")
    if code:
        app.notify(f"Not sent: {tui.last_line(out)}", severity="error", timeout=15)
        return
    if not await app.ask(Report(out.replace("\nDry run: nothing was sent.", "").rstrip())):
        return
    code, out = await run(["--yes"], "grove feedback")
    if code and pictures and TOO_OLD in out and await app.ask(tui.Confirm("Send only the text?", [TOO_OLD], yes="Send the text")):
        code, out = await run(["--yes", "--text-only"], "grove feedback --text-only")
    plain = out.replace("[", "(")  # gh's words are not the notice's markup
    if code:
        said = f"{'Maybe sent' if MAYBE in out else 'Not sent'}: {tui.last_line(plain)}"
        app.notify(said, severity="error", timeout=20)
    elif PARTIAL in out:  # the warning, then the URL
        app.notify(plain[plain.index(PARTIAL):].strip(), severity="warning", timeout=60)
    else:
        app.notify(tui.last_line(plain), timeout=20)
