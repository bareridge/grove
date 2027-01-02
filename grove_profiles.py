"""Brief profiles (--profile, GH-279): reusable agent guardrails and safe
workspace env defaults.

A brief profile is a named file in one of three places, searched in order:
  1. Repo-local: <worktree>/.grove/profiles/ (falling back to <base>/.grove/profiles/;
     skipped for untrusted review-PR<N> checkouts, which resolve from main/pack/user only)
  2. Pack:       <pack>/profiles/ (beside worktree setup profiles/<name>.json)
  3. User:       ~/.config/grove/profiles/ (or $XDG_CONFIG_HOME/grove/profiles/)

Formats:
  - <name>.md: Markdown guardrails/instructions, with optional YAML-subset
    frontmatter (between leading --- lines) for "description" and "env".
  - <name>.json: {"description": "...", "prompt": "..." (or "brief"), "env": {...}}.
    A pack's worktree setup profile (<name>.json with only "worktree"/"description")
    is left to worktree setup and never mistaken for a brief profile; a matching
    <name>.md beside it supplies the brief profile.

Every function that needs grove's globals (PACK_DIR, CONFIG_PATH, Fail, ...)
takes g, the grove module.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
RESERVED_NAMES = frozenset({"none", "null", "readme"})
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_PROFILE_BYTES = 256 * 1024  # 256 KB, matching COPY_MAX
MAX_ENV_VALUE = 4096

# Allowed top-level keys in .md frontmatter and .json brief profiles.
FRONTMATTER_KEYS = ("description", "env")
JSON_KEYS = ("description", "prompt", "brief", "env", "worktree")

# Environment variables a brief profile may never set: dynamic linkers, shell,
# pager, compiler and interpreter hooks, package indexes, grove/herdr/agent/
# account isolation, git/ssh/cloud auth, proxy/TLS overrides, and anything
# named like a secret.
UNSAFE_ENV_PREFIXES = (
    "LD_", "DYLD_", "BASH_FUNC_",
    "GROVE_", "HERDR_",
    "CLAUDE_", "ANTHROPIC_", "OPENCODE_", "CODEX_", "OPENAI_", "AGY_", "GEMINI_", "GOOGLE_",
    "GIT_", "GH_", "GITHUB_", "JIRA_", "ATLASSIAN_", "OP_",
    "AWS_", "AZURE_", "GCP_", "KUBE_", "DOCKER_",
    "SSH_", "SUDO_", "GPG_",
    "NPM_CONFIG_",
)
UNSAFE_ENV_EXACT = {
    "PATH", "HOME", "USERPROFILE", "USER", "LOGNAME", "SHELL", "IFS",
    "ENV", "BASH_ENV", "PROMPT_COMMAND", "ZDOTDIR", "FPATH", "CDPATH",
    "SHELLOPTS", "BASHOPTS", "PS4", "EDITOR", "VISUAL", "PAGER", "LESSOPEN",
    "GCONV_PATH", "LOCPATH", "HOSTALIASES", "RES_OPTIONS", "TMPPREFIX",
    "PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONBREAKPOINT",
    "NODE_OPTIONS", "NODE_PATH",
    "PERL5OPT", "PERL5LIB", "PERLOPT",
    "RUBYOPT", "RUBYLIB",
    "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH",
    "LUA_PATH", "LUA_CPATH", "LUA_INIT",
    "R_PROFILE", "R_ENVIRON",
    "RUSTC_WRAPPER", "PIP_INDEX_URL", "UV_INDEX_URL",
    "KUBECONFIG", "ASKPASS", "VIRTUAL_ENV",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS", "DISPLAY", "WAYLAND_DISPLAY",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "FTP_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS", "NODE_TLS_REJECT_UNAUTHORIZED", "CURL_CA_BUNDLE",
    "SSLKEYLOGFILE", "OPENSSL_CONF",
}
UNSAFE_ENV_NAME_RE = re.compile(
    r"TOKEN|SECRET|PASSW|API_?KEY|PRIVATE|CREDENTIAL|(?:^|_)AUTH(?:_|$)|COOKIE|SESSION",
    re.I,
)


# --- naming & validation ------------------------------------------------------

def is_none_value(value: str) -> bool:
    return value.strip().lower() in ("", "none", "null")


def valid_name(name) -> bool:
    return isinstance(name, str) and bool(NAME_RE.match(name)) and ".." not in name and name.lower() not in RESERVED_NAMES


def check_name(g, name, where: str, *, allow_none: bool = False) -> str | None:
    """Validate a brief profile name, raising g.Fail on invalid values.
    With allow_none, 'none'/'null'/'' returns None (explicitly disabled)."""
    if name is None:
        return None
    if not isinstance(name, str):
        raise g.Fail(f"{where}: brief profile name must be a string, not {json.dumps(name)}.")
    s = name.strip()
    if allow_none and is_none_value(s):
        return None
    if s.lower() == "readme":
        raise g.Fail(f"{where}: {json.dumps(name)} is reserved (README.md documents a profiles directory).")
    if not valid_name(s):
        raise g.Fail(
            f"{where}: {json.dumps(name)} is not a valid brief profile name "
            "(letters, digits, '.', '_' and '-', starting with a letter or digit, no path separators)."
        )
    return s


def env_refusal(g, key: str, value) -> str | None:
    """Why an env entry declared by a brief profile is refused, or None if safe."""
    if not isinstance(key, str) or not ENV_KEY_RE.match(key):
        return f"invalid environment variable name {json.dumps(key)}"
    upper = key.upper()
    if upper in UNSAFE_ENV_EXACT or any(upper.startswith(p) for p in UNSAFE_ENV_PREFIXES):
        return f"{key} is reserved or unsafe for a brief profile"
    if UNSAFE_ENV_NAME_RE.search(key):
        return f"{key} looks like a secret or credential (never store secrets in a profile)"
    if not isinstance(value, str):
        return f"{key}'s value must be a string, not {type(value).__name__}"
    if "\x00" in value or "\r" in value or "\n" in value:
        return f"{key}'s value must be a single line with no NUL or newline characters"
    if len(value) > MAX_ENV_VALUE:
        return f"{key}'s value is {len(value)} characters (max {MAX_ENV_VALUE})"
    for rx in getattr(g, "SECRET_RES", ()):
        if rx.search(value):
            return f"{key}'s value looks like a secret token (never store secrets in a profile)"
    return None


def validate_env(g, raw, where: str) -> dict[str, str]:
    """Validate an env mapping from a brief profile, returning {KEY: value}."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise g.Fail(f'{where}: "env" must be an object mapping variable names to string values.')
    out: dict[str, str] = {}
    for k, v in raw.items():
        why = env_refusal(g, k, v)
        if why:
            raise g.Fail(f"{where}: env entry refused: {why}.")
        out[k] = v
    return out


