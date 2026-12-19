"""grove release: cut a release of any repo grove manages, driven by the repo's `release` policy.

    grove release [<repo>] [<version>|patch|minor|major] [--dry-run] [--hold <PR#,...>] [--restart]
                  [--merge [--admin] [--allow-untested]]

1. Plan     the last release tag, the PRs merged since (title, labels, linked issue), the next version
            (+0.0.1 unless minor, major or a version is asked for).
2. Prepare  a branch of its own: the version set in every version file, the repo's `prepare`
            commands, release notes written from the PRs.
3. Release PR  into the stable branch; its body is the notes plus a test list, a box per PR.
Without --merge that is all it does. With --merge it goes on:

4. Merge    asks first: a paired phone's approval (grove approve) naming repo, PR, base and head commit, or,
            with no bridge to ask, a yes at a terminal (which cannot tell a person from a script); never past a
            required review unless --admin; only the commit that was checked is merged), and refuses while a box in the release PR's test list is
            unticked unless the PR is held out or --allow-untested is given.
5. Tag      the merge commit, in the policy's tag format.
6. Publish  waits for the repo's release workflow (policy `workflow`), else makes a GitHub release.
7. Afterwards  (each opt-in through the policy, none merges anything): a PR into every repo listed in `downstream`
            moving its pin to the new tag (its own `prepare` commands run); the integration branch
            (`from`, when it is not the stable branch) gets the stable branch merged back and moves to the next
            version's `preRelease`, pushed directly (a PR only when the push is refused); the announcement
            (`announce`: "notify", or a command run with GROVE_RELEASE_* in its environment).

It stops where a person must act (the merge) or a step fails, and runs again from
there: its progress is kept in ~/.grove/release/<repo>.json. A repo with no `release` policy gets
the defaults detected from its manifests and its default branch. Nothing happens until it is run.

The policy (`grove policy <repo> --set release='<json>'`, or `none`):

    {"stable": "main", "from": "edge", "versionFiles": ["pyproject.toml"], "prepare": ["uv lock"],
     "tag": "v{version}", "workflow": "release.yml", "approval": "phone", "preRelease": "{version}-edge.0",
     "downstream": [{"repo": "app", "pin": "package.json", "prepare": ["bun install"]}],
     "announce": "notify", "plugins": ["lichen"], "advanceEdge": true}

`advanceEdge` (off by default) changes the afterwards step for a repo released from an integration branch: instead of a
PR that only moves the version, grove merges the release back into the integration branch, moves it to the next
`preRelease`, and pushes that straight to it (no second CI run: the code was tested before it reached the stable branch).
A push the branch refuses falls back to the PR.

`plugins` names the pack's plugins (pack.json) whose release steps run: a plugin that declares
"releaseSteps" {"before-tag": ..., "after-publish": ...} is run as `<command> grove-plugin release <step>`
with GROVE_RELEASE_REPO, _TAG, _VERSION, _SHA, _URL and _PR in its environment, right before the tag and right
after publishing. A step that fails stops the release; running grove release again repeats it. Only plugins the
policy names run, and none does by default.

    grove release [<repo>] --status    each repo's unreleased PRs and a release in progress, with its next step
                                       (read-only; grove tui shows the same on its repos screen, key R)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

RELEASE_KEYS = ("stable", "from", "versionFiles", "prepare", "tag", "workflow", "approval", "preRelease", "downstream", "announce", "plugins", "advanceEdge")
MANIFESTS = ("pyproject.toml", "package.json", "Cargo.toml", "build.gradle", "build.gradle.kts")
VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")
BREAKING_LABELS = ("breaking", "breaking-change", "major")
FEATURE_LABELS = ("feature", "enhancement", "feat", "minor")
DOC_LABELS = ("docs", "documentation", "doc")
SECTIONS = (("Breaking changes", BREAKING_LABELS), ("Features", FEATURE_LABELS),
            ("Fixes", ("bug", "fix", "bugfix")), ("Docs", DOC_LABELS), ("Other changes", ()))
TRIAGE_PREFIX = "grove: "  # the review bot's labels (`grove: feature`) count like the repo's own (`enhancement`)
TITLE_FIXES_RE = re.compile(r"^\s*fix(?:es|ed)?\b\s*[:(!]?", re.I)
TITLE_DOCS_RE = re.compile(r"^\s*(?:docs?\b\s*[:(!]|readme\b)", re.I)
USERSPACE_LABELS = ("userspace", "userspace-change")


RUN_POLLS, RUN_POLL_SECONDS = 20, 6  # how long to look for the release workflow's run on the tag's commit


def person_says_yes(question: str) -> bool:
    """A person's yes to a merge: asked at a terminal, and only there. Piped input, a script or an agent
    is no person, so with no terminal the answer is no (and nothing is merged)."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def real_default_sockets() -> list[Path]:
    """Where the bridge's socket is by default, worked out from the account and not from the environment (which a caller
    can point anywhere): the user's runtime directory and the home directory the account database names. Empty where
    the OS has no user ids (Windows), where the environment is all there is."""
    if not hasattr(os, "getuid"):
        return []
    uid, out = os.getuid(), [Path(f"/run/user/{os.getuid()}/grove-bridge/secrets.sock")]
    try:
        import pwd
        out.append(Path(pwd.getpwuid(uid).pw_dir) / ".config" / "grove-bridge" / "secrets" / "secrets.sock")
    except (ImportError, KeyError):
        pass
    return out


def _same(a: Path, b: Path) -> bool:
    return os.path.normpath(str(a)) == os.path.normpath(str(b))


def phone_approval(secret, what: str, detail: str, say, phone_only: bool = False) -> str:
    """Asks the paired phone for its yes to this exact step. "approved"; "unpaired" when the bridge itself answered that
    no phone is paired; "no-bridge" when there is provably no bridge here: no socket is named, the environment gives the
    default place (XDG_RUNTIME_DIR, GM_SECRETS_DIR and HOME cannot move it away from where the bridge really is) and
    nothing is there. Every other failure (denied, no answer, a socket that refuses or hangs up, a bridge that is off,
    an environment that points elsewhere) is a ReleaseError: a phone may be paired behind it, so it is never a reason to
    fall back to a terminal."""
    named = os.environ.get("GROVE_SECRETS_SOCKET") or os.environ.get("GM_SECRETS_SOCKET")
    try:
        secret.approve(what, detail, "grove release --merge", 600, say=say, phone_only=phone_only)
        return "approved"
    except secret.SecretError as e:
        if getattr(e, "unpaired", False):
            return "unpaired"
        extra = ""
        if e.code == secret.EXIT_UNREACHABLE and not named:
            here, real = Path(secret.socket_path()), real_default_sockets()
            if not real:  # no user ids: the environment's default place is all there is
                if not here.exists():
                    return "no-bridge"
            elif any(_same(here, r) for r in real):
                if not any(r.exists() for r in real):
                    return "no-bridge"
            else:
                extra = (f" (the environment points the socket at {here}, not at the bridge's default place: "
                         "XDG_RUNTIME_DIR, GM_SECRETS_DIR or HOME has been changed. If this machine just keeps its runtime directory "
                         "elsewhere (WSL2 with WSLg, some containers) and has no bridge, run this command with XDG_RUNTIME_DIR unset; "
                         "or pair a phone with the grove bridge)")
        raise ReleaseError(f"The step was not approved on the phone: {e}{extra}") from None


def remote_tag_commit(ls_remote: str, tag: str) -> str | None:
    """The commit a tag points at on the remote, from `git ls-remote --tags <remote> refs/tags/<tag>*`: the peeled line
    of an annotated tag, else the line itself; None when the remote has no such tag."""
    direct = peeled = None
    for line in ls_remote.splitlines():
        sha, _, ref = line.partition("\t")
        if ref == f"refs/tags/{tag}":
            direct = sha
        elif ref == f"refs/tags/{tag}^{{}}":
            peeled = sha
    return peeled or direct


class ReleaseError(Exception):
    """A refusal or a failed step: printed, exit 1. Progress so far is kept; running again resumes."""


# --- the policy -----------------------------------------------------------------

def parse_policy_value(v: str) -> dict | None:
    """--set release=<json>: the section as a dict, or None for none (or empty)."""
    v = v.strip()
    if v.lower() in ("", "none", "null"):
        return None
    try:
        raw = json.loads(v)
    except ValueError as e:
        raise ValueError(f"release is a JSON object (or none): {e}") from None
    problems = validate(raw)
    if problems:
        raise ValueError("; ".join(problems))
    return raw


