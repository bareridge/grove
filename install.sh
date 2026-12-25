#!/usr/bin/env bash
# Grove: one-command setup for Linux, WSL and macOS. See --help.
#
#   curl -fsSL https://raw.githubusercontent.com/bareridge/grove/main/install.sh | bash -s -- <pack>
#
# The whole body is in main(), called on the last line, so a download cut short runs nothing.
set -euo pipefail

ENGINE_URL="https://github.com/bareridge/grove.git"
MOBILE_URL="https://github.com/bareridge/grove-mobile"
SUDO=""
APT_UPDATED=""
DRY=0

usage() {
  cat <<'USAGE'
Grove: one-command setup for Linux, WSL and macOS.

  curl -fsSL https://raw.githubusercontent.com/bareridge/grove/main/install.sh | bash -s -- <pack>
  ./install.sh <pack>

<pack> is your pack's repo: owner/name, or a git URL. It is cloned to <dev>/<name>/main
(dev is ~/dev, or --dev). With no <pack> it asks. Installs what is missing (git, gh, uv,
Claude Code), signs in to GitHub, installs the grove command, runs `grove setup install`,
then says how to use it and points to Grove Mobile (with a QR code).

The engine is the newest vX.Y.Z release, unless the pack's pack.json has "engine":
{"tag": "vX.Y.Z"} (held at that tag) or {"channel": "edge"} (the newest edge release).

Options: --dev <folder>   --engine-url <url>   --no-claude   --dry-run   -h|--help
Safe to run again: every step checks first and skips what is done.
USAGE
}

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
run()  { if [ "$DRY" = 1 ]; then echo "  [dry-run] $*"; else "$@"; fi; }

# A prompt that works under `curl | bash`, where stdin is the script.
ask() {
  local prompt="$1" default="${2:-}" reply=""
  if [ -r /dev/tty ] && [ "$DRY" = 0 ]; then
    read -r -p "$prompt${default:+ [$default]}: " reply </dev/tty || true
  fi
  printf '%s' "${reply:-$default}"
}

# Installs read nothing from stdin: under `curl | bash` that is the rest of this script.
pkg_install() {  # pkg_install <apt name> <brew name> <pacman name> <dnf name>
  if have apt-get; then
    if [ -z "$APT_UPDATED" ]; then run $SUDO apt-get update </dev/null; APT_UPDATED=1; fi
    run $SUDO apt-get install -y "$1" </dev/null
  elif have brew; then run brew install "$2" </dev/null
  elif have pacman; then run $SUDO pacman -S --noconfirm "$3" </dev/null
  elif have dnf; then run $SUDO dnf install -y "$4" </dev/null
  elif [ "$DRY" = 1 ]; then echo "  [dry-run] install $1 with your package manager"
  else die "no package manager I know (apt, brew, pacman, dnf): install $1 yourself and run this again"
  fi
}

ensure_path() { case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac; }

# What pack.json's "engine" asks for: "tag <t>" or "channel <c>", else nothing.
engine_setting() {  # engine_setting <pack.json>
  [ -f "$1" ] || return 0
  local py=""
  if have python3; then py="python3"; elif have uv; then py="uv run --no-project python"; else return 0; fi
  $py -c '
import json, sys
try:
    e = json.load(open(sys.argv[1], encoding="utf-8-sig")).get("engine") or {}
except Exception:
    sys.exit(0)
if isinstance(e, dict):
    if isinstance(e.get("tag"), str) and e["tag"].strip():
        print("tag", e["tag"].strip())
    elif isinstance(e.get("channel"), str) and e["channel"].strip():
        print("channel", e["channel"].strip())
' "$1" </dev/null 2>/dev/null || true
}