# --- parsing (.md with optional frontmatter, and .json) -----------------------

def _parse_scalar(raw: str, where: str, lineno: int) -> str:
    """Parse a YAML-subset scalar value: double-quoted, single-quoted, or plain."""
    s = raw.strip()
    if not s:
        return ""
    if s[0] == '"':
        # Find the matching unescaped closing quote; allow trailing # comment only.
        i, escaped = 1, False
        while i < len(s):
            ch = s[i]
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                break
            i += 1
        if i >= len(s) or s[i] != '"':
            raise ValueError(f"{where}:{lineno}: unterminated double-quoted string")
        rest = s[i + 1:].strip()
        if rest and not rest.startswith("#"):
            raise ValueError(f"{where}:{lineno}: unexpected trailing text after quoted string: {rest}")
        try:
            val = json.loads(s[:i + 1])
        except ValueError as e:
            raise ValueError(f"{where}:{lineno}: invalid double-quoted string ({e})") from None
        return str(val)
    if s[0] == "'":
        i = 1
        chars: list[str] = []
        closed = False
        while i < len(s):
            if s[i] == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    chars.append("'")
                    i += 2
                    continue
                closed = True
                i += 1
                break
            chars.append(s[i])
            i += 1
        if not closed:
            raise ValueError(f"{where}:{lineno}: unterminated single-quoted string")
        rest = s[i:].strip()
        if rest and not rest.startswith("#"):
            raise ValueError(f"{where}:{lineno}: unexpected trailing text after quoted string: {rest}")
        return "".join(chars)
    # Plain unquoted scalar: strip an inline comment preceded by whitespace.
    m = re.search(r"\s+#", s)
    if m:
        s = s[:m.start()]
    return s.strip()