def validate(raw) -> list[str]:
    """What is wrong with a release section, one line each; [] when it is fine."""
    if not isinstance(raw, dict):
        return ["release is an object"]
    out = [f"unknown key '{k}' (one of {', '.join(RELEASE_KEYS)})" for k in raw if k not in RELEASE_KEYS]
    for k in ("stable", "from", "tag", "workflow", "approval", "preRelease", "announce"):
        if k in raw and raw[k] is not None and not isinstance(raw[k], str):
            out.append(f"'{k}' is a string")
    for k in ("versionFiles", "prepare"):
        if k in raw and not (isinstance(raw[k], list) and all(isinstance(x, str) for x in raw[k])):
            out.append(f"'{k}' is a list of strings")
    if "advanceEdge" in raw and not isinstance(raw["advanceEdge"], bool):
        out.append("'advanceEdge' is true or false")
    if "plugins" in raw and not (isinstance(raw["plugins"], list) and all(isinstance(x, str) and x.strip() for x in raw["plugins"])):
        out.append("'plugins' is a list of plugin ids (pack.json's \"plugins\")")
    if raw.get("approval") not in (None, "phone", "auto"):
        out.append("'approval' is 'phone' (a paired phone is required, nothing falls back) or 'auto' (the default)")
    if isinstance(raw.get("tag"), str) and "{version}" not in raw["tag"]:
        out.append("'tag' must contain {version}")
    if isinstance(raw.get("preRelease"), str) and "{version}" not in raw["preRelease"]:
        out.append("'preRelease' must contain {version}")
    d = raw.get("downstream", [])
    if not isinstance(d, list):
        out.append("'downstream' is a list")
    else:
        for i, x in enumerate(d):
            if not (isinstance(x, dict) and isinstance(x.get("repo"), str) and isinstance(x.get("pin"), str)):
                out.append(f"downstream[{i}] needs a 'repo' and a 'pin' file")
            elif "prepare" in x and not (isinstance(x["prepare"], list) and all(isinstance(p, str) for p in x["prepare"])):
                out.append(f"downstream[{i}].prepare is a list of strings")
    return out


def detect_version_files(root: Path, source=None) -> list[str]:
    """The common manifests that carry a version, in root; or, with source (a function giving a root
    file's text, or None when it is not there), in what source reads: the branch being released."""
    found = []
    for name in MANIFESTS:
        if source is not None:
            text = source(name)
            if text is not None and version_in(name, text) is not None:
                found.append(name)
        elif (root / name).is_file() and read_version(root / name) is not None:
            found.append(name)
    return found


def normalize(raw: dict | None, default_branch: str, root: Path | None = None, source=None) -> dict:
    """The release section with every default filled in. A repo with none works: the stable branch is
    its default branch, released from itself, the version files are the manifests found."""
    raw = raw if isinstance(raw, dict) else {}
    stable = raw.get("stable") or default_branch or "main"
    files = raw.get("versionFiles")
    if files is None:
        files = detect_version_files(root, source) if (root or source) else []
    return {
        "stable": stable,
        "from": raw.get("from") or stable,
        "versionFiles": list(files),
        "prepare": list(raw.get("prepare") or []),
        "tag": raw.get("tag") or "v{version}",
        "workflow": raw.get("workflow") or None,
        "approval": raw.get("approval") or "auto",
        "preRelease": raw.get("preRelease") or None,
        "downstream": [dict(x, prepare=list(x.get("prepare") or [])) for x in raw.get("downstream") or []],
        "announce": raw.get("announce") or None,
        "plugins": [x.strip() for x in raw.get("plugins") or []],
        "advanceEdge": raw.get("advanceEdge") is True,
    }


# --- versions -------------------------------------------------------------------

def parse_version(v: str) -> tuple[int, int, int]:
    m = VERSION_RE.match(v.strip().lstrip("v"))
    if not m:
        raise ReleaseError(f"'{v}' is not a version (X.Y.Z)")
    return int(m[1]), int(m[2]), int(m[3])


_PEP440_PRE_RE = re.compile(r"^(\d+\.\d+\.\d+)(?:a|b|rc)\d+$")


def bump_version(current: str, kind: str) -> str:
    """patch, minor or major from current; or an explicit X.Y.Z. A pre-release (1.2.3-edge.0, 1.2.3a0) comes before its
    release, so a patch from it is that release (1.2.3); minor and major count from its base version."""
    if kind not in ("patch", "minor", "major"):
        parse_version(kind)
        return kind.lstrip("v")
    pre = bool(_PEP440_PRE_RE.match(current.strip().lstrip("v")) or (VERSION_RE.match(current.strip().lstrip("v")) or [0] * 5)[4])
    base = _PEP440_PRE_RE.sub(r"\1", current.strip().lstrip("v"))
    major, minor, patch = parse_version(base)
    if pre and kind == "patch":
        return f"{major}.{minor}.{patch}"
    return {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[kind]


def tag_for(policy: dict, version: str) -> str:
    return policy["tag"].replace("{version}", version)


def version_from_tag(policy: dict, tag: str) -> str | None:
    pre, _, post = policy["tag"].partition("{version}")
    if not (tag.startswith(pre) and tag.endswith(post)):
        return None
    v = tag[len(pre):len(tag) - len(post) if post else None]
    m = VERSION_RE.match(v)
    return v if m and not m[4] else None  # X.Y.Z only: an edge pre-release tag is not a release


_TOML_VERSION = re.compile(r'^(\s*version\s*=\s*)(["\'])([^"\']+)\2', re.M)


def json_top_version(text: str):
    """(start, end) of the string value of the top-level "version" key of a JSON object, or None: a
    "version" nested in another object (a config section) is not the package's own."""
    depth, i, n = 0, 0, len(text)
    while i < n:
        c = text[i]
        if c in "{[":
            depth += 1
        elif c in "}]":
            depth -= 1
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            if depth == 1 and text[i + 1:j] == "version":
                m = re.compile(r'\s*:\s*"([^"\\]*)"').match(text, j + 1)
                if m:
                    return m.start(1), m.end(1)
            i = j
        i += 1
    return None


def write_text(path: Path, text: str) -> None:
    """Write text exactly (no newline translation); Path.write_text only takes newline= from Python 3.10."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
_PY_VERSION = re.compile(r'^(__version__\s*(?::\s*str\s*)?=\s*)(["\'])([^"\']+)\2', re.M)
_GRADLE_VERSION = re.compile(r'^(\s*version\s*=?\s*)(["\'])([^"\']+)\2', re.M)


def _table_span(text: str, headers: tuple[str, ...]) -> tuple[int, int] | None:
    """The span of the first TOML table among headers ([project], [package])."""
    for h in headers:
        m = re.search(rf"^\[{re.escape(h)}\]\s*$", text, re.M)
        if m:
            nxt = re.search(r"^\[", text[m.end():], re.M)
            return m.end(), m.end() + nxt.start() if nxt else len(text)
    return None


def _find(name: str, text: str):
    """(start, end) of the file's own version in text, or None."""
    if name.endswith(".json"):
        return json_top_version(text)
    if name.endswith(".toml"):
        span = _table_span(text, ("project", "package", "tool.poetry"))
        m = _TOML_VERSION.search(text, *span) if span else None
    elif name.endswith(".py"):
        m = _PY_VERSION.search(text)
    elif name.endswith((".gradle", ".kts")):
        m = _GRADLE_VERSION.search(text)
    else:
        m = _TOML_VERSION.search(text)
    return (m.start(3), m.end(3)) if m else None


def version_in(name: str, text: str) -> str | None:
    hit = _find(name, text)
    return text[hit[0]:hit[1]] if hit else None


def read_text(path: Path) -> str:
    """The file's text exactly as stored (no newline translation, so CRLF files stay CRLF)."""
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def read_version(path: Path) -> str | None:
    try:
        return version_in(path.name, read_text(path))
    except OSError:
        return None


_PRE_RE = re.compile(r"^(\d+\.\d+\.\d+)-([A-Za-z]+)\.?(\d+)$")
_PEP440_PRE = {"edge": "a", "alpha": "a", "a": "a", "beta": "b", "b": "b", "rc": "rc"}


def file_version(name: str, v: str) -> str:
    """v as the file spells it: pyproject.toml and a Python module's __version__ are PEP 440 (1.2.3-edge.0 -> 1.2.3a0); other files get v as configured."""
    m = _PRE_RE.match(v)
    if (name == "pyproject.toml" or name.endswith(".py")) and m and m[2].lower() in _PEP440_PRE:
        return f"{m[1]}{_PEP440_PRE[m[2].lower()]}{m[3]}"
    return v


def set_version(path: Path, new: str) -> str | None:
    """Write new as the file's version; the old one, or None when the file has none."""
    new = file_version(path.name, new)
    text = read_text(path)
    hit = _find(path.name, text)
    if not hit:
        return None
    write_text(path, text[:hit[0]] + new + text[hit[1]:])
    return text[hit[0]:hit[1]]


PIN_TOKEN_RE = re.compile(r"[^\s\"',;()\[\]{}]+")
PIN_TAG_RE = re.compile(r"(?<=[#@=/])v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?")


def pin_spans(text: str, names: list[str]) -> list[tuple[int, int]]:
    """Where the tags are of every dependency reference to the upstream: a reference is one whitespace, quote or comma
    delimited word that names the upstream (as a whole name, so `demo-other` is not `demo`) and carries a tag after
    '#', '@', '=' or '/'. One span per tag in such a word; a word that merely names the upstream (a key) has none."""
    out = []
    for m in PIN_TOKEN_RE.finditer(text):
        word = m.group()
        if not any(re.search(rf"(?<![\w.-]){re.escape(n)}(?![\w.-])", word, re.I) for n in names):
            continue
        out += [(m.start() + t.start(), m.start() + t.end()) for t in PIN_TAG_RE.finditer(word)]
    return out


def replace_pin(path: Path, names: list[str], new_tag: str) -> int:
    """Move a downstream's pin: the one reference to the upstream (any of names) in the file gets new_tag in place of the
    tag it carries. 1 when it changed, 0 when it carried new_tag already. Anything but exactly one reference with one tag
    is a ReleaseError and the file is not written: another dependency's tag is never touched, and a file that names the
    upstream in several places is for a `prepare` command or two entries, not a guess."""
    text = read_text(path)
    spans = pin_spans(text, names)
    if len(spans) != 1:
        raise ReleaseError(f"{path.name} has {len(spans)} tagged references to {names[0]}, not exactly one: grove release moves "
                           "one pin per file and writes nothing. Point the entry's 'pin' at the file that holds it, or move "
                           "the rest in its 'prepare' commands.")
    start, end = spans[0]
    if text[start:end] == new_tag:
        return 0
    write_text(path, text[:start] + new_tag + text[end:])
    return 1


# --- the PRs, the notes, the test list -----------------------------------------------

PR_REF_RE = re.compile(r"Merge pull request #(\d+)|\(#(\d+)\)\s*$")
CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)
TEST_LINE_RE = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?(?:tests?|tested|testing|how (?:it was )?tested)(?:\*\*)?\s*[:\-]\s*(.+?)\s*$", re.I | re.M)