# The release to check out, as `grove update` would: the pack's "engine" wins ({"tag"} is
# held, {"channel": "edge"} is the edge tag at origin/edge's head, else the newest edge
# tag the newest release does not contain); otherwise the newest vX.Y.Z, never a -edge pre-release.
pick_engine_ref() {  # pick_engine_ref <engine repo> <pack.json>
  local repo="$1" kind="" val="" head tags t stable
  read -r kind val <<<"$(engine_setting "$2")" || true
  if [ "$kind" = tag ]; then printf '%s\n' "$val"; return 0; fi
  if [ "$kind" = channel ] && [ "$val" = edge ]; then
    head="$(git -C "$repo" rev-parse --verify -q origin/edge 2>/dev/null || true)"
    tags="$(git -C "$repo" tag --list 'v[0-9]*' --sort=-v:refname | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+-edge\.[0-9]+$' || true)"
    if [ -n "$head" ]; then
      for t in $tags; do
        if [ "$(git -C "$repo" rev-parse "$t^{commit}")" = "$head" ]; then printf '%s\n' "$t"; return 0; fi
      done
    fi
    # No tag at the head: the newest edge tag the newest release does not already contain
    # (old v1.3.0-edge.* tags sort above v1.2.x-edge.N but predate v1.2.3).
    stable="$(git -C "$repo" tag --list 'v[0-9]*' --sort=-v:refname | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | head -n1 || true)"
    for t in $tags; do
      if [ -z "$stable" ] || ! git -C "$repo" merge-base --is-ancestor "$t" "$stable" 2>/dev/null; then printf '%s\n' "$t"; return 0; fi
    done
    printf '%s\n' "$tags" | head -n1
    return 0
  fi
  git -C "$repo" tag --list 'v[0-9]*' --sort=-v:refname | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | head -n1 || true
}

# The engine checkout: cloned and put at the chosen release when missing; when it is there,
# put at the pack's "engine" release again (a second run must not leave the wrong version),
# unless it has local changes, which are left alone. With no "engine" in pack.json an existing
# checkout is the pack's own (a submodule pinned by the pack) and is not touched.
ensure_engine() {  # ensure_engine <engine dir> <pack.json>
  local dir="$1" pj="$2" ref
  if [ "$DRY" = 1 ]; then
    say "Putting the engine at its release in $dir"
    echo "  [dry-run] git clone $ENGINE_URL $dir (or, if it is there, fetch and check out the release)"
    return 0
  fi
  if [ ! -f "$dir/grove.py" ]; then
    # A pack that follows a release channel has a gitignored grove/ clone: make it.
    say "Cloning the engine to $dir"
    git clone "$ENGINE_URL" "$dir"
  elif [ -z "$(engine_setting "$pj")" ]; then
    echo "  the engine is already at $dir (the pack's own; left as it is)"
    return 0
  elif [ -n "$(git -C "$dir" status --porcelain 2>/dev/null)" ]; then
    warn "$dir has local changes: leaving the engine as it is (commit or stash them, then run this again to move it to the pack's release)"
    return 0
  else
    say "Checking the engine's release in $dir"
    git -C "$dir" fetch --tags --quiet origin || warn "could not fetch the engine's releases: using the ones already here"
  fi
  ref="$(pick_engine_ref "$dir" "$pj")"
  if [ -n "$ref" ]; then
    git -C "$dir" checkout --quiet "$ref" || die "could not check out the engine release $ref in $dir"
  fi
}