def _parse_frontmatter(g, text: str, path: Path) -> tuple[dict, str]:
    """Split optional leading --- frontmatter from Markdown body.
    Returns (meta_dict, body_text)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end = idx
            break
    if end is None:
        raise g.Fail(f"{path}: frontmatter starts with '---' on line 1 but has no closing '---'.")
    meta: dict = {}
    env: dict[str, str] = {}
    in_env = False
    for idx in range(1, end):
        lineno = idx + 1
        line = lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if indent > 0:
            if not in_env:
                raise g.Fail(f"{path}:{lineno}: unexpected indentation in frontmatter.")
            if ":" not in stripped:
                raise g.Fail(f"{path}:{lineno}: expected 'KEY: value' inside frontmatter env block.")
            k, _, raw_v = stripped.partition(":")
            k = k.strip()
            if k in env:
                raise g.Fail(f"{path}:{lineno}: duplicate env key {json.dumps(k)} in frontmatter.")
            try:
                env[k] = _parse_scalar(raw_v, str(path), lineno)
            except ValueError as e:
                raise g.Fail(str(e)) from None
            continue
        in_env = False
        if ":" not in stripped:
            raise g.Fail(f"{path}:{lineno}: expected 'key: value' in frontmatter.")
        k, _, raw_v = stripped.partition(":")
        k = k.strip()
        if k not in FRONTMATTER_KEYS:
            raise g.Fail(
                f"{path}:{lineno}: unknown frontmatter key {json.dumps(k)} "
                f"(allowed: {', '.join(FRONTMATTER_KEYS)})."
            )
        if k == "description":
            try:
                meta["description"] = _parse_scalar(raw_v, str(path), lineno)
            except ValueError as e:
                raise g.Fail(str(e)) from None
        elif k == "env":
            val = raw_v.strip()
            if not val or val.startswith("#"):
                in_env = True
            elif val.startswith("{"):
                try:
                    parsed = json.loads(val)
                except ValueError as e:
                    raise g.Fail(f"{path}:{lineno}: invalid JSON for frontmatter env ({e}).") from None
                if not isinstance(parsed, dict):
                    raise g.Fail(f"{path}:{lineno}: frontmatter env must be a mapping.")
                for ek, ev in parsed.items():
                    env[ek] = ev
            else:
                raise g.Fail(f"{path}:{lineno}: frontmatter 'env:' expects indented 'KEY: value' lines or a JSON object.")
    if env:
        meta["env"] = env
    body = "\n".join(lines[end + 1:])
    return meta, body


def _read_text_limited(g, path: Path) -> str:
    try:
        size = path.stat().st_size
    except OSError as e:
        raise g.Fail(f"{path} could not be read: {e}") from None
    if size > MAX_PROFILE_BYTES:
        raise g.Fail(f"{path} is {size // 1024} KB, over the {MAX_PROFILE_BYTES // 1024} KB limit for a brief profile.")
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise g.Fail(f"{path} could not be read: {e}") from None


def _load_json_brief(g, path: Path) -> dict | None:
    """Load a .json brief profile. Returns None if it is a worktree-setup-only
    JSON profile (has only worktree/description, no prompt/brief/env)."""
    raw_text = _read_text_limited(g, path)
    try:
        data = json.loads(raw_text)
    except ValueError as e:
        raise g.Fail(f"{path} could not be read: {e}") from None
    if not isinstance(data, dict):
        raise g.Fail(f"{path}: a brief profile JSON file must be an object.")
    has_brief_fields = any(k in data for k in ("prompt", "brief", "env"))
    if not has_brief_fields and "worktree" in data:
        return None  # worktree setup profile (profiles/<name>.json), not a brief profile
    unknown = [k for k in data if k not in JSON_KEYS]
    if unknown:
        raise g.Fail(
            f"{path}: unknown brief profile key(s): {', '.join(unknown)} "
            f"(allowed: {', '.join(JSON_KEYS)})."
        )
    if "prompt" in data and "brief" in data:
        raise g.Fail(f'{path}: set "prompt" or "brief", not both.')
    body_raw = data.get("prompt") if "prompt" in data else data.get("brief")
    if body_raw is not None and not isinstance(body_raw, str):
        raise g.Fail(f'{path}: "prompt" must be a string.')
    desc = data.get("description", "")
    if desc is not None and not isinstance(desc, str):
        raise g.Fail(f'{path}: "description" must be a string.')
    env = validate_env(g, data.get("env"), str(path))
    return {
        "description": (desc or "").strip(),
        "body": (body_raw or "").strip(),
        "env": env,
    }


def _load_from_dir(g, directory: Path, source_label: str, name: str) -> tuple[dict | None, Path | None]:
    """Try loading brief profile <name> from one search directory.
    Returns (profile_dict, worktree_only_json_path)."""
    md_path = directory / f"{name}.md"
    json_path = directory / f"{name}.json"
    has_md = md_path.is_file()
    has_json = json_path.is_file()
    if not has_md and not has_json:
        return None, None

    if has_md:
        meta, body = _parse_frontmatter(g, _read_text_limited(g, md_path), md_path)
        env = validate_env(g, meta.get("env"), str(md_path))
        desc = (meta.get("description") or "").strip()
        body = body.strip()
        # Optional sidecar <name>.json in the same directory: ignore worktree-only
        # JSON, merge env if sidecar defines env without duplicate brief text.
        if has_json:
            side = _load_json_brief(g, json_path)
            if side is not None:
                if side["body"] and body:
                    raise g.Fail(f"{directory}: both {md_path.name} and {json_path.name} define brief text.")
                if not body:
                    body = side["body"]
                if not desc:
                    desc = side["description"]
                if side["env"]:
                    env = {**side["env"], **env}  # frontmatter wins over sidecar on same key
        if not body and not env:
            raise g.Fail(f'Brief profile "{name}" at {md_path} is empty (no prompt text and no env).')
        return {
            "name": name,
            "path": md_path,
            "source": source_label,
            "description": desc,
            "body": body,
            "env": env,
        }, None

    # JSON only
    parsed = _load_json_brief(g, json_path)
    if parsed is None:
        return None, json_path  # worktree-setup-only JSON
    if not parsed["body"] and not parsed["env"]:
        raise g.Fail(f'Brief profile "{name}" at {json_path} is empty (no prompt text and no env).')
    return {
        "name": name,
        "path": json_path,
        "source": source_label,
        "description": parsed["description"],
        "body": parsed["body"],
        "env": parsed["env"],
    }, None


# --- search directories & discovery -------------------------------------------

_FALLBACK_REVIEW_RE = re.compile(r"^review-PR([1-9][0-9]*)$", re.I)


def is_review_checkout(g, worktree: Path | None) -> bool:
    """True when worktree is a read-only PR review checkout (review-PR<N>),
    whose files come from an untrusted PR and must never supply brief profiles."""
    if worktree is None:
        return False
    rx = getattr(g, "REVIEW_RE", None) or _FALLBACK_REVIEW_RE
    if rx.match(worktree.name):
        return True
    try:
        return bool(rx.match(Path(os.path.realpath(worktree)).name))
    except OSError:
        return False


def user_profiles_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "grove" / "profiles"


def search_dirs(g, repo: str | None = None, worktree: Path | None = None) -> list[tuple[str, Path]]:
    """Ordered (source_label, directory) pairs to search for brief profiles."""
    dirs: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def add(label: str, d: Path) -> None:
        key = os.path.normcase(os.path.realpath(d)) if d.exists() else os.path.normcase(os.path.abspath(str(d)))
        if key not in seen:
            seen.add(key)
            dirs.append((label, d))

    if worktree is not None and not is_review_checkout(g, worktree):
        add("repo", worktree / ".grove" / "profiles")
    if repo:
        base = g.repo_root(repo) / "main"
        add("repo", base / ".grove" / "profiles")
    add("pack", g.PROFILES_DIR)
    add("user", user_profiles_dir())
    return dirs


def available_profiles(g, repo: str | None = None, worktree: Path | None = None) -> list[dict]:
    """List discoverable brief profiles (highest-priority definition per name).
    Worktree-setup-only JSON files are skipped; unreadable/invalid files are ignored here."""
    found: dict[str, dict] = {}
    for label, d in search_dirs(g, repo, worktree):
        if not d.is_dir():
            continue
        names: set[str] = set()
        for pat in ("*.md", "*.json"):
            for p in sorted(d.glob(pat)):
                if p.is_file() and valid_name(p.stem):
                    names.add(p.stem)
        for name in sorted(names):
            if name in found:
                continue
            try:
                prof, _ = _load_from_dir(g, d, label, name)
            except g.Fail:
                continue
            if prof is not None:
                found[name] = prof
    return [found[k] for k in sorted(found)]


def resolve_profile(g, name: str, repo: str | None = None, worktree: Path | None = None) -> dict:
    """Resolve a named brief profile across repo -> pack -> user directories.
    Raises g.Fail if missing or invalid."""
    name = check_name(g, name, "--profile")
    worktree_only: Path | None = None
    dirs = search_dirs(g, repo, worktree)
    for label, d in dirs:
        if not d.is_dir():
            continue
        prof, wt_only = _load_from_dir(g, d, label, name)
        if prof is not None:
            return prof
        if wt_only is not None and worktree_only is None:
            worktree_only = wt_only
    have = [p["name"] for p in available_profiles(g, repo, worktree)]
    where = ", ".join(str(d) for _, d in dirs)
    extra = (f" ({worktree_only} is a worktree setup profile with no brief prompt or env)" if worktree_only else "")
    hint = f" Available: {', '.join(have)}." if have else ""
    raise g.Fail(f'Brief profile "{name}" not found in {where}{extra}.{hint}')


# --- worktree record (grove-profile beside grove-agent / grove-mode) ----------

def profile_record(path: Path) -> Path | None:
    """grove-profile in the worktree's own git folder, beside grove-mode."""
    dot = path / ".git"
    try:
        if dot.is_dir():
            return dot / "grove-profile"
        line = dot.read_text(encoding="utf-8").strip() if dot.is_file() else ""
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    gitdir = Path(line[len("gitdir:"):].strip())
    return (gitdir if gitdir.is_absolute() else path / gitdir) / "grove-profile"