def pr_numbers(subjects: list[str]) -> list[int]:
    """PR numbers from commit subjects (merge commits and squash merges), oldest first, no repeats."""
    out: list[int] = []
    for s in subjects:
        m = PR_REF_RE.search(s)
        n = int(m[1] or m[2]) if m else None
        if n and n not in out:
            out.append(n)
    return out


def shape_pr(raw: dict) -> dict:
    """gh's PR JSON as the release plan holds it."""
    body = raw.get("body") or ""
    test = TEST_LINE_RE.search(body)
    return {"number": raw["number"], "title": (raw.get("title") or "").strip(), "url": raw.get("url", ""),
            "labels": [(l.get("name") if isinstance(l, dict) else str(l)).lower() for l in raw.get("labels") or []],
            "issues": sorted({int(n) for n in CLOSES_RE.findall(body)}),
            "test": test[1] if test else ""}


def label_words(pr: dict) -> set[str]:
    """The PR's labels as plain words: `grove: feature` and `feature` are the same word."""
    return {l[len(TRIAGE_PREFIX):].strip() if l.startswith(TRIAGE_PREFIX) else l for l in pr["labels"]}


def section_of(pr: dict) -> str:
    words = label_words(pr)
    for title, labels in SECTIONS:
        if labels and words & set(labels):
            return title
    # no label says what it is: the title does, when it starts with Fix or docs
    title = pr["title"]
    if TITLE_FIXES_RE.match(title):
        return "Fixes"
    if TITLE_DOCS_RE.match(title):
        return "Docs"
    return SECTIONS[-1][0]


def release_notes(prs: list[dict], version: str, tag: str) -> str:
    """Notes from the PRs, grouped by label, a breaking or userspace change called out first."""
    out = [f"## {tag}", ""]
    callouts = [p for p in prs if label_words(p) & set(BREAKING_LABELS + USERSPACE_LABELS)]
    if callouts:
        out += ["> **Heads up:** " + ", ".join(f"#{p['number']}" for p in callouts)
                + " change what people run today (breaking or userspace). Read them before updating.", ""]
    if not prs:
        out += ["No merged pull requests since the last release.", ""]
    for title, _ in SECTIONS:
        rows = [p for p in prs if section_of(p) == title]
        if rows:
            out += [f"### {title}", ""]
            out += [f"- {p['title']} (#{p['number']})" + (f", closes {', '.join('#' + str(i) for i in p['issues'])}" if p["issues"] else "")
                    for p in rows]
            out.append("")
    return "\n".join(out).rstrip() + "\n"


BOX_RE = re.compile(r"^- \[( |x|X)\] #(\d+)\b", re.M)


def test_list(prs: list[dict], held: set[int] = frozenset()) -> str:
    """A box per PR with its own test line; a held-out PR is marked, not ticked."""
    out = ["### Tests", "", "Tick a box when that PR's change has been tested in this release. A box left empty blocks the merge "
           "unless the PR is held out (behind a flag that ships off) or `--allow-untested` is given.", ""]
    for p in prs:
        mark = " (held out)" if p["number"] in held else ""
        out.append(f"- [ ] #{p['number']} {p['title']}" + (f": {p['test']}" if p["test"] else ": no test line in the PR") + mark)
    return "\n".join(out) + "\n"


def unticked(body: str, held: set[int] = frozenset()) -> list[int]:
    """The PRs whose box is not ticked in the release PR's body and are not held out."""
    return [int(n) for box, n in BOX_RE.findall(body or "") if box == " " and int(n) not in held]


def pr_body(notes: str, prs: list[dict], held: set[int]) -> str:
    return notes + "\n" + test_list(prs, held)


# --- the run ----------------------------------------------------------------------------

def release_lock(g, state_path: Path, repo: str):
    """Per-repo lock beside ~/.grove/release/<repo>.json: never two mutating release runs of one repo at once."""
    return g.pid_lock(
        state_path.with_suffix(".lock"),
        lambda pid: f"A release of {repo} is already in progress (process {pid}); wait for it to finish.",
        fail=ReleaseError,
    )


