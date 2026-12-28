"""grove schedule: grove runs work on a timer or an event.

A schedule is a trigger and what to do when it fires:

    trigger   (none: by hand, grove schedule run)
              --on pr-head                     a PR into main or edge of --repo (an autoReview repo) has a head not reviewed
                                               yet and its CI has finished (failed jobs then land in the review's Fix before merging)
              --cron '0 2 * * *'               a 5-field cron line (local time)
              --on review-requested            a PR asks the gh user's review (any repo cloned here, or --repo)
              --on issue-labeled:<label>       an open issue of --repo gets the label
              --on pr-checks-failed            one of the gh user's open PRs in --repo has failing checks
              --on console                     a log stream (--file, --device or --cmd) sends a phone notification when a
                                               --pattern matches or it falls silent (--silence): see "Console watchers"
    steps     --action quick|ticket|review|nudge    one step, or a recipe: --step quick --step wait-pr --step review ...

A step is `do` or `do=text`:

    quick[=prompt]    new-quick <repo> with the prompt (the task its agent is told)
    ticket[=prompt]   new-ticket <repo> <GH-n> (an issue-labeled run's issue, or --ticket KEY)
    review            new-review <repo> <pr> (the PR that fired it, or the one wait-pr found)
    review-bot        grove review <repo> <pr>: the bot's review of the PR's head. Shadow (printed, recorded, nothing posted)
                      until the repo's policy has autoReviewPost; then posted. Used with --on pr-head
    nudge[=message]   a reminder comment on the PR (grove nudge)
    wait-pr           wait until the change the run started has a PR
    ask=question      wait for the user's answer: grove schedule approve|deny <run>

Text may use {repo} {number} {title} {url} {author} {label} {key} {branch} {pr} {schedule} {run}.

Definitions live in the pack (schedules.json, shared by PR; --share) or locally
(schedules.local.json, which wins by name); pausing is local. A run is recorded in
~/.grove/schedule/runs.json (its start, each step and its result), so a restart
carries on where it stopped; `grove schedule tick --watch` (started by `add`) fires
what is due and advances the runs. A step that starts an agent waits for room on
this machine (grove load: maxAgents, minFreeMemory) instead of piling on.

Console watchers (opt-in: nothing reads a log until one is added). `--on console` takes no steps: each
`--pattern 'REGEX[=title]'` that matches a line of the stream is a notification (grove notify) with the last
`--lines` lines (default 20) as its body, cut to what a notification holds, and `--silence N` sends one when
nothing was written for N minutes. Secrets are redacted from the lines it sends: `--redact REGEX` (repeatable)
and, always, `password|token|secret|api key = value`. Read by `grove schedule tick --watch`, from now on:
a file is followed from its end, a device is opened read-only, a command's output (stdout and stderr) is read
and the command started again if it ends.
"""
from __future__ import annotations

import collections
import json
import os
import re
import select
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import grove_fs
except ImportError:  # an editable install made before grove_fs existed does not list it: load it from beside this file
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("grove_fs", Path(__file__).with_name("grove_fs.py"))
    grove_fs = _ilu.module_from_spec(_spec)
    sys.modules["grove_fs"] = grove_fs
    _spec.loader.exec_module(grove_fs)

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
START_STEPS = ("quick", "ticket", "review", "nudge", "review-bot")
STEP_KINDS = (*START_STEPS, "wait-pr", "ask")
ON_KINDS = ("review-requested", "issue-labeled", "pr-checks-failed", "pr-head", "console")
SEEN_KEEP = 500                                                    # heads the pr-head watcher remembers, at most
REVIEW_RETRY_LATER = 3600                                          # a review no agent could do, when none names a reset time
RETRY_AT = re.compile(r"\[retry-at:(\d{1,12}|later)\]$")           # the mark grove review ends such a failure with
REVIEW_WAIT_LIMIT = 86400                                          # a review-bot step that cannot see its PR that long fails
REVIEW_BASES = ("main", "edge")                                    # the branches whose PRs the review bot watches
FINAL = ("done", "failed", "declined")
KEEP_RUNS = 200
POLL = float(os.environ.get("GROVE_SCHEDULE_POLL") or 30.0)         # seconds between the watcher's looks
EVENT_POLL = float(os.environ.get("GROVE_SCHEDULE_EVENT_POLL") or 120.0)  # seconds between asking GitHub
CONSOLE_POLL = 5.0                                                 # seconds between the watcher's looks at a console, when one is watched
CONSOLE_SOURCES = ("file", "device", "cmd")
CONSOLE_LINES = 20                                                 # lines of context in a notification, by default
CONSOLE_COOLDOWN = 60.0                                            # seconds before one pattern notifies again
CONSOLE_PENDING = 2000                                            # lines waiting for a look, at most (a flood keeps the newest)
CONSOLE_KEEP = 200                                                 # lines remembered per console
BODY_MAX = 1000                                                    # what a notification body holds (grove_notify)
DEFAULT_REDACT = (r"(?i)([\"']?[\w.-]*(?:pass(?:word|wd)?|token|secret|api[_ -]?key)\w*[\"']?\s*[=:]\s*)"
                  r"(?:\"[^\"]*\"|'[^']*'|\S+)")                  # name = value, either one quoted, the value whole
WAIT_PR_LIMIT = 7 * 86400                                          # a wait-pr that long fails the run


class ScheduleError(Exception):
    """A message for the user; grove prints it and exits 1."""


# --- where things live ----------------------------------------------------------

def state_dir(g) -> Path:
    return g.STATE_DIR / "schedule"


def shared_path(g) -> Path:
    return g.PACK_DIR / "schedules.json"


def local_path(g) -> Path:
    return g.PACK_HOME / "schedules.local.json"


def _read(path: Path, default):
    try:
        return json.loads(grove_fs.read_text(path))
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        raise ScheduleError(f"{path} is unreadable: {e}")


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    grove_fs.replace(tmp, path)


def read_defs(path: Path) -> list[dict]:
    data = _read(path, {"schedules": []})
    items = data.get("schedules") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ScheduleError(f'{path}: expected {{"schedules": [...]}}.')
    for s in items:
        validate(s, str(path))
    return items


def all_defs(g) -> list[tuple[dict, str]]:
    """(schedule, "shared"|"local"): the pack's, then the local ones; a local one replaces a shared one of its name."""
    local = read_defs(local_path(g))
    names = {s["name"] for s in local}
    return [(s, "shared") for s in read_defs(shared_path(g)) if s["name"] not in names] + [(s, "local") for s in local]