def recorded_profile(path: Path) -> str | None:
    f = profile_record(path)
    try:
        name = f.read_text(encoding="utf-8").strip() if f and f.is_file() else ""
    except OSError:
        return None
    return name if valid_name(name) else None


def record_profile(g, path: Path, name: str | None) -> None:
    f = profile_record(path)
    try:
        if f and name:
            f.write_text(name + "\n", encoding="utf-8")
        elif f and f.is_file():
            f.unlink()
    except OSError as e:
        g.warn(f"could not record {path}'s brief profile ({name}): {e}")


# --- default brief profile lookup (config.json & repo policy) -----------------

def config_brief_profiles(g, *, strict: bool = False) -> tuple[str | None, dict[str, str | None]]:
    """Read config.json's "briefProfile" (global default) and "briefProfiles"
    ({repo_lower: name | None, "*": name | None}). With strict=True, raises
    g.Fail on malformed entries; with strict=False, ignores unreadable config."""
    try:
        data = g.config_data() if strict else (g.read_json(g.CONFIG_PATH) if g.CONFIG_PATH.is_file() else {})
    except Exception:  # noqa: BLE001
        if strict:
            raise
        return None, {}
    if not isinstance(data, dict):
        return None, {}

    global_raw = data.get("briefProfile")
    global_name: str | None = None
    if global_raw is not None:
        if strict:
            global_name = check_name(g, global_raw, f'{g.CONFIG_PATH}: "briefProfile"', allow_none=True)
        elif isinstance(global_raw, str) and valid_name(global_raw.strip()) and not is_none_value(global_raw):
            global_name = global_raw.strip()

    raw_map = data.get("briefProfiles")
    by_repo: dict[str, str | None] = {}
    if raw_map is not None:
        if not isinstance(raw_map, dict):
            if strict:
                raise g.Fail(f'{g.CONFIG_PATH}: "briefProfiles" must be a map of repo name (or "*") to brief profile name.')
            return global_name, {}
        for k, v in raw_map.items():
            if not isinstance(k, str) or not k.strip():
                if strict:
                    raise g.Fail(f'{g.CONFIG_PATH}: "briefProfiles" keys must be repo names or "*".')
                continue
            if v is None:
                by_repo[k.lower()] = None
            elif strict:
                by_repo[k.lower()] = check_name(g, v, f'{g.CONFIG_PATH}: briefProfiles[{json.dumps(k)}]', allow_none=True)
            elif isinstance(v, str):
                s = v.strip()
                by_repo[k.lower()] = None if is_none_value(s) else (s if valid_name(s) else None)
    return global_name, by_repo