main() {
  local DEV="${GROVE_DEV_ROOT:-$HOME/dev}" PACK="" WANT_CLAUDE=1
  while [ $# -gt 0 ]; do
    case "$1" in
      --dev) DEV="${2:?--dev needs a folder}"; shift 2 ;;
      --engine-url) ENGINE_URL="${2:?--engine-url needs a url}"; shift 2 ;;
      --no-claude) WANT_CLAUDE=0; shift ;;
      --dry-run) DRY=1; shift ;;
      -h|--help) usage; return 0 ;;
      -*) echo "unknown option: $1" >&2; return 2 ;;
      *) [ -z "$PACK" ] || { echo "one pack only" >&2; return 2; }; PACK="$1"; shift ;;
    esac
  done

  if [ "$(id -u)" != 0 ] && have sudo; then SUDO="sudo"; fi
  ensure_path

  # --- the pack ---
  if [ -z "$PACK" ]; then
    PACK="$(ask "Your pack's repo (owner/name or a git URL)")"
    [ -n "$PACK" ] || die "a pack is needed: ./install.sh <owner/name>. A pack holds your repos and conventions (see examples/pack in the engine)."
  fi
  local PACK_URL
  case "$PACK" in
    *://*|git@*) PACK_URL="$PACK" ;;
    */*) PACK_URL="https://github.com/$PACK.git" ;;
    *) die "pack: give owner/name or a git URL, not '$PACK'" ;;
  esac
  local PACK_NAME PACK_DIR ENGINE_DIR
  PACK_NAME="$(basename "${PACK_URL%.git}")"
  PACK_DIR="$DEV/$PACK_NAME/main"
  ENGINE_DIR="$PACK_DIR/grove"

  # --- requirements ---
  say "Checking requirements"
  have git  || { say "Installing git";  pkg_install git git git git; }
  have curl || { say "Installing curl"; pkg_install curl curl curl curl; }
  if ! have gh; then
    say "Installing the GitHub CLI"
    if have apt-get && [ "$DRY" = 0 ]; then
      $SUDO apt-get update </dev/null && APT_UPDATED=1
      if ! apt-cache show gh >/dev/null 2>&1; then
        warn "gh is not in your apt sources: see https://github.com/cli/cli/blob/trunk/docs/install_linux.md"
        die "install gh, then run this again"
      fi
    fi
    pkg_install gh gh github-cli gh
  fi
  if ! have uv; then
    say "Installing uv"
    if [ "$DRY" = 1 ]; then echo "  [dry-run] curl -LsSf https://astral.sh/uv/install.sh | sh"
    else curl -LsSf https://astral.sh/uv/install.sh | sh; fi
    ensure_path
  fi
  if [ "$WANT_CLAUDE" = 1 ] && ! have claude; then
    say "Installing Claude Code"
    if [ "$DRY" = 1 ]; then echo "  [dry-run] curl -fsSL https://claude.ai/install.sh | bash"
    else curl -fsSL https://claude.ai/install.sh | bash || warn "Claude Code did not install; see https://claude.com/claude-code"; fi
    ensure_path
  fi

  # --- GitHub and git identity ---
  if [ "$DRY" = 0 ]; then
    if ! gh auth status >/dev/null 2>&1; then
      say "Signing in to GitHub (a browser or a code will be offered)"
      [ -r /dev/tty ] || die "gh is not signed in and there is no terminal to do it: run 'gh auth login' and try again"
      gh auth login </dev/tty
    fi
    gh auth setup-git
    if [ -z "$(git config --global user.name || true)" ]; then
      git config --global user.name "$(ask "Your name for commits")"
    fi
    if [ -z "$(git config --global user.email || true)" ]; then
      git config --global user.email "$(ask "Your email for commits")"
    fi
  else
    echo "  [dry-run] gh auth login (if needed); gh auth setup-git; git identity if unset"
  fi

  # --- the pack and the engine ---
  say "Cloning the pack to $PACK_DIR"
  if [ -d "$PACK_DIR/.git" ]; then
    echo "  already there"
  else
    run mkdir -p "$(dirname "$PACK_DIR")"
    run git clone --recurse-submodules "$PACK_URL" "$PACK_DIR"
  fi

  ensure_engine "$ENGINE_DIR" "$PACK_DIR/pack.json"

  # --- install ---
  say "Installing the grove command"
  run uv tool install --editable "$ENGINE_DIR" --constraints "$ENGINE_DIR/constraints.txt"
  ensure_path
  run uv tool update-shell >/dev/null 2>&1 || true

  say "Setting up this machine"
  if [ "$DRY" = 1 ]; then echo "  [dry-run] grove setup install"; else grove setup install </dev/null; fi

  # --- what next ---
  printf '\n\033[1;32mGrove is installed.\033[0m\n'
  cat <<EOF

  Open a new shell (so \`grove\` is on PATH), then:

    grove tui                       the live board of your worktrees
    grove new-quick <repo> <Name>   start a change in its own worktree
    grove new-ticket <repo> <id>    start a ticket
    grove setup status              check this machine any time
    grove update                    take a new engine release

  In Claude Code, /start-ticket, /finish-ticket and /remove do the same.

  Grove Mobile runs your agents from your phone and sends you a note when one
  needs you. Scan this to open it:

EOF
  if have qrencode; then
    qrencode -t ANSIUTF8 "$MOBILE_URL" || true
  elif have uvx && [ "$DRY" = 0 ]; then
    uvx --quiet --from qrcode python -c 'import qrcode,sys; q=qrcode.QRCode(border=1); q.add_data(sys.argv[1]); q.print_ascii(invert=True)' "$MOBILE_URL" 2>/dev/null || true
  fi
  echo
  echo "  $MOBILE_URL"
  echo
}

[ -n "${GROVE_INSTALL_SOURCE_ONLY:-}" ] || main "$@"