def validate(s, where: str) -> None:
    def bad(why):
        raise ScheduleError(f"{where}: schedule {s.get('name', '?') if isinstance(s, dict) else s!r}: {why}")
    if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not NAME_RE.match(s["name"]):
        bad("a name of letters, digits, '.', '_' and '-' is needed")
    if s.get("cron") and s.get("on"):
        bad('"cron" and "on" together: choose one (neither: it runs by hand, grove schedule run)')
    if s.get("cron"):
        parse_cron(s["cron"])
    elif s.get("on") == "console":
        validate_console(s, bad)
    elif s.get("on"):
        kind, _, arg = str(s["on"]).partition(":")
        if kind not in ON_KINDS:
            bad(f'"on" is one of {", ".join(ON_KINDS)} (issue-labeled:<label>), not {s["on"]!r}')
        if kind == "issue-labeled" and not arg:
            bad('issue-labeled needs a label: "issue-labeled:<label>"')
        if kind != "review-requested" and not s.get("repo"):
            bad(f"{kind} needs a repo")
    steps = s.get("steps")
    if s.get("on") == "console":
        return
    if not isinstance(steps, list) or not steps:
        bad('"steps" is a list of steps')
    for st in steps:
        if not isinstance(st, dict) or st.get("do") not in STEP_KINDS:
            bad(f'a step is {{"do": one of {", ".join(STEP_KINDS)}}}, not {st!r}')
        if st["do"] == "ask" and not st.get("text"):
            bad("an ask step needs its question: ask=<question>")
    if any(st["do"] == "review-bot" for st in steps) and not s.get("repo"):
        bad("a review-bot step needs a repo")
    if any(st["do"] in ("quick", "ticket", "nudge") for st in steps) and not s.get("repo") and not (s.get("on") or "").startswith("review-requested"):
        bad("a step that starts work needs a repo")


def validate_console(s: dict, bad) -> None:
    c = s.get("console")
    if not isinstance(c, dict):
        bad('"console" is needed: a source (file, device or cmd), patterns and/or a silence')
    src = c.get("source")
    if not isinstance(src, dict) or len(src) != 1 or next(iter(src)) not in CONSOLE_SOURCES or not isinstance(next(iter(src.values())), str) \
            or not next(iter(src.values())).strip():
        bad(f"a console has one source: {', '.join('--' + k for k in CONSOLE_SOURCES)}")
    pats = c.get("patterns", [])
    if not isinstance(pats, list) or not all(isinstance(p, dict) and isinstance(p.get("match"), str) and p["match"] for p in pats):
        bad('"patterns" is a list of {"match": regex, "title": text}')
    for rx in [p["match"] for p in pats] + list(c.get("redact", [])):
        try:
            re.compile(rx)
        except (re.error, TypeError) as e:
            bad(f"{rx!r} is not a regular expression: {e}")
    silence = c.get("silence")
    if silence is not None and (isinstance(silence, bool) or not isinstance(silence, (int, float)) or silence <= 0):
        bad('"silence" is a number of minutes')
    lines = c.get("lines", CONSOLE_LINES)
    if isinstance(lines, bool) or not isinstance(lines, int) or not 1 <= lines <= CONSOLE_KEEP:
        bad(f'"lines" is 1 to {CONSOLE_KEEP}')
    if not pats and silence is None:
        bad("a console needs a --pattern or a --silence: otherwise it never says anything")


# --- cron -------------------------------------------------------------------------

FIELDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def parse_cron(text: str) -> list[tuple[set[int], bool]]:
    """Five fields (minute hour day-of-month month day-of-week): * , - / ; each (values, was "*")."""
    parts = str(text).split()
    if len(parts) != 5:
        raise ScheduleError(f"cron {text!r}: five fields (minute hour day month weekday).")
    out = []
    for part, (lo, hi) in zip(parts, FIELDS):
        vals: set[int] = set()
        for piece in part.split(","):
            m = re.fullmatch(r"(\*|\d+(?:-\d+)?)(?:/(\d+))?", piece)
            if not m:
                raise ScheduleError(f"cron {text!r}: cannot read {piece!r}.")
            rng, step = m.group(1), int(m.group(2) or 1)
            if step < 1:
                raise ScheduleError(f"cron {text!r}: a step of 0.")
            if rng == "*":
                a, b = lo, hi
            elif "-" in rng:
                a, b = (int(x) for x in rng.split("-"))
            else:
                a = int(rng)
                b = hi if m.group(2) else a
            if not (lo <= a <= b <= hi):
                raise ScheduleError(f"cron {text!r}: {piece!r} is out of range {lo}-{hi}.")
            vals.update(range(a, b + 1, step))
        out.append(({v % 7 for v in vals} if hi == 7 else vals, part.startswith("*")))
    return out


def cron_matches(fields, t: time.struct_time) -> bool:
    (mi, _), (h, _), (dom, dom_any), (mo, _), (dow, dow_any) = fields
    if t.tm_min not in mi or t.tm_hour not in h or t.tm_mon not in mo:
        return False
    d_ok, w_ok = t.tm_mday in dom, (t.tm_wday + 1) % 7 in dow  # tm_wday: Monday 0; cron: Sunday 0
    return (d_ok or w_ok) if not dom_any and not dow_any else (d_ok and w_ok)