def policy_brief_profile(g, repo: str) -> tuple[str | None, str | None]:
    """Read repo's policy "briefProfile" with no side effects (never seeds
    repos.local.json). Returns (profile_name, source_label) or (None, None)."""
    for path, label in ((g.REPOS_LOCAL_PATH, "repos.local.json"), (g.REPOS_PATH, "repos.json"), (g.CONFIG_PATH, "config.json")):
        try:
            items = g.read_json(path).get("repos") if path.is_file() else None
        except Exception:  # noqa: BLE001
            items = None
        for e in items if isinstance(items, list) else []:
            if isinstance(e, dict) and str(e.get("name", "")).lower() == repo.lower() and "briefProfile" in e:
                v = e["briefProfile"]
                if v is None:
                    return None, None
                if isinstance(v, str) and valid_name(v.strip()) and not is_none_value(v):
                    return v.strip(), label
                return None, None
    return None, None


def default_profile_for_repo(g, repo: str, *, strict: bool = False) -> tuple[str | None, str | None]:
    """Effective default brief profile for repo from config.json and repo policy:
    1. config.json briefProfiles[repo] (including explicit null/none to opt out)
    2. repo policy briefProfile (repos.local.json -> repos.json)
    3. config.json briefProfiles["*"] or config.json briefProfile
    Returns (name, where) or (None, None)."""
    global_name, by_repo = config_brief_profiles(g, strict=strict)
    key = repo.lower()
    if key in by_repo:
        return (by_repo[key], "config.json") if by_repo[key] else (None, None)
    pol_name, pol_where = policy_brief_profile(g, repo)
    if pol_name:
        return pol_name, pol_where
    if "*" in by_repo:
        return (by_repo["*"], "config.json") if by_repo["*"] else (None, None)
    if global_name:
        return global_name, "config.json"
    return None, None