class Release:
    """One run of grove release for one repo. g is the grove module (its helpers, its paths)."""

    def __init__(self, g, a, load_state: bool = True):
        self.g, self.a = g, a
        self.repo, self.version_arg = self._repo_and_version()
        entry = g.find_repo(self.repo)
        if not entry:
            raise ReleaseError(f"{self.repo} is not a repo grove manages (grove policy lists them).")
        self.entry = entry
        # Where the repo's PRs live and the remote that reaches it (a fork's, not always the URL's upstream and origin).
        self.slug, self.remote = g.pr_home(self.repo)
        self.R = ["-R", self.slug] if self.slug else []  # no GitHub slug (a local origin): gh finds the repo from the clone
        self.base = Path(g.DEV_ROOT) / self.repo / "main"
        if not (self.base / ".git").exists():
            raise ReleaseError(f"{self.repo} has no base clone at {self.base}.")
        self.state_path = Path(g.STATE_DIR) / "release" / f"{self.repo}.json"
        self.state = self._load_state() if load_state else {}
        self.policy = normalize(entry.get("release"), self._default_branch(), self.base)

    # -- plumbing
    def _repo_and_version(self) -> tuple[str, str | None]:
        """The repo and the version asked for. `grove release minor` inside a repo's folder is that repo's
        minor release (the first word is no repo, but a version); any other unknown name is refused."""
        name, version = getattr(self.a, "repo", None), getattr(self.a, "version", None)
        if name and not self.g.find_repo(name):
            if name in ("patch", "minor", "major") or VERSION_RE.match(name.lstrip("v")):
                if version:
                    raise ReleaseError(f"Two versions given ({name} and {version}): name the repo first, grove release <repo> <version>.")
                name, version = None, name
            else:
                raise ReleaseError(f"{name} is not a repo grove manages (grove policy lists them), nor a version (patch, minor, major, X.Y.Z).")
        if name:
            return name, version
        here = Path.cwd().resolve()
        dev = Path(self.g.DEV_ROOT).resolve()
        try:
            return here.relative_to(dev).parts[0], version
        except (ValueError, IndexError):
            raise ReleaseError("Name the repo: grove release <repo> (or run it inside one's folder).") from None

    def _load_state(self) -> dict:
        if getattr(self.a, "restart", False) or not self.state_path.exists():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self, **kw) -> None:
        self.state.update(kw)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def done(self, step: str) -> bool:
        return step in self.state.get("done", [])

    def mark(self, step: str) -> None:
        self.save(done=[*self.state.get("done", []), step])

    def git(self, *args, cwd=None, check=True) -> str:
        r = subprocess.run(["git", *args], cwd=cwd or self.base, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode and check:
            raise ReleaseError(f"git {' '.join(args)} failed: {(r.stderr or r.stdout).strip().splitlines()[-1:] or r.returncode}")
        return r.stdout.strip()

    def gh_json(self, *args):
        data, why = self.g.gh_json(list(args), cwd=self.base)
        if data is None:
            raise ReleaseError(f"gh {' '.join(args[:3])} failed: {why}")
        return data

    def gh_pr(self, n: int):
        """gh's JSON for PR #n, or None when this repo has no such PR (a subject from copied history). Only gh's own "Could not
        resolve to a PullRequest" is that miss; every other failure (unreachable or no access to the repo, host, auth, network,
        rate limit) is a ReleaseError naming the repo and the PR. gh is run here, not through grove.gh_json, whose "not found"
        covers repository errors too."""
        gh = self.g.gh_exe()
        if not gh:
            raise ReleaseError(f"gh pr view {n} failed for {self.slug or self.repo}: gh not on PATH")
        r = subprocess.run([gh, "pr", "view", str(n), *self.R, "--json", "number,title,url,labels,body"], cwd=self.base,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        err = (r.stderr or "").strip()
        if r.returncode:
            if "Could not resolve to a PullRequest" in err:
                return None
            raise ReleaseError(f"gh pr view {n} failed for {self.slug or self.repo}: "
                               f"{(err.splitlines() or [f'gh exit {r.returncode}'])[-1]}")
        try:
            return json.loads(r.stdout)
        except ValueError:
            raise ReleaseError(f"gh pr view {n} for {self.slug or self.repo} gave unreadable output") from None

    def shell(self, command: str, cwd: Path) -> None:
        self.g.step(f"  $ {command}")
        r = subprocess.run(command, shell=True, cwd=cwd)
        if r.returncode:
            raise ReleaseError(f"'{command}' failed (exit {r.returncode}) in {cwd}. Fix it there and run grove release {self.repo} again.")

    def _default_branch(self) -> str:
        ref = self.git("symbolic-ref", "--short", f"refs/remotes/{self.remote}/HEAD", check=False)
        return ref.split("/", 1)[1] if "/" in ref else "main"

    # -- 1. plan
    def last_tag(self) -> str | None:
        pre, _, post = self.policy["tag"].partition("{version}")
        tags = self.git("tag", "--list", f"{pre}*{post}", "--sort=-v:refname", check=False).splitlines()
        tags = [t for t in tags if version_from_tag(self.policy, t)]
        return tags[0] if tags else None

    def show(self, ref: str, name: str) -> str | None:
        """A file's text at a ref, or None when it is not there."""
        r = subprocess.run(["git", "show", f"{ref}:{name}"], cwd=self.base, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None

    def plan(self) -> dict:
        self.git("fetch", "--tags", "--quiet", self.remote)
        src = f"{self.remote}/{self.policy['from']}"
        source = self.git("rev-parse", "--verify", "--quiet", src, check=False)
        if not source:
            raise ReleaseError(f"{src} does not exist: set the release policy's 'from' (grove policy {self.repo} --set release=...).")
        # What is released is the source branch as fetched: its manifests, not the base clone's checkout.
        self.policy = normalize(self.entry.get("release"), self._default_branch(), source=lambda n: self.show(src, n))
        last = self.last_tag()
        rng = f"{last}..{src}" if last else src
        subjects = self.git("log", "--first-parent", "--format=%s", rng, check=False).splitlines()
        prs = []
        for n in pr_numbers(subjects):
            raw = self.gh_pr(n)
            if raw is None:
                self.g.note(f"#{n}: no such PR in {self.slug or self.repo} (a subject from copied history?)")
                continue
            prs.append(shape_pr(raw))
        current = version_from_tag(self.policy, last) if last else None
        if current is None:
            files = self.policy["versionFiles"]
            text = self.show(src, files[0]) if files else None
            current = (version_in(files[0], text) if text is not None else None) or "0.0.0"
        want = self.version_arg or "patch"  # every release is +0.0.1 unless minor, major or a version is asked for
        version = bump_version(current, want)
        if last and parse_version(version) <= parse_version(current):
            raise ReleaseError(f"{version} is not above the last release ({current}).")
        tag = tag_for(self.policy, version)
        if self.git("tag", "--list", tag, check=False):
            raise ReleaseError(f"The tag {tag} already exists.")
        return {"last": last, "current": current, "version": version, "tag": tag, "prs": prs, "range": rng,
                "source": source, "versionFiles": self.policy["versionFiles"]}

    def print_plan(self, p: dict) -> None:
        g = self.g
        g.step(f"Release plan for {self.repo}: {p['last'] or 'no release yet'} -> {p['tag']}"
               f" ({self.policy['from']} -> {self.policy['stable']})")
        for pr in p["prs"]:
            labels = f" [{', '.join(pr['labels'])}]" if pr["labels"] else ""
            issues = f" closes {', '.join('#' + str(i) for i in pr['issues'])}" if pr["issues"] else ""
            print(f"  #{pr['number']} {pr['title']}{labels}{issues}")
            print(f"      test: {pr['test'] or 'none in the PR'}")
        if not p["prs"]:
            print("  (no merged pull requests since the last release)")
        print(f"  version files: {', '.join(p['versionFiles']) or 'none found'}")
        if self.policy["prepare"]:
            print(f"  prepare: {'; '.join(self.policy['prepare'])}")
        if self.policy["downstream"]:
            print(f"  downstream: {', '.join(d['repo'] for d in self.policy['downstream'])}")
        nxt = self.next_pre_version(p)
        if nxt:
            print(f"  next: {self.policy['from']} moves to {nxt}")
        if self.policy["announce"]:
            print(f"  announce: {self.policy['announce']}")

    # -- 2 and 3. prepare, the release PR
    def worktree(self, p: dict) -> Path:
        return self.base.parent / f"quick-Release{p['version']}"

    def prepare(self, p: dict, held: set[int]) -> None:
        g = self.g
        wt = self.worktree(p)
        branch = f"quick-Release{p['version']}"
        if wt.exists():
            at = self.git("rev-parse", "HEAD", cwd=wt, check=False), self.git("rev-parse", "HEAD^", cwd=wt, check=False)
            if p["source"] not in at:
                raise ReleaseError(f"{wt} is from another state of {self.policy['from']} than this plan ({p['source'][:9]}): "
                                   f"remove it (grove remove {self.repo} {wt.name} --force) and run grove release {self.repo} again.")
        else:
            self.git("worktree", "add", "-b", branch, str(wt), p["source"])
        files = p["versionFiles"]
        if not files:
            g.warn("No version files found or listed: only the tag carries the version.")
        for f in files:
            if not (wt / f).resolve().is_relative_to(wt.resolve()):
                raise ReleaseError(f"{f} leaves the release worktree (a link to a file elsewhere): grove release does not write through it.")
            if not (wt / f).is_file():
                raise ReleaseError(f"{f} is not in {self.policy['from']} (policy release.versionFiles).")
            old = set_version(wt / f, p["version"])
            if old is None:
                raise ReleaseError(f"{f} has no version to set (policy release.versionFiles).")
            g.ok(f"  {f}: {old} -> {p['version']}")
        for c in self.policy["prepare"]:
            self.shell(c, wt)
        self.git("add", "-A", cwd=wt)
        if self.git("status", "--porcelain", cwd=wt):
            rules = (g.policy(self.entry).get("commitRules") or {})
            self.git("commit", *(["-s"] if rules.get("signoff") == "required" else []), "-m", f"Release {p['tag']}", cwd=wt)
        # The same checks any push of grove's goes through: commit rules, identity, the repo's preFinish.
        rng = [f"{p['source']}..HEAD"]
        why = g.commit_rules_refusal(wt, self.repo, rng, base=p["source"][:9]) or g.identity_refusal(wt, self.repo, rng)
        if why:
            raise ReleaseError(why)
        skipped = g.run_pre_finish(self.repo, wt, bool(getattr(self.a, "skip_pre_finish", False)))
        self.git("push", "-u", self.remote, branch, cwd=wt)
        notes = release_notes(p["prs"], p["version"], p["tag"])
        body = pr_body(notes, p["prs"], held) + (f"\n{skipped}\n" if skipped else "")
        body_file = self.state_path.with_suffix(".body.md")  # a file, not --body: a multi-line argument does not survive every shell
        body_file.write_text(body, encoding="utf-8")
        # An earlier run may have opened it and failed before saving: use that PR rather than failing on a second.
        open_prs = self.gh_json("pr", "list", *self.R, "--head", branch, "--base", self.policy["stable"], "--state", "open",
                                "--json", "number,url")
        if open_prs:
            url = open_prs[0]["url"]
            code, out = g.gh_run(["pr", "edit", str(open_prs[0]["number"]), *self.R, "--body-file", str(body_file)], cwd=wt)
            if code:
                g.warn(f"The release PR's body was not updated: {out.strip()}")
        else:
            code, out = g.gh_run(["pr", "create", *self.R, "--base", self.policy["stable"], "--head", branch,
                                  "--title", f"Release {p['tag']}", "--body-file", str(body_file)], cwd=wt)
            if code:
                raise ReleaseError(f"gh pr create failed: {out.strip()}")
            url = next((l.strip() for l in out.splitlines() if l.strip().startswith("http")), "")
        number = int(url.rstrip("/").rsplit("/", 1)[-1]) if url else 0
        self.save(pr=number, pr_url=url, branch=branch, notes=notes)
        g.ok(f"Release PR: {url}")

    # -- 4. merge
    def merge(self, p: dict, held: set[int]) -> None:
        g, a = self.g, self.a
        n = self.state.get("pr")
        if not n:
            raise ReleaseError("No release PR is recorded: run grove release " + self.repo + " first.")
        pr = self.gh_json("pr", "view", str(n), *self.R, "--json",
                          "number,state,isDraft,mergeable,reviewDecision,baseRefName,headRefOid,body,mergeCommit,url")
        if pr.get("state") == "CLOSED":
            raise ReleaseError(f"The release PR #{n} was closed without merging: grove release {self.repo} --restart starts again.")
        if pr.get("baseRefName") != self.policy["stable"]:
            raise ReleaseError(f"The release PR #{n} goes into {pr.get('baseRefName')}, not {self.policy['stable']} (the policy's stable branch): "
                               f"retarget it, or grove release {self.repo} --restart.")
        if pr.get("state") == "MERGED":
            sha = (pr.get("mergeCommit") or {}).get("oid") or ""
            if not sha:
                raise ReleaseError(f"#{n} is merged but gh gave no merge commit: tag it by hand.")
            g.ok(f"#{n} is merged already ({sha[:9]}): not merging again.")
            if not self.state.get("merged_here"):
                # Merged outside grove (or by a run that did not record it): every gate was skipped, so the tag and the release
                # get the approval the merge would have had.
                self.approve(f"Tag and publish {p['tag']} of {self.repo} at {sha[:9]}",
                             f"Release {p['tag']} of {self.slug or self.repo}: PR #{n} was merged outside grove, at {sha}. "
                             "Approving tags that commit and publishes the release.",
                             f"PR #{n} was merged outside grove ({sha[:9]}). Tag it {p['tag']} and publish?")
            self.save(merge_sha=sha)
            return
        head = pr.get("headRefOid") or ""
        if not head:
            raise ReleaseError(f"gh gave no head commit for #{n}: the merge cannot be tied to what was checked.")
        left = unticked(pr.get("body") or "", held)
        if left and not getattr(a, "allow_untested", False):
            raise ReleaseError("Not releasing what was not tested: the box is unticked for "
                               + ", ".join(f"#{x}" for x in left)
                               + f" in the release PR ({pr.get('url') or n}). Tick it once tested, hold the PR out"
                               + " (--hold), or pass --allow-untested.")
        if pr.get("isDraft"):
            raise ReleaseError(f"#{n} is a draft: mark it ready first.")
        if str(pr.get("mergeable", "")).upper() == "CONFLICTING":
            raise ReleaseError(f"#{n} conflicts with {self.policy['stable']}: resolve it, then run grove release {self.repo} --merge again.")
        admin = bool(getattr(a, "admin", False))
        if str(pr.get("reviewDecision") or "").upper() in ("REVIEW_REQUIRED", "CHANGES_REQUESTED") and not admin:
            raise ReleaseError(f"#{n} still needs its required review ({pr['reviewDecision'].lower().replace('_', ' ')}): "
                               "get it, or merge past it with an explicit --admin.")
        protected = self.protected()
        what = f"Merge, tag, publish {self.repo} #{n} to {self.policy['stable']} @{head[:9]}"
        detail = (f"Release {p['tag']} of {self.slug or self.repo}: PR #{n} ({pr.get('url') or ''}) into {pr['baseRefName']}, "
                  f"head commit {head}{', past the required review (--admin)' if admin else ''}. "
                  f"Approving merges it, then tags the merge commit {p['tag']} and publishes the release.")
        self.approve(what, detail, f"Merge release PR #{n} ({head[:9]}) into {self.policy['stable']}"
                     f"{' (protected)' if protected else ''}{' with --admin' if admin else ''}?")
        # Only the commit that was checked and approved: a push since makes gh refuse, and a fresh check and yes are needed.
        email = self.git("config", "user.email", check=False)
        code, out = g.gh_run(["pr", "merge", str(n), *self.R, "--merge", "--match-head-commit", head,
                              *(["--author-email", email] if email else []), *(["--admin"] if admin else [])], cwd=self.base)
        if code == 0:
            self.save(merged_here=True)  # grove's own merge: the approval above covered it
        if code:
            raise ReleaseError(f"gh pr merge failed ({'#' + str(n)} may have been pushed to since it was checked at {head[:9]}; "
                               f"run grove release {self.repo} --merge again to check and ask afresh): {out.strip()}")
        pr = self.gh_json("pr", "view", str(n), *self.R, "--json", "state,mergeCommit")
        sha = (pr.get("mergeCommit") or {}).get("oid") or ""
        if pr.get("state") != "MERGED" or not sha:
            raise ReleaseError(f"#{n} is not merged yet ({pr.get('state')}): checks may still be running. "
                               f"Run grove release {self.repo} --merge again when it is.")
        self.save(merge_sha=sha)
        g.ok(f"Merged #{n}: {sha[:9]}")

    def approve(self, what: str, detail: str, question: str) -> None:
        """A person's yes to a step that cannot be undone (the merge, or a tag and release of a merge made elsewhere): the
        paired phone's, naming exactly what is approved. With no phone behind it the yes typed at a terminal, unless the
        policy's release.approval is "phone"; that cannot tell a person from a script, and says so."""
        g = self.g
        got = phone_approval(g.secret_module(), what, detail, lambda m: print(m, file=sys.stderr),
                             phone_only=(self.policy["approval"] == "phone"))
        if got == "approved":
            return
        why = ("the bridge says no phone is paired to approve" if got == "unpaired"
               else "there is no grove bridge on this machine (no socket named, none at the default place)")
        if self.policy["approval"] == "phone":
            raise ReleaseError(f"Nobody can approve: {why}, and the policy's release.approval is phone, which never falls back to a terminal. "
                               f"Nothing was done; pair a phone and run grove release {self.repo} --merge again.")
        g.warn(f"{why[0].upper() + why[1:]}: a yes typed at a terminal is the only check, and it cannot tell a person from a script. "
               "Pair a phone with the grove bridge (or set release.approval to phone) to have it approved there.")
        if not person_says_yes(question):
            raise ReleaseError(f"This step needs a yes, asked at a terminal. Nothing was done; run grove release {self.repo} --merge in one.")

    def protected(self) -> bool:
        """The policy says protected, or GitHub does (or cannot be asked: then it is treated as protected)."""
        if self.g.policy(self.entry).get("protected"):
            return True
        data, _ = self.g.gh_json(["api", f"repos/{self.slug or '{owner}/{repo}'}/branches/{self.policy['stable']}", "--jq", ".protected"],
                                 cwd=self.base)
        return data is not False

    # -- 5. tag
    def tag(self, p: dict) -> None:
        g = self.g
        sha, tag = self.state.get("merge_sha"), p["tag"]
        if not sha:
            raise ReleaseError("The merge commit is not known: run grove release " + self.repo + " --merge again.")
        self.git("fetch", "--tags", "--quiet", self.remote)
        stable = f"{self.remote}/{self.policy['stable']}"
        r = subprocess.run(["git", "merge-base", "--is-ancestor", sha, stable], cwd=self.base)
        if r.returncode:
            raise ReleaseError(f"The merge commit {sha[:9]} is not on {stable}: fetch and look before tagging.")
        have = self.git("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}", check=False)
        if have and have != sha:
            raise ReleaseError(f"The tag {tag} already exists at {have[:9]}, not at the merge commit {sha[:9]}: "
                               "not moving it. Look at it, delete or keep it by hand, and run again.")
        if not have:
            self.git("tag", "-a", tag, sha, "-m", f"Release {tag}")
        # The remote's tag, asked now (another release may have made it since the fetch): it must be the merge commit.
        remote = remote_tag_commit(self.git("ls-remote", "--tags", self.remote, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}", check=False), tag)
        if remote and remote != sha:
            if not have:
                self.git("tag", "-d", tag, check=False)
            raise ReleaseError(f"The tag {tag} is on {self.remote} at {remote[:9]}, not at the merge commit {sha[:9]}: not treating it as done "
                               "and not moving it. Look at it, and run again.")
        on_remote = remote == sha
        if not on_remote:
            self.git("push", self.remote, f"refs/tags/{tag}")
        g.ok(f"Tag {tag} -> {sha[:9]}" + (" (it was there already)" if have and on_remote else ""))

    # -- 6. publish
    def publish(self, p: dict) -> None:
        g = self.g
        tag, sha, wf = p["tag"], self.state.get("merge_sha"), self.policy.get("workflow")
        if self.slug:
            self.save(release_url=f"https://github.com/{self.slug}/releases/tag/{tag}")
        if wf:
            run = None
            for i in range(RUN_POLLS):
                runs = self.gh_json("run", "list", *self.R, "--workflow", wf, "--commit", sha, "--event", "push", "--branch", tag,
                                    "--json", "databaseId,status,conclusion,event,headBranch", "--limit", "10")
                # The run the tag's push started: the push of the merge to the stable branch has the same commit but is not it.
                runs = [r for r in runs if r.get("event") == "push" and r.get("headBranch") == tag]
                if runs:
                    run = runs[0]
                    break
                if i + 1 < RUN_POLLS:
                    time.sleep(RUN_POLL_SECONDS)
            if not run:
                raise ReleaseError(f"No run of {wf} on {sha[:9]} yet: is it triggered by the tag? Run grove release {self.repo} --merge again to keep waiting.")
            if run.get("status") == "completed":
                if run.get("conclusion") != "success":
                    raise ReleaseError(f"{wf} finished {run.get('conclusion')} (run {run['databaseId']}): fix it and re-run it, then grove release {self.repo} --merge.")
            else:
                g.step(f"Waiting for {wf} (run {run['databaseId']}) ...")
                code, out = g.gh_run(["run", "watch", str(run["databaseId"]), *self.R, "--exit-status"], cwd=self.base)
                if code:
                    raise ReleaseError(f"{wf} failed (run {run['databaseId']}): {g.last_line(out)}. Fix it and re-run it, then grove release {self.repo} --merge.")
            g.ok(f"{wf} succeeded for {tag}.")
            return
        code, _ = g.gh_run(["release", "view", tag, *self.R], cwd=self.base)
        if code == 0:
            g.ok(f"The GitHub release {tag} exists already.")
            return
        notes_file = self.state_path.with_suffix(".notes.md")
        notes_file.write_text(self.state.get("notes") or f"Release {tag}\n", encoding="utf-8")
        code, out = g.gh_run(["release", "create", tag, *self.R, "--title", tag, "--notes-file", str(notes_file), "--verify-tag"], cwd=self.base)
        if code:
            raise ReleaseError(f"gh release create failed: {out.strip()}")
        g.ok(f"GitHub release {tag}: {g.last_line(out)}")

    # -- 7. afterwards: downstream pins, the next pre-release, the announcement
    def next_pre_version(self, p: dict) -> str | None:
        """The pre-release the integration branch moves to after this release, or None (no preRelease in the policy, or
        no integration branch apart from the stable one)."""
        pol = self.policy
        if not pol["preRelease"] or pol["from"] == pol["stable"]:
            return None
        return pol["preRelease"].replace("{version}", bump_version(p["version"], "patch"))

    def branch_pr(self, name: str, entry: dict, wt: Path, branch: str, base_ref: str, base_branch: str, message: str,
                  title: str, body: str, key: str) -> str:
        """Commit what is in wt (if anything), run the repo's own checks, push the branch and open its PR into base_branch
        (an open one is reused). The PR's URL; "" when there was nothing to change."""
        g = self.g
        slug, remote = g.pr_home(name)
        R = ["-R", slug] if slug else []
        self.git("add", "-A", cwd=wt)
        if self.git("status", "--porcelain", cwd=wt):
            rules = (g.policy(entry).get("commitRules") or {})
            self.git("commit", *(["-s"] if rules.get("signoff") == "required" else []), "-m", message, cwd=wt)
        if self.git("rev-parse", "HEAD", cwd=wt) == self.git("rev-parse", base_ref, cwd=wt):
            return ""
        rng = [f"{base_ref}..HEAD"]
        why = g.commit_rules_refusal(wt, name, rng, base=base_ref) or g.identity_refusal(wt, name, rng)
        if why:
            raise ReleaseError(why)
        skipped = g.run_pre_finish(name, wt, bool(getattr(self.a, "skip_pre_finish", False)))
        if skipped:
            body += f"\n{skipped}\n"
        self.git("push", "-u", remote, branch, cwd=wt)
        body_file = self.state_path.with_name(f"{self.repo}.{key}.body.md")
        body_file.write_text(body, encoding="utf-8")
        data, why = g.gh_json(["pr", "list", *R, "--head", branch, "--base", base_branch, "--state", "open", "--json", "number,url"], cwd=wt)
        if data is None:
            raise ReleaseError(f"gh pr list failed: {why}")
        if data:
            g.gh_run(["pr", "edit", str(data[0]["number"]), *R, "--body-file", str(body_file)], cwd=wt)
            return data[0]["url"]
        code, out = g.gh_run(["pr", "create", *R, "--base", base_branch, "--head", branch, "--title", title,
                              "--body-file", str(body_file)], cwd=wt)
        if code:
            raise ReleaseError(f"gh pr create failed in {name}: {out.strip()}")
        return next((l.strip() for l in out.splitlines() if l.strip().startswith("http")), "")

    def fresh_worktree(self, base: Path, remote: str, wt: Path, branch: str, ref: str) -> None:
        """A worktree on a new branch at ref; one left by an earlier run is reused (it keeps its commit)."""
        if not wt.exists():
            self.git("worktree", "add", "-b", branch, str(wt), ref, cwd=base)

    def downstreams(self, p: dict) -> None:
        g = self.g
        done = dict(self.state.get("downstream") or {})
        groups: dict[str, list[dict]] = {}
        for d in self.policy["downstream"]:  # a repo's entries are one PR: its pin files, its prepare commands
            groups.setdefault(d["repo"], []).append(d)
        names = [n for n in dict.fromkeys([self.repo, self.slug, self.slug.rsplit("/", 1)[-1] if self.slug else ""]) if n]
        for name, entries in groups.items():
            if name in done:  # recorded only once every pin file of the repo was moved and its PR is open
                g.ok(f"downstream {name}: {done[name] or 'already pinned'}")
                continue
            entry = g.find_repo(name)
            if not entry:
                raise ReleaseError(f"downstream {name} is not a repo grove manages (grove policy lists them).")
            base = Path(g.DEV_ROOT) / name / "main"
            if not (base / ".git").exists():
                raise ReleaseError(f"downstream {name} has no base clone at {base}.")
            slug, remote = g.pr_home(name)
            self.git("fetch", "--quiet", remote, cwd=base)
            ref_head = self.git("symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD", cwd=base, check=False)
            target = normalize(entry.get("release"), ref_head.split("/", 1)[1] if "/" in ref_head else "main")["from"]
            ref = f"{remote}/{target}"
            if not self.git("rev-parse", "--verify", "--quiet", ref, cwd=base, check=False):
                raise ReleaseError(f"downstream {name}: {ref} does not exist.")
            branch = f"quick-Pin-{self.repo}-{p['version']}"
            wt = base.parent / branch
            self.fresh_worktree(base, remote, wt, branch, ref)
            for pin_file in dict.fromkeys(d["pin"] for d in entries):
                pin = wt / pin_file
                if not pin.resolve().is_relative_to(wt.resolve()) or not pin.is_file():
                    raise ReleaseError(f"downstream {name}: {pin_file} is not a file in {target} (policy release.downstream.pin).")
                try:
                    replace_pin(pin, names, p["tag"])
                except ReleaseError as e:
                    raise ReleaseError(f"downstream {name}: {e}") from None
            for c in dict.fromkeys(c for d in entries for c in d.get("prepare") or []):
                self.shell(c, wt)
            body = (f"Moves the pin on {self.slug or self.repo} to {p['tag']}"
                    f"{' (from ' + p['last'] + ')' if p['last'] else ''} in {', '.join(dict.fromkeys(d['pin'] for d in entries))}.\n\n"
                    f"{self.state.get('release_url') or ''}\n\nOpened by grove release; it is for a person to review and merge.\n")
            url = self.branch_pr(name, entry, wt, branch, ref, target, f"Pin {self.repo} {p['tag']}",
                                 f"Pin {self.repo} {p['tag']}", body, f"pin-{name}")
            done[name] = url
            self.save(downstream=done)
            g.ok(f"downstream {name}: {url or 'already pinned to ' + p['tag']}")

    def next_pre(self, p: dict) -> None:
        g = self.g
        pre = self.next_pre_version(p)
        if not pre:
            g.note("No next pre-release: the policy has no preRelease, or releases from its stable branch.")
            return
        src = self.policy["from"]
        ref = f"{self.remote}/{src}"
        self.git("fetch", "--quiet", self.remote)
        branch = f"quick-Next{pre}"
        wt = self.base.parent / branch
        self.fresh_worktree(self.base, self.remote, wt, branch, ref)
        if not self.policy["advanceEdge"]:
            self.next_pre_pr(p, pre, ref, branch, wt)
            return
        # The release came through the stable branch: bring it back into the integration branch (already tested there, so
        # no second CI run) and move the version on, in one push.
        sha = self.state.get("merge_sha") or f"{self.remote}/{self.policy['stable']}"
        rules = (g.policy(self.entry).get("commitRules") or {})
        sign = ["-s"] if rules.get("signoff") == "required" else []
        r = subprocess.run(["git", "merge", "--no-edit", *sign, "-m", f"Merge {self.policy['stable']} ({p['tag']}) into {src}", sha],
                           cwd=wt, capture_output=True, text=True)
        if r.returncode:
            subprocess.run(["git", "merge", "--abort"], cwd=wt, capture_output=True)
            raise ReleaseError(f"Merging {p['tag']} back into {src} conflicts: resolve it in {wt} (git merge {sha[:9]}), "
                               f"then run grove release {self.repo} --merge again.\n{(r.stdout + r.stderr).strip()}")
        for f in p["versionFiles"]:  # the plan's own list, read from the source branch: not what the base clone detects now
            if not (wt / f).resolve().is_relative_to(wt.resolve()) or not (wt / f).is_file():
                raise ReleaseError(f"{f} is not a file in {src} (policy release.versionFiles).")
            if set_version(wt / f, pre) is None:
                raise ReleaseError(f"{f} has no version to set (policy release.versionFiles).")
        for c in self.policy["prepare"]:  # the fast check: the lockfile follows the version
            self.shell(c, wt)
        self.git("add", "-A", cwd=wt)
        if self.git("status", "--porcelain", cwd=wt):
            self.git("commit", *sign, "-m", f"Start {pre}", cwd=wt)
        rng = [f"{ref}..HEAD"]
        why = g.commit_rules_refusal(wt, self.repo, rng, base=ref) or g.identity_refusal(wt, self.repo, rng)
        if why:
            raise ReleaseError(why)
        head = self.git("rev-parse", "HEAD", cwd=wt)
        if head == self.git("rev-parse", ref, cwd=wt):
            g.ok(f"{src} -> {pre}: already there")
            return
        pushed = subprocess.run(["git", "push", self.remote, f"{head}:refs/heads/{src}"], cwd=wt, capture_output=True, text=True)
        if pushed.returncode == 0:
            self.save(next_pr="", next_sha=head)
            g.ok(f"{src} <- {p['tag']} merged, and moved to {pre} ({head[:9]}); no PR, no second CI run.")
            return
        # Refused (a protected branch, or it moved on): the same change as a PR, as before.
        g.warn(f"{src} did not take the push ({(pushed.stderr or pushed.stdout).strip().splitlines()[-1:] or ['?']}): opening a PR instead.")
        url = self.branch_pr(self.repo, self.entry, wt, branch, ref, src, f"Start {pre}", f"Start {pre}",
                             f"Merges {self.policy['stable']} back into {src} and moves it to {pre}, after {p['tag']} was released.\n", "next")
        self.save(next_pr=url)
        g.ok(f"{src} -> {pre}: {url or 'already there'}")

    def next_pre_pr(self, p: dict, pre: str, ref: str, branch: str, wt: Path) -> None:
        """The default: a PR into the integration branch that only moves the version."""
        g = self.g
        for f in p["versionFiles"]:  # the plan's own list, read from the source branch: not what the base clone detects now
            if not (wt / f).resolve().is_relative_to(wt.resolve()) or not (wt / f).is_file():
                raise ReleaseError(f"{f} is not a file in {self.policy['from']} (policy release.versionFiles).")
            if set_version(wt / f, pre) is None:
                raise ReleaseError(f"{f} has no version to set (policy release.versionFiles).")
        for c in self.policy["prepare"]:
            self.shell(c, wt)
        url = self.branch_pr(self.repo, self.entry, wt, branch, ref, self.policy["from"], f"Start {pre}", f"Start {pre}",
                             f"Moves {self.policy['from']} to {pre}, after {p['tag']} was released.\n", "next")
        self.save(next_pr=url)
        g.ok(f"{self.policy['from']} -> {pre}: {url or 'already there'}")

    def announce(self, p: dict) -> None:
        g, how = self.g, self.policy["announce"]
        if not how:
            return
        url = self.state.get("release_url") or ""
        pins = [u for u in (self.state.get("downstream") or {}).values() if u]
        if how == "notify":
            mod = g.notify_module()
            try:
                msg = mod.build_message(f"Released {p['tag']} of {self.repo}",
                                        "\n".join([*(f"Pin PR: {u}" for u in pins), *([f"Next: {self.state['next_pr']}"] if self.state.get("next_pr") else [])]),
                                        link=url if url.startswith("http") else "", tag=f"release-{self.repo}")
                mod.send(msg)
                g.ok("Announced through grove notify.")
            except mod.NotifyError as e:  # like grove notify itself: a missing bridge never fails the release
                g.warn(f"The announcement was not sent: {e}")
            return
        notes_file = self.state_path.with_suffix(".notes.md")
        notes_file.write_text(self.state.get("notes") or "", encoding="utf-8")
        env = dict(os.environ, GROVE_RELEASE_REPO=self.repo, GROVE_RELEASE_TAG=p["tag"], GROVE_RELEASE_VERSION=p["version"],
                   GROVE_RELEASE_URL=url, GROVE_RELEASE_NOTES_FILE=str(notes_file), GROVE_RELEASE_PINS="\n".join(pins))
        g.step(f"  $ {how}")
        r = subprocess.run(how, shell=True, cwd=self.base, env=env)
        if r.returncode:
            raise ReleaseError(f"The announce command failed (exit {r.returncode}). Run grove release {self.repo} --merge again to repeat it.")

    # -- plugin steps (opt-in: only plugins the policy names)
    def plugin_step(self, phase: str, p: dict) -> None:
        g = self.g
        names = self.policy["plugins"]
        if not names:
            return
        known = {x["id"]: x for x in g.pack_plugins()}
        for pid in names:
            plug = known.get(pid)
            if plug is None:
                raise ReleaseError(f"The release policy names plugin '{pid}', which the pack does not declare (pack.json \"plugins\").")
            if phase not in plug.get("releaseSteps", {}):
                continue
            key = f"{pid}:{phase}"
            if key in (self.state.get("plugin_steps") or []):
                g.ok(f"plugin {pid} {phase}: done already.")
                continue
            g.step(f"  plugin {pid}: {phase}")
            env = {"GROVE_RELEASE_REPO": self.repo, "GROVE_RELEASE_TAG": p["tag"], "GROVE_RELEASE_VERSION": p["version"],
                   "GROVE_RELEASE_SHA": self.state.get("merge_sha") or "", "GROVE_RELEASE_URL": self.state.get("release_url") or "",
                   "GROVE_RELEASE_PR": self.state.get("pr_url") or ""}
            code = g.run_plugin_release_step(plug, phase, env)
            if code:
                raise ReleaseError(f"Plugin {pid}'s {phase} step failed (exit {code}). Fix it and run grove release {self.repo} --merge again to repeat it.")
            self.save(plugin_steps=[*(self.state.get("plugin_steps") or []), key])

    # -- the whole
    def run(self) -> None:
        dry = bool(getattr(self.a, "dry_run", False))
        if dry:
            self.state = self._load_state()
            self._run_body(dry=True)
            return
        with release_lock(self.g, self.state_path, self.repo):
            self.state = self._load_state()
            self._run_body(dry=False)

    def _run_body(self, dry: bool) -> None:
        g, a = self.g, self.a
        held = {int(x) for x in re.findall(r"\d+", getattr(a, "hold", None) or "")}
        if self.state.get("plan"):
            p = self.state["plan"]
            g.step(f"{'A' if dry else 'Resuming the'} {p['tag']} release of {self.repo}"
                   f"{' is in progress' if dry else ''} (grove release {self.repo} --restart starts over).")
            if dry:
                self.print_plan(p)
                g.note(f"--dry-run: nothing changed. {self.state.get('pr_url') or 'No release PR yet.'}")
                return
        else:
            p = self.plan()
            self.print_plan(p)
            if dry:
                g.note("--dry-run: nothing changed.")
                return
            self.save(plan=p, held=sorted(held), done=[])
        if self.done("prepared"):
            g.ok(f"The release PR is open: {self.state.get('pr_url')}")
        else:
            self.prepare(p, held | set(self.state.get("held", [])))
            self.mark("prepared")
        if not getattr(a, "merge", False):
            g.note(f"Next: grove release {self.repo} --merge (asks before merging, then tags and publishes), or merge the release PR yourself.")
            return
        all_held = held | set(self.state.get("held", []))
        for name, step in (("merged", lambda: self.merge(p, all_held)), ("pluginbefore", lambda: self.plugin_step("before-tag", p)),
                           ("tagged", lambda: self.tag(p)), ("published", lambda: self.publish(p)),
                           ("pluginafter", lambda: self.plugin_step("after-publish", p)), ("downstreams", lambda: self.downstreams(p)), ("nextpre", lambda: self.next_pre(p)),
                           ("announced", lambda: self.announce(p))):
            if self.done(name):
                g.ok(f"{name}: done already.")
                continue
            step()
            self.mark(name)
        g.ok(f"Released {p['tag']} of {self.repo}.")


# --- what a release looks like from outside: grove release --status, grove tui ---------

STEP_TEXT = (("prepared", "open the release PR"), ("merged", "merge the release PR (a person's step)"),
             ("pluginbefore", "plugin steps before the tag"), ("tagged", "tag the merge commit"), ("published", "publish"),
             ("pluginafter", "plugin steps after publishing"), ("downstreams", "pin PRs in the downstream repos"),
             ("nextpre", "the next pre-release"), ("announced", "announce"))


def next_step(state: dict, policy: dict) -> str | None:
    """The step a release in progress waits at, or None when it is all done."""
    skip = set()
    if not policy.get("plugins"):
        skip |= {"pluginbefore", "pluginafter"}
    if not policy.get("downstream"):
        skip.add("downstreams")
    if not policy.get("preRelease") or policy.get("from") == policy.get("stable"):
        skip.add("nextpre")
    if not policy.get("announce"):
        skip.add("announced")
    done = set(state.get("done", []))
    for key, text in STEP_TEXT:
        if key not in done and key not in skip:
            return text
    return None


def unreleased(log: str) -> list[dict]:
    """PRs in `git log --first-parent --format=%s%x1f%b%x1e` output: number and title (a merge commit's title is its body's first line)."""
    out, seen = [], set()
    for rec in log.split("\x1e"):
        subject, _, body = rec.strip("\n").partition("\x1f")
        m = PR_REF_RE.search(subject)
        n = int(m.group(1) or m.group(2)) if m else None
        if n is None or n in seen:
            continue
        seen.add(n)
        title = next((ln.strip() for ln in body.splitlines() if ln.strip()), "") if m.group(1) else re.sub(r"\s*\(#\d+\)\s*$", "", subject)
        out.append({"number": n, "title": title or subject})
    return out


def repo_status(g, repo: str) -> dict:
    """{"repo", "last_tag", "unreleased": [{"number", "title"}], "why": None | what could not be read, "in_progress": None | {"tag", "pr_url", "next"}} for one repo,
    from its local clone and ~/.grove/release/<repo>.json: no network, nothing written."""
    a = type("A", (), {"repo": repo, "version": None, "restart": False})()
    r = Release(g, a)
    src = f"{r.remote}/{r.policy['from']}"
    last = r.last_tag()
    rows, why = [], None
    if not r.git("rev-parse", "--verify", "--quiet", src, check=False):
        why = f"{src} is not there (fetch it, or set the release policy's 'from')"
    else:
        try:
            rows = unreleased(r.git("log", "--first-parent", "--format=%s%x1f%b%x1e", f"{last}..{src}" if last else src))
        except ReleaseError as e:
            why = str(e)
    prog = None
    plan = r.state.get("plan")
    if plan and next_step(r.state, r.policy):
        prog = {"tag": plan.get("tag"), "pr_url": r.state.get("pr_url"), "next": next_step(r.state, r.policy)}
    return {"repo": repo, "last_tag": last, "unreleased": rows, "why": why, "in_progress": prog}


def all_status(g) -> list[dict]:
    """repo_status of every repo with a base clone here; a repo that cannot be read is left out."""
    out = []
    for e in g.load_repos():
        if not (Path(g.DEV_ROOT) / e["name"] / "main" / ".git").exists():
            continue
        try:
            out.append(repo_status(g, e["name"]))
        except (ReleaseError, g.Fail, OSError):
            continue
    return out


def format_status(st: dict) -> str:
    if st.get("why"):
        lines = [f"{st['repo']}: last release {st['last_tag'] or 'none'}, unreleased PRs could not be read: {st['why']}"]
    else:
        lines = [f"{st['repo']}: last release {st['last_tag'] or 'none'}, {len(st['unreleased'])} unreleased PR(s)"]
    lines += [f"  #{x['number']} {x['title']}" for x in st["unreleased"]]
    if st["in_progress"]:
        ip = st["in_progress"]
        lines.append(f"  release {ip['tag']} in progress{' (' + ip['pr_url'] + ')' if ip['pr_url'] else ''}: next, {ip['next']}")
    return "\n".join(lines)


def main(g, a) -> int:
    try:
        if getattr(a, "status", False):
            name = getattr(a, "repo", None)
            if name and not g.find_repo(name):
                raise ReleaseError(f"{name} is not a repo grove manages (grove policy lists them).")
            for st in ([repo_status(g, name)] if name else all_status(g)):
                print(format_status(st))
            return 0
        Release(g, a, load_state=False).run()
    except (ReleaseError, g.Fail) as e:
        print(f"\033[31m{e}\033[0m" if sys.stderr.isatty() else str(e), file=sys.stderr)
        return 1
    return 0