def cron_due(text: str, since: float, now: float) -> bool:
    """Whether the cron line fired at some minute in (since, now]: the last 8 days at most, so a long-stopped
    watcher fires once when it is back, not once per missed night."""
    fields = parse_cron(text)
    first = int(since // 60 + 1) * 60
    first = max(first, int(now // 60 - 8 * 24 * 60) * 60)
    for ts in range(first, int(now // 60) * 60 + 1, 60):
        if cron_matches(fields, time.localtime(ts)):
            return True
    return False


# --- state: runs, what was seen, who is paused ----------------------------------------

def _newer(g, name: str, data=None) -> bool:
    """state_dir's file is a newer format than this grove writes (one line, once): read as empty, never rewritten."""
    return g.state_newer(state_dir(g) / name, data)


def runs_read(g) -> dict:
    data = _read(state_dir(g) / "runs.json", {})
    if _newer(g, "runs.json", data):
        return {"next": 1, "runs": []}
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        return {"next": 1, "runs": []}
    return data


def runs_write(g, data: dict) -> None:
    if _newer(g, "runs.json"):
        return
    finished = [r for r in data["runs"] if r["status"] in FINAL]
    for r in finished[:-KEEP_RUNS]:
        data["runs"].remove(r)
    _write(state_dir(g) / "runs.json", g.stamped(data))


def state_read(g) -> dict:
    data = _read(state_dir(g) / "state.json", {})
    if _newer(g, "state.json", data):
        data = {}
    for k, v in (("fired", {}), ("seen", {}), ("polled", {}), ("paused", []), ("errors", {})):
        if not isinstance(data.get(k), type(v)):
            data[k] = v
    return data


def state_write(g, data: dict) -> None:
    if _newer(g, "state.json"):
        return
    _write(state_dir(g) / "state.json", g.stamped(data))


class _Ctx(dict):
    def __missing__(self, key):
        return ""


def fill(text: str, ctx: dict) -> str:
    try:
        return str(text).format_map(_Ctx(ctx))
    except (ValueError, IndexError, AttributeError):
        return str(text)  # a stray brace in a prompt is the prompt's own


def pascal(name: str) -> str:
    return "".join(w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z0-9]+", name) if w) or "Run"


# --- firing -----------------------------------------------------------------------------

def start_run(g, s: dict, trigger: str, ctx: dict) -> dict:
    if _newer(g, "runs.json"):  # its record could not be saved, so no step would ever run
        raise ScheduleError(f"{state_dir(g) / 'runs.json'} was written by a newer grove: nothing was started, and the file is left as it is.")
    data = runs_read(g)
    run = {"id": data["next"], "schedule": s["name"], "at": int(time.time()), "trigger": trigger, "status": "running",
           "ctx": {**{k: v for k, v in ctx.items() if v not in (None, "")}, "repo": ctx.get("repo") or s.get("repo") or ""},
           "steps": [{**st, "status": "pending"} for st in s["steps"]], "result": ""}
    run["ctx"].update({"schedule": s["name"], "run": run["id"]})
    data["next"] += 1
    data["runs"].append(run)
    runs_write(g, data)
    return run


def room(g) -> tuple[bool, str]:
    """(room, why not) for a step that starts an agent. As grove's own start
    gate: with neither maxAgents nor minFreeMemory set there is room, measured
    or not; a load that cannot be measured (no psutil) is room too, and a
    malformed limit is a warning, ignored. A schedule never stalls on them."""
    try:
        if all(v is None for v in g.machine_limits(lenient=True).values()):
            return True, ""
        load = g.machine_load(lenient=True)
    except Exception:  # not measured: start, as grove does
        return True, ""
    return load["room"], load["why"]


def cli(g, argv: list[str]) -> tuple[int, str]:
    """grove <argv>, as its own process (what a start prints is its result)."""
    r = subprocess.run([sys.executable, g.__file__, *argv], stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=os.environ.copy())
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()


def last_line(text: str) -> str:
    lines = [re.sub(r"\x1b\[[0-9;]*m", "", l).strip() for l in text.splitlines() if l.strip()]
    return lines[-1] if lines else ""


def step_argv(run: dict, st: dict, g=None) -> list[str]:
    ctx, do = run["ctx"], st["do"]
    text = fill(st.get("text") or "", ctx)
    repo = st.get("repo") or ctx.get("repo")
    if not repo:
        raise ScheduleError("the step has no repo")
    if do == "quick":
        short = f"{pascal(run['schedule'])}-{run['id']}"
        ctx["branch"] = f"quick-{short}"
        return ["new-quick", repo, short, *(["--prompt", text] if text else [])]
    if do == "ticket":
        key = st.get("key") or ctx.get("key") or (f"GH-{ctx['number']}" if ctx.get("number") else "")
        if not key:
            raise ScheduleError("a ticket step needs an issue: issue-labeled runs have it; otherwise --ticket KEY")
        ctx["key"] = key
        return ["new-ticket", repo, key, *(["--prompt", text] if text else [])]
    number = ctx.get("pr") or ctx.get("number")
    if not number:
        raise ScheduleError(f"a {do} step needs a PR: a review-requested run has it, or wait-pr finds the run's own")
    if do == "review":
        return ["new-review", repo, str(number)]
    if do == "review-bot":
        entry = g.find_repo(repo)
        post = bool(entry and g.policy(entry).get("autoReviewPost"))  # read when it runs: turning posting on takes effect at once
        return ["review", repo, str(number), *(["--post"] if post else []), *(["--expect-head", ctx["sha"]] if ctx.get("sha") else []), *(["--again"] if ctx.get("again") else [])]
    return ["nudge", repo, str(number), "--message", text or "Friendly reminder: this PR is waiting for a review."]


def bot_head(g, ctx: dict) -> tuple[str, str]:
    """Before a queued review starts: ("ok" | "stale" | "wait", why). The head the run was queued for must still be the PR's
    head (a push since gets its own run) and its CI finished (a rerun, or a lookup that failed, waits)."""
    repo = ctx.get("repo") or ""
    slug = g.pr_slug(repo) if repo else ""
    if not slug:
        return "wait", "waiting: the PR's repo is not known on GitHub here"
    pr, why = g.gh_json(["pr", "view", str(ctx["number"]), "-R", slug, "--json", "headRefOid,state,statusCheckRollup"])
    if not isinstance(pr, dict):
        return "wait", f"waiting: cannot read PR #{ctx['number']} ({why})"
    if pr.get("state") not in (None, "OPEN"):
        return "stale", f"PR #{ctx['number']} is {str(pr['state']).lower()}"
    if pr.get("headRefOid") and pr["headRefOid"] != ctx["sha"]:
        return "stale", f"PR #{ctx['number']} has a newer head ({pr['headRefOid'][:8]}): it is reviewed on its own run, after its CI"
    g.mark_not_run(slug, pr.get("statusCheckRollup"))
    if g.pr_checks(pr)[2]:
        return "wait", f"waiting for CI on {ctx['sha'][:8]}"
    return "ok", ""


def verdict_line(out: str) -> str:
    """The review's "grove review: ..." line, for the run's record (a shadow review posts nothing, so this is where it is kept)."""
    for l in out.splitlines():
        l = re.sub(r"\x1b\[[0-9;]*m", "", l).strip()
        if l.startswith("**grove review:"):
            return l.replace("**", "")[:120]
    return ""


def advance(g, run: dict, now: float) -> bool:
    """Take a run as far as it goes now: True when anything changed."""
    changed = False
    for st in run["steps"]:
        if st["status"] in ("done", "skipped"):
            continue
        do = st["do"]
        if st["status"] == "running":  # a restart in the middle of a start: it may or may not have happened
            st.update(status="failed", result="interrupted by a restart: look, then run the schedule again if it did not start")
            run.update(status="failed", result=f"{do}: {st['result']}")
            return True
        if do in START_STEPS:
            if do != "nudge":
                ok_, why = room(g)
                if not ok_:
                    if run.get("note") != f"waiting for room: {why}":
                        run["note"], changed = f"waiting for room: {why}", True
                    return changed
            if do == "review-bot" and st.get("after"):  # waiting out a usage limit
                if now < st["after"]:
                    return changed
                if newer_review(g, run):
                    st.update(status="skipped", result="a later run reviews this head")
                    run.pop("note", None)
                    changed = True
                    continue
            if do == "review-bot" and run["ctx"].get("sha"):
                verdict, why = bot_head(g, run["ctx"])
                if verdict == "stale":  # pushed since: that head fires its own run once its CI is done
                    st.update(status="skipped", result=why)
                    run.pop("note", None)
                    changed = True
                    continue
                if verdict == "wait":
                    if "at" not in st:
                        st["at"] = int(now)
                    if now - st["at"] > REVIEW_WAIT_LIMIT:
                        st.update(status="failed", result=f"{why} for a day")
                        run.update(status="failed", result=f"{do}: {st['result']}")
                        return True
                    fresh = run.get("note") != why
                    st["status"], run["note"] = "waiting", why
                    return changed or fresh
            try:
                argv = step_argv(run, st, g)
            except ScheduleError as e:
                st.update(status="failed", result=str(e))
                run.update(status="failed", result=f"{do}: {e}")
                return True
            st.update(status="running", at=int(now))
            persist(g, run)
            code, out = cli(g, argv)
            queued = "queued as #" in out
            seen = verdict_line(out) if do == "review-bot" and code == 0 else ""
            st.update(status="done" if code == 0 else "failed",
                      result=("queued: " if queued else "") + (seen + "; " if seen else "") + last_line(out)[:300])
            run.pop("note", None)
            mark = RETRY_AT.search(last_line(out)) if do == "review-bot" and code else None
            if mark and not st.get("after"):  # once per head; a newer head is its own run, and this one is then stale
                after = now + REVIEW_RETRY_LATER if mark[1] == "later" else max(int(mark[1]), now) + 60
                st.pop("at", None)
                st.update(status="waiting", after=int(after))
                run["note"] = f"waiting: no review agent can work, tried again {time.strftime('%Y-%m-%d %H:%M', time.localtime(after))}"
                return True
            if code:
                run.update(status="failed", result=f"{do}: {st['result']}")
                return True
            changed = True
            continue
        if do == "wait-pr":
            if "at" not in st:
                st["at"], changed = int(now), True
            found = find_pr(g, run["ctx"])
            if found:
                run["ctx"].update(pr=found["number"], url=found["url"])
                st.update(status="done", result=f"PR #{found['number']}")
                changed = True
                continue
            if now - st["at"] > WAIT_PR_LIMIT:
                st.update(status="failed", result="no PR after 7 days")
                run.update(status="failed", result="wait-pr: no PR after 7 days")
                return True
            st["status"], run["note"] = "waiting", "waiting for the change's PR"
            return True if changed else False
        if do == "ask":
            if st["status"] != "waiting":
                st.update(status="waiting", at=int(now), question=fill(st["text"], run["ctx"]))
                run.update(status="waiting", note=f"asks: {st['question']}")
                return True
            return changed  # waits for approve / deny
    if all(st["status"] in ("done", "skipped") for st in run["steps"]):
        run.update(status="done", result=next((st["result"] for st in reversed(run["steps"]) if st.get("result")), "done"))
        run.pop("note", None)
        return True
    return changed


def newer_review(g, run: dict) -> bool:
    """A later run of the review bot for the same PR head (the full-review label, checks passing): it does the review."""
    key = [run["ctx"].get(k) for k in ("repo", "number", "sha")]
    return any(r["id"] > run["id"] and [r.get("ctx", {}).get(k) for k in ("repo", "number", "sha")] == key
               and any(x["do"] == "review-bot" for x in r.get("steps", [])) and r.get("status") != "failed"
               for r in runs_read(g)["runs"])


def persist(g, run: dict) -> None:
    data = runs_read(g)
    data["runs"] = [run if r["id"] == run["id"] else r for r in data["runs"]]
    runs_write(g, data)


def find_pr(g, ctx: dict) -> dict | None:
    repo = ctx.get("repo") or ""
    slug = g.pr_slug(repo) if repo else ""
    if not slug:
        return None
    args = ["pr", "list", "-R", slug, "--state", "all", "--limit", "5", "--json", "number,url,state"]
    args += ["--head", ctx["branch"]] if ctx.get("branch") else ["--search", f"{ctx.get('key', '')} in:title"] if ctx.get("key") else []
    if len(args) == 10:
        return None
    found, _ = g.gh_json(args)
    return found[0] if isinstance(found, list) and found else None


# --- events ------------------------------------------------------------------------------

def local_repos(g) -> dict[str, str]:
    """<owner>/<name> (lower case) -> the repo's folder name, for each repo cloned here."""
    out = {}
    for name in g.board_repos(None):
        slug = g.repo_slug(name)
        if slug:
            out[slug.lower()] = name
    return out


def events(g, s: dict, state: dict, shared: dict) -> list[tuple[str, dict]]:
    """(trigger text, ctx) for each event of an "on" schedule that is new since the last look. The first look
    only records what is there: turning a schedule on acts on what arrives from then on."""
    kind, _, arg = s["on"].partition(":")
    name = s["name"]
    if kind == "review-requested":
        if "review" not in shared:
            shared["review"] = g.review_requests()
        found, why = shared["review"]
        if why and not found:
            state["errors"][name] = why
            return []
        cloned = local_repos(g)
        cur = {p["url"]: p for p in found if not p.get("isDraft") and p["repo"].lower() in cloned
               and (not s.get("repo") or cloned[p["repo"].lower()] == s["repo"])}
        items = {u: ({"repo": cloned[p["repo"].lower()], "number": p["number"], "title": p["title"], "url": u,
                      "author": p["author"]}, f"review of {p['repo']}#{p['number']} requested") for u, p in cur.items()}
    else:
        slug = g.repo_slug(s["repo"]) if kind == "issue-labeled" else g.pr_slug(s["repo"])
        if not slug:
            state["errors"][name] = f"{s['repo']} is not a GitHub repo known here"
            return []
        if kind == "issue-labeled":
            found, why = g.gh_json(["issue", "list", "-R", slug, "--label", arg, "--state", "open", "--limit", "100",
                                    "--json", "number,title,url"])
            rows = {str(i["number"]): ({"repo": s["repo"], "number": i["number"], "title": i["title"], "url": i["url"],
                                        "label": arg, "key": f"GH-{i['number']}"}, f"issue #{i['number']} labeled {arg}")
                    for i in found or []}
        elif kind == "pr-head":
            entry = g.find_repo(s["repo"])
            if not (entry and g.policy(entry)["autoReview"]):
                state["errors"][name] = f"{s['repo']} has no autoReview in its policy (grove policy {s['repo']} --set autoReview=true)"
                return []
            found, why = g.gh_json(["pr", "list", "-R", slug, "--state", "open", "--limit", "100", "--json",
                                    "number,title,url,headRefOid,baseRefName,isDraft,author,labels,statusCheckRollup"])
            # One row per head, once its CI has finished: a push comes back as a new key, a rerun of the same head does not.
            # Adding full-review queues a skipped/already-seen head once (`<n>@<sha>:full`); removing it does not re-queue.
            # Protect both `<n>@<sha>` and `<n>@<sha>:full` from trimming while the head remains open.
            rows = {}
            record_keys: set[str] = set()
            protect_keys: set[str] = set()
            for p in found or []:
                g.mark_not_run(slug, p.get("statusCheckRollup"))  # a job no runner picked up is pending, so the head is queued once it has run
                if p.get("number") is not None and p.get("headRefOid"):
                    open_head = f"{p['number']}@{p['headRefOid']}"
                    protect_keys.add(open_head)
                    protect_keys.add(f"{open_head}:full")
                if p.get("baseRefName") not in REVIEW_BASES or p.get("isDraft") or g.pr_checks(p)[2] != 0:
                    continue
                head_key = f"{p['number']}@{p['headRefOid']}"
                full = any((l.get("name") if isinstance(l, dict) else l) == "full-review" for l in (p.get("labels") or ()))
                key = f"{head_key}:full" if full else head_key
                record_keys.add(head_key)
                if full:
                    record_keys.add(key)
                why_text = (f"full-review requested for {p['headRefOid'][:8]} on PR #{p['number']}" if full
                            else f"new head {p['headRefOid'][:8]} on PR #{p['number']}")
                rows[key] = ({"repo": s["repo"], "number": p["number"], "title": p["title"],
                              "url": p["url"], "sha": p["headRefOid"],
                              "author": (p.get("author") or {}).get("login", "")}, why_text)
                # A head seen with failing checks gets one more review (`--again`) once every check has passed on it: a real review decides.
                red, settle = f"{head_key}:red", f"{head_key}:settle"
                protect_keys.update((red, settle))
                if g.pr_checks(p)[1]:
                    record_keys.add(red)
                elif red in (state["seen"].get(name) or ()) and g.pr_checks(p)[0]:
                    record_keys.add(settle)
                    rows[settle] = ({**rows[key][0], "again": True}, f"checks passed on {p['headRefOid'][:8]}, PR #{p['number']}")
        else:
            found, why = g.gh_json(["pr", "list", "-R", slug, "--author", "@me", "--state", "open", "--limit", "50", "--json",
                                    "number,title,url,headRefOid,statusCheckRollup"])
            rows = {f"{p['number']}@{p['headRefOid']}": ({"repo": s["repo"], "number": p["number"], "title": p["title"],
                                                         "url": p["url"]}, f"checks failing on PR #{p['number']}")
                    for p in found or [] if g.pr_checks(p)[1] > 0}
        if found is None:
            state["errors"][name] = why
            return []
        items = rows
    state["errors"].pop(name, None)
    seen = state["seen"].get(name)
    if kind == "pr-head":
        if seen is None:
            state["seen"][name] = sorted(record_keys)
            return []
        # A head stays seen: its checks rerunning (pending, then done) is not a new head. Oldest first, new ones last; past the
        # limit the oldest go, and never a key that is open now (it would be reviewed again).
        order = [*seen, *sorted(k for k in record_keys if k not in seen)]
        drop = len(order) - SEEN_KEEP
        keep = []
        for k in order:
            if drop > 0 and k not in protect_keys:
                drop -= 1
                continue
            keep.append(k)
        state["seen"][name] = keep
        return [(items[k][1], items[k][0]) for k in sorted(items) if k not in seen]
    state["seen"][name] = sorted(items)
    if seen is None:
        return []
    return [(items[k][1], items[k][0]) for k in sorted(items) if k not in seen]


def tick(g, now: float | None = None, force_events: bool = False) -> list[str]:
    """One look: fire what is due, advance the runs. The lines that say what happened."""
    now = time.time() if now is None else now
    out: list[str] = []
    if _newer(g, "runs.json"):
        return [f"{state_dir(g) / 'runs.json'} was written by a newer grove: nothing fired."]
    state = state_read(g)
    shared: dict = {}
    for s, _ in all_defs(g):
        name = s["name"]
        if name in state["paused"]:
            continue
        if s.get("cron"):
            last = state["fired"].setdefault(name, now)  # armed now: no catch-up for the time before
            if cron_due(s["cron"], last, now):
                state["fired"][name] = now
                state_write(g, state)
                run = start_run(g, s, f"cron {s['cron']}", {})
                out.append(f"{name}: fired (run #{run['id']})")
        elif s.get("on") and s["on"] != "console" and (force_events or now - state["polled"].get(name, 0) >= EVENT_POLL):
            state["polled"][name] = now
            for trigger, ctx in events(g, s, state, shared):
                run = start_run(g, s, trigger, ctx)
                out.append(f"{name}: {trigger} (run #{run['id']})")
            state_write(g, state)
    state_write(g, state)
    data = runs_read(g)
    for run in data["runs"]:
        if run["status"] in ("running", "waiting") and advance(g, run, now):
            persist(g, run)
            out.append(f"run #{run['id']} ({run['schedule']}): {run['status']}" + (f", {run['result']}" if run.get("result") else ""))
    return out


# --- console watchers ----------------------------------------------------------------------

class Console:
    """One log stream, read by a background thread. The stream is opened here, before the thread starts, so
    "from now on" means from the moment of the watcher's look, and a source that cannot be opened is `error`."""

    def __init__(self, source: dict, last: float | None = None):
        self.kind, self.target = next(iter(source.items()))
        self.fresh: collections.deque = collections.deque(maxlen=CONSOLE_PENDING)  # lines not looked at yet (the oldest go first)
        self.history: collections.deque = collections.deque(maxlen=CONSOLE_KEEP)   # lines already looked at
        self.count = 0                      # lines read, in all
        self.last = time.time() if last is None else last   # when bytes last came (or it started)
        self.error = ""
        self.proc = None
        self.fd = None
        self.pos, self.ident = 0, (0, 0)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        try:
            self._open()
        except (OSError, ValueError) as e:
            self.error = f"{self.target}: {getattr(e, 'strerror', None) or e}"
            return
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def _open(self) -> None:
        if self.kind == "file":
            st = os.stat(self.target)                   # not held open: Windows would not let a logger rotate a file we hold
            self.pos, self.ident = st.st_size, (st.st_ino, st.st_dev)
        elif self.kind == "device":
            self.fd = os.open(self.target, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0) | getattr(os, "O_BINARY", 0))
        else:
            argv = self.target if os.name == "nt" else shlex.split(self.target)  # Windows takes the command line as written
            self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.fd = self.proc.stdout.fileno()

    def _add(self, raw: bytes) -> None:
        with self.lock:
            self.fresh.append(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
            self.count += 1

    def _read(self):
        """Bytes, b"" at the end of a command's output, None when there is nothing yet (a file, a device)."""
        if self.kind == "cmd":
            return os.read(self.fd, 4096)
        if self.kind == "device" and os.name != "nt":
            if not select.select([self.fd], [], [], 0.2)[0]:
                return None
            try:
                return os.read(self.fd, 4096) or None   # a serial line has no end
            except BlockingIOError:
                return None
        if self.kind == "device":
            return os.read(self.fd, 4096) or None       # Windows: blocks; a serial line has no end
        try:
            st = os.stat(self.target)
            if st.st_ino and (st.st_ino, st.st_dev) != self.ident:
                self.ident, self.pos = (st.st_ino, st.st_dev), 0   # a new file at the path (rotated in): all of it is new
            elif st.st_size < self.pos:
                self.pos = 0                            # truncated
            if st.st_size > self.pos:
                with open(self.target, "rb") as f:
                    f.seek(self.pos)
                    chunk = f.read(4096)
                self.pos += len(chunk)
                return chunk or None
        except OSError:
            pass                                        # gone for a moment: the new one is not there yet
        self.stop.wait(0.2)
        return None

    def _run(self) -> None:
        buf = b""
        try:
            while not self.stop.is_set():
                chunk = self._read()
                if chunk == b"":
                    break
                if chunk is None:
                    continue
                self.last = time.time()                  # progress without a newline is output too
                *done, buf = (buf + chunk).split(b"\n")
                for raw in done:
                    self._add(raw)
                buf = buf[-65536:]
            if buf and not self.stop.is_set():
                self._add(buf)
            if not self.stop.is_set():
                self.error = f"the command ended ({self.proc.wait()})" if self.proc else "the device closed"
        except (OSError, ValueError) as e:
            if not self.stop.is_set():
                self.error = f"{self.target}: {getattr(e, 'strerror', None) or e}"
        finally:
            try:
                if self.proc is None and self.fd is not None:
                    os.close(self.fd)
            except OSError:
                pass

    def close(self) -> None:
        """Stop reading, and wait for the reader to let go: a replacement must not share the stream."""
        self.stop.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        if self.thread:
            self.thread.join(2)

    def take(self) -> tuple[list[str], list[str]]:
        """(the lines read before this look, the lines new since the last one)."""
        with self.lock:
            fresh, self.fresh = list(self.fresh), collections.deque(maxlen=CONSOLE_PENDING)
            before = list(self.history)
            self.history.extend(fresh)
            return before, fresh


def redact(text: str, extra: list[str]) -> str:
    text = re.sub(DEFAULT_REDACT, lambda m: f"{m.group(1)}[redacted]", text)
    for rx in extra:
        text = re.sub(rx, "[redacted]", text)
    return text


def console_body(lines: list[str], cfg: dict) -> str:
    """The last lines, redacted, and cut from the front to what a notification holds."""
    out = [redact(l, cfg.get("redact", [])) for l in lines[-cfg.get("lines", CONSOLE_LINES):]]
    body = "\n".join(out).strip()
    return body if len(body) <= BODY_MAX else "…" + body[-(BODY_MAX - 1):]


def console_notify(title: str, body: str) -> str:
    """Send it; an error line, or "" when sent. A watcher never stops for a missing bridge."""
    import grove_notify
    try:
        grove_notify.send(grove_notify.build_message(title, body, "high"))
        return ""
    except Exception as e:  # noqa: BLE001 - not sent: said in the log, the watcher goes on
        return str(e)[:200]


def console_look(g, s: dict, c: Console, st: dict, now: float) -> list[str]:
    """Look at what a console wrote since last time: the lines that say what happened."""
    cfg, name, out = s["console"], s["name"], []
    before, fresh = c.take()
    pats = [(re.compile(p["match"]), p.get("title") or f"{name}: {p['match']}"[:120]) for p in cfg.get("patterns", [])]
    seen = before + fresh
    for i, line in enumerate(fresh):
        for rx, title in pats:
            if rx.search(line) and now - st["fired"].get(rx.pattern, 0) >= CONSOLE_COOLDOWN:
                st["fired"][rx.pattern] = now
                err = console_notify(title, console_body(seen[:len(before) + i + 1], cfg))  # the context ends at the matching line
                out.append(f"{name}: {title}" + (f" (not sent: {err})" if err else ""))
    silence = cfg.get("silence")
    if silence and c.last > st.get("last", 0):
        st["last"], st["quiet"] = c.last, False
    elif silence and not st.get("quiet") and now - c.last >= silence * 60:
        st["quiet"] = True                              # once, until output comes again
        err = console_notify(f"{name}: no output for {silence:g} min", console_body(seen, cfg))
        out.append(f"{name}: silent for {silence:g} min" + (f" (not sent: {err})" if err else ""))
    return out


def console_tick(g, consoles: dict, marks: dict, now: float | None = None) -> list[str]:
    """One look at every console schedule (the watcher's): readers started, restarted or stopped to match the definitions."""
    now = time.time() if now is None else now
    state, out = state_read(g), []
    wanted = {s["name"]: s for s, _ in all_defs(g) if s.get("on") == "console" and s["name"] not in state["paused"]}
    for name in [n for n in consoles if n not in wanted or consoles[n][1] != wanted[n]]:
        consoles.pop(name)[0].close()                  # removed, paused or changed
        marks.pop(name, None)
    for name, s in wanted.items():
        if name not in consoles:
            consoles[name] = (Console(s["console"]["source"]), s)
            marks[name] = {"fired": {}, "quiet": False}
        c, _ = consoles[name]
        ended = not c.alive()                          # asked first: what it wrote before ending is still looked at below
        out += console_look(g, s, c, marks[name], now)
        if ended:                              # a command that ended, a device that closed, a file not there yet: again
            c.close()
            c = Console(s["console"]["source"], last=c.last)  # (what it wrote was looked at above; its silence counts on)
            consoles[name] = (c, s)
        if c.error != state["errors"].get(name, ""):
            state["errors"][name] = c.error
            if not c.error:
                state["errors"].pop(name)
            state_write(g, state)
    return out


# --- the watcher ----------------------------------------------------------------------------

def pid_alive(g, path: Path) -> bool:
    if g.psutil is None:  # no psutil: not known to run (the except below would need g.psutil.Error)
        return False
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
        return g.psutil.pid_exists(pid) and g.psutil.Process(pid).status() != g.psutil.STATUS_ZOMBIE
    except (OSError, ValueError, AttributeError, g.psutil.Error):
        return False


def ensure_runner(g) -> None:
    """Start `grove schedule tick --watch` in the background unless one runs."""
    pidfile = state_dir(g) / "runner.pid"
    if os.environ.get("GROVE_SCHEDULE_NO_RUNNER") or pid_alive(g, pidfile):
        return
    log = g.STATE_DIR / "logs" / "schedule.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    g.rotate_log(log)
    with g.open_log_append(log) as out:
        kw = dict(stdin=subprocess.DEVNULL, stdout=out, stderr=out, close_fds=True, start_new_session=True)
        try:
            p = subprocess.Popen([sys.executable, g.__file__, "schedule", "tick", "--watch"], creationflags=g.DETACH | g.BREAKAWAY, **kw)
        except OSError:
            p = subprocess.Popen([sys.executable, g.__file__, "schedule", "tick", "--watch"], creationflags=g.DETACH, **kw)
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(str(p.pid), encoding="utf-8")
    g.dim(f"  schedule runner pid {p.pid}, log {log}")


def watch(g) -> None:
    pidfile = state_dir(g) / "runner.pid"
    pidfile.parent.mkdir(parents=True, exist_ok=True)
    pidfile.write_text(str(os.getpid()), encoding="utf-8")
    consoles: dict = {}
    marks: dict = {}
    last_tick = 0.0
    while True:
        g.rotate_log(g.STATE_DIR / "logs" / "schedule.log")
        try:
            if time.time() - last_tick >= POLL:
                last_tick = time.time()
                for line in tick(g):
                    print(time.strftime("%Y-%m-%d %H:%M:%S"), line, flush=True)
            for line in console_tick(g, consoles, marks):
                print(time.strftime("%Y-%m-%d %H:%M:%S"), line, flush=True)
        except ScheduleError as e:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), f"error: {e}", flush=True)
        if not all_defs(g):
            return
        time.sleep(CONSOLE_POLL if consoles else POLL)


# --- the command ----------------------------------------------------------------------------

def parse_step(text: str) -> dict:
    do, eq, body = text.partition("=")
    do = do.strip()
    if do not in STEP_KINDS:
        raise ScheduleError(f"a step is one of {', '.join(STEP_KINDS)} (or do=text), not {text!r}")
    return {"do": do, **({"text": body.strip()} if eq and body.strip() else {})}


def split_title(text: str) -> tuple[str, str]:
    """'REGEX=title' at the first "=" that is not escaped or inside a [character class]."""
    depth, i = 0, 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 1
        elif ch == "[":
            depth += 1
        elif ch == "]" and depth:
            depth -= 1
        elif ch == "=" and not depth:
            return text[:i], text[i + 1:].strip()
        i += 1
    return text, ""


def console_def(a) -> dict:
    """The "console" of a schedule from add's flags."""
    given = [(k, v) for k, v in (("file", a.file), ("device", a.device), ("cmd", a.cmd)) if v]
    if len(given) != 1:
        raise ScheduleError("--on console needs one source: --file <path>, --device <path> or --cmd <command>.")
    c: dict = {"source": dict(given)}
    pats = []
    for text in a.pattern or []:
        match, title = split_title(text)
        pats.append({"match": match, **({"title": title} if title else {})})
    if pats:
        c["patterns"] = pats
    if a.silence is not None:
        c["silence"] = a.silence
    if a.redact:
        c["redact"] = list(a.redact)
    if a.lines is not None:
        c["lines"] = a.lines
    return c


def last_run(runs: list[dict], name: str) -> dict | None:
    return next((r for r in reversed(runs) if r["schedule"] == name), None)


def ago(ts: float) -> str:
    d = max(0, int(time.time() - ts))
    return f"{d}s ago" if d < 120 else f"{d // 60} min ago" if d < 7200 else f"{d // 3600} h ago" if d < 172800 else f"{d // 86400} d ago"


def describe(run: dict | None) -> str:
    if not run:
        return "never"
    tail = run.get("result") or run.get("note") or ""
    return f"#{run['id']} {run['status']} {ago(run['at'])}" + (f": {tail}" if tail else "")


def approvals(runs: list[dict]) -> list[dict]:
    return [{"run": r["id"], "schedule": r["schedule"], "question": st.get("question") or st.get("text", ""), "since": st.get("at", r["at"]),
             "repo": r["ctx"].get("repo", ""), "url": r["ctx"].get("url", "")}
            for r in runs if r["status"] == "waiting" for st in r["steps"] if st["do"] == "ask" and st["status"] == "waiting"]


def main(g, a) -> None:
    try:
        run_action(g, a)
    except ScheduleError as e:
        raise g.Fail(str(e))


def find_def(g, name: str) -> tuple[dict, str]:
    for s, where in all_defs(g):
        if s["name"] == name:
            return s, where
    raise ScheduleError(f'No schedule is called "{name}" (grove schedule list).')


def run_action(g, a) -> None:
    action = a.action or "list"
    if action == "add":
        if not a.name:
            raise ScheduleError("grove schedule add <name> --cron '...' | --on <event> --action <what> [--repo R] [--prompt T]")
        steps = [parse_step(x) for x in (a.step or [])]
        if a.action_kind:
            steps.insert(0, {"do": a.action_kind, **({"text": a.prompt} if a.prompt else {})})
        elif a.prompt and steps and "text" not in steps[0]:
            steps[0]["text"] = a.prompt
        if a.ticket:
            for st in steps:
                if st["do"] == "ticket":
                    st["key"] = a.ticket
        s = {"name": a.name, **({"repo": a.repo} if a.repo else {}), **({"cron": a.cron} if a.cron else {}),
             **({"on": a.on} if a.on else {}), "steps": steps}
        if a.on == "console":
            s["console"] = console_def(a)
        validate(s, "new schedule")
        if a.repo and not g.find_repo(a.repo):
            raise ScheduleError(f"{a.repo} is not a repo here (grove add-repo).")
        path = shared_path(g) if a.share else local_path(g)
        items = read_defs(path)
        if any(x["name"] == a.name for x in items) or any(x["name"] == a.name for x, _ in all_defs(g)):
            raise ScheduleError(f'A schedule called "{a.name}" exists: grove schedule remove {a.name} first.')
        items.append(s)
        _write(path, {"schedules": items})
        state = state_read(g)
        state["fired"][a.name] = time.time()  # a cron counts from now
        state_write(g, state)
        g.ok(f'Schedule "{a.name}" added to {path.name}' + (" (commit it by PR: it is the pack's)" if a.share else "") + ".")
        ensure_runner(g)
    elif action == "list":
        state, data = state_read(g), runs_read(g)
        rows = []
        for s, where in all_defs(g):
            run = last_run(data["runs"], s["name"])
            rows.append({"name": s["name"], "repo": s.get("repo", ""), "trigger": f"cron {s['cron']}" if s.get("cron") else f"on {s['on']}" if s.get("on") else "by hand",
                         "steps": [st["do"] + (f"={st['text']}" if st.get("text") else "") for st in s.get("steps", [])] or (["notify"] if s.get("on") == "console" else []), "defined": where,
                         "paused": s["name"] in state["paused"], "lastRun": run, "error": state["errors"].get(s["name"], ""),
                         "running": sum(1 for r in data["runs"] if r["schedule"] == s["name"] and r["status"] not in FINAL)})
        if a.json:
            print(json.dumps({"version": 1, "schedules": rows, "approvals": approvals(data["runs"]),
                              "runner": pid_alive(g, state_dir(g) / "runner.pid")}))
            return
        if not rows:
            print("No schedules (grove schedule add).")
            return
        g.table(["NAME", "TRIGGER", "DOES", "STATE", "LAST RUN"],
                [[r["name"], r["trigger"], " > ".join(r["steps"])[:50], "paused" if r["paused"] else r["defined"],
                  describe(r["lastRun"]) + (f"   (looking failed: {r['error']})" if r["error"] else "")] for r in rows])
        for ap in approvals(data["runs"]):
            g.note(f"Waiting for you: run #{ap['run']} ({ap['schedule']}) asks: {ap['question']}  (grove schedule approve|deny {ap['run']})")
        if not pid_alive(g, state_dir(g) / "runner.pid"):
            g.dim("No runner: grove schedule tick --watch fires them on their own.")
    elif action in ("pause", "resume"):
        s, _ = find_def(g, a.name or "")
        state = state_read(g)
        state["paused"] = sorted({*state["paused"], s["name"]} if action == "pause" else set(state["paused"]) - {s["name"]})
        if action == "resume" and s.get("cron"):
            state["fired"][s["name"]] = time.time()  # no catch-up for the pause
        state_write(g, state)
        g.ok(f'"{s["name"]}" is {"paused" if action == "pause" else "on again"}.')
        if action == "resume":
            ensure_runner(g)
    elif action == "remove":
        s, where = find_def(g, a.name or "")
        for path in (local_path(g), shared_path(g)):
            items = read_defs(path)
            if any(x["name"] == s["name"] for x in items):
                if path == shared_path(g) and not a.share:
                    raise ScheduleError(f'"{s["name"]}" is the pack\'s (schedules.json): remove it with --share, and commit that by PR.')
                _write(path, {"schedules": [x for x in items if x["name"] != s["name"]]})
        state = state_read(g)
        for k in ("fired", "seen", "polled", "errors"):
            state[k].pop(s["name"], None)
        state["paused"] = [x for x in state["paused"] if x != s["name"]]
        state_write(g, state)
        g.ok(f'Schedule "{s["name"]}" removed.')
    elif action == "run":
        s, _ = find_def(g, a.name or "")
        if s.get("on") == "console":
            raise ScheduleError("a console watcher is not run: grove schedule tick --watch reads it.")
        ctx = {k: v for k, v in (("repo", a.repo), ("number", a.number), ("key", a.ticket)) if v}
        if s.get("on") and not ctx.get("number") and s["on"].startswith("review"):
            raise ScheduleError("a review-requested schedule run by hand needs the PR: --repo R --number N")
        run = start_run(g, s, "by hand", ctx)
        g.ok(f'"{s["name"]}" fired by hand: run #{run["id"]}.')
        for line in tick(g):
            print(f"  {line}")
        ensure_runner(g)
    elif action == "runs":
        data = runs_read(g)
        runs = [r for r in data["runs"] if not a.name or r["schedule"] == a.name]
        if a.json:
            print(json.dumps({"version": 1, "runs": runs, "approvals": approvals(runs)}))
            return
        if not runs:
            print("No runs yet.")
            return
        g.table(["RUN", "SCHEDULE", "WHEN", "STATUS", "STEPS"],
                [[f"#{r['id']}", r["schedule"], ago(r["at"]), r["status"] + (f" ({r['note']})" if r.get("note") else ""),
                  "; ".join(f"{st['do']}: {st['status']}" + (f" ({st['result']})" if st.get("result") else "") for st in r["steps"])]
                 for r in runs[-30:]])
    elif action in ("approve", "deny"):
        try:
            rid = int(str(a.name or "").lstrip("#"))
        except ValueError:
            raise ScheduleError(f"grove schedule {action} <run>: the run's number (grove schedule runs).")
        data = runs_read(g)
        run = next((r for r in data["runs"] if r["id"] == rid), None)
        st = next((x for x in (run or {"steps": []})["steps"] if x["do"] == "ask" and x["status"] == "waiting"), None)
        if not run or not st:
            raise ScheduleError(f"Run #{rid} is not waiting for an answer.")
        if action == "approve":
            st.update(status="done", result="approved")
            run.update(status="running")
            run.pop("note", None)
        else:
            st.update(status="failed", result="declined")
            run.update(status="declined", result=f"declined: {st.get('question', '')}")
            run.pop("note", None)
        persist(g, run)
        g.ok(f"Run #{rid} {'approved' if action == 'approve' else 'declined'}.")
        if action == "approve":
            for line in tick(g):
                print(f"  {line}")
    elif action == "tick":
        if a.watch:
            watch(g)
        else:
            lines = tick(g, force_events=True)
            for line in lines:
                print(line)
            if not lines:
                g.dim("Nothing due.")
    else:
        raise ScheduleError("grove schedule [list | add | run | pause | resume | remove | runs | approve | deny | tick]")