def effective_profile_name(g, repo: str, asked: str | None = None, worktree: Path | None = None,
                           *, use_recorded: bool = False, strict: bool = True) -> str | None:
    """Choose the brief profile name for a command:
    1. explicit CLI --profile (<name>, or 'none' to disable)
    2. worktree's recorded grove-profile (when use_recorded=True, e.g. open / helper)
    3. per-repo / global default from config.json & repo policy"""
    if asked is not None:
        return check_name(g, asked, "--profile", allow_none=True)
    if use_recorded and worktree is not None:
        if rec := recorded_profile(worktree):
            return rec
    name, _ = default_profile_for_repo(g, repo, strict=strict)
    return name


# --- brief composition & env merging ------------------------------------------

def compose_brief(profile: dict | None, body: str | None) -> str:
    """Compose profile body cleanly ahead of task/prompt text."""
    p_body = (profile.get("body") or "").strip() if profile else ""
    t_body = (body or "").strip()
    if p_body and t_body:
        return f"{p_body}\n\n---\n\n{t_body}"
    return p_body or t_body


def profile_env_list(profile: dict | None, reserved: list[str] | None = None) -> list[str]:
    """KEY=VALUE list for herdr --env, omitting any key already set by reserved
    (account / agent / helper env) so grove's own env always wins."""
    if not profile or not profile.get("env"):
        return []
    taken = {kv.partition("=")[0].upper() for kv in (reserved or []) if "=" in kv}
    return [f"{k}={v}" for k, v in profile["env"].items() if k.upper() not in taken]


# --- grove policy display -----------------------------------------------------

def show_policy_brief_profiles(g, repos: list[dict]) -> None:
    """Print active default brief profiles and discovered profiles for `grove policy`.
    Prints nothing when no brief profile is configured and none is found on disk."""
    global_name, by_repo = config_brief_profiles(g, strict=True)
    all_known = {r["name"].lower() for r in g.load_repos()}
    for k in by_repo:
        if k != "*" and k not in all_known:
            g.warn_once(f'{g.CONFIG_PATH}: briefProfiles names {k}, which is not a repo here, so it applies to nothing.')
    active_rows: list[list[str]] = []
    discovered: dict[str, dict] = {}

    for r in repos:
        rname = r["name"]
        name, src = default_profile_for_repo(g, rname, strict=True)
        if name:
            # Resolve to verify syntax/env and show source path + env defaults.
            dirs = search_dirs(g, rname)
            resolved = None
            wt_only = None
            for label, d in dirs:
                if not d.is_dir():
                    continue
                prof, wto = _load_from_dir(g, d, label, name)
                if prof is not None:
                    resolved = prof
                    break
                if wto is not None and wt_only is None:
                    wt_only = wto
            if resolved is not None:
                env_str = ", ".join(f"{k}={v}" for k, v in resolved["env"].items()) if resolved["env"] else "-"
                active_rows.append([rname, name, src or "-", f"{resolved['source']}: {resolved['path']}", env_str])
            else:
                why = "worktree setup only" if wt_only else "not found"
                g.warn(f'{rname}: default brief profile "{name}" ({src}) was {why}.')
                active_rows.append([rname, name, src or "-", f"({why})", "-"])
        for prof in available_profiles(g, rname):
            discovered.setdefault(f"{prof['source']}:{prof['path']}", prof)

    # Also check pack/user profiles when repos is empty or no repo matched.
    for prof in available_profiles(g):
        discovered.setdefault(f"{prof['source']}:{prof['path']}", prof)

    if not active_rows and not discovered and not global_name and not by_repo:
        return

    print()
    g.step(f"Brief profiles: repo .grove/profiles/, pack {g.PROFILES_DIR}, user {user_profiles_dir()}")
    if active_rows:
        g.table(["REPO", "PROFILE", "DEFAULT FROM", "RESOLVED", "ENV"], active_rows)
    if discovered:
        items = []
        for prof in sorted(discovered.values(), key=lambda p: (p["name"], p["source"])):
            env_keys = ", ".join(prof["env"]) if prof["env"] else ""
            items.append(f"{prof['name']} ({prof['source']}" + (f"; env: {env_keys}" if env_keys else "") + ")")
        print("  available: " + ", ".join(items))
