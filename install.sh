#!/usr/bin/env bash
# Grove: one-command setup for Linux, WSL and macOS.
#
#   curl -fsSL https://raw.githubusercontent.com/bareridge/grove/main/install.sh | bash -s -- <pack>
#   ./install.sh <pack>            # from a checkout of the engine
#
# <pack> is your pack's repo: owner/name, or a git URL. It is cloned to
# <dev>/<name>/main (dev is ~/dev, or --dev). With no <pack> it asks.
# Installs what is missing (git, gh, uv, Claude Code), signs in to GitHub, installs the
# grove command, runs `grove setup install`, then says how to use it and points to Grove Mobile.
#
# Options: --dev <folder>   --engine-url <url>   --no-claude   --dry-run   -h|--help
# Safe to run again: every step checks first and skips what is done.
set -euo pipefail

ENGINE_URL="https://github.com/bareridge/grove.git"
MOBILE_URL="https://github.com/bareridge/grove-mobile"
DEV="${GROVE_DEV_ROOT:-$HOME/dev}"
PACK=""
WANT_CLAUDE=1
DRY=0

usage() { sed -n "2,15p" "${BASH_SOURCE[0]}" | sed "s/^# \{0,1\}//"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --dev) DEV="${2:?--dev needs a folder}"; shift 2 ;;
    --engine-url) ENGINE_URL="${2:?--engine-url needs a url}"; shift 2 ;;
    --no-claude) WANT_CLAUDE=0; shift ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) [ -z "$PACK" ] || { echo "one pack only" >&2; exit 2; }; PACK="$1"; shift ;;
  esac
done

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

SUDO=""
if [ "$(id -u)" != 0 ] && have sudo; then SUDO="sudo"; fi

pkg_install() {  # pkg_install <apt name> <brew name> <pacman name> <dnf name>
  if have apt-get; then run $SUDO apt-get install -y "$1"
  elif have brew; then run brew install "$2"
  elif have pacman; then run $SUDO pacman -S --noconfirm "$3"
  elif have dnf; then run $SUDO dnf install -y "$4"
  elif [ "$DRY" = 1 ]; then echo "  [dry-run] install $1 with your package manager"
  else die "no package manager I know (apt, brew, pacman, dnf): install $1 yourself and run this again"
  fi
}

ensure_path() { case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac; }
ensure_path

# --- the pack ---------------------------------------------------------------
if [ -z "$PACK" ]; then
  PACK="$(ask "Your pack's repo (owner/name or a git URL)")"
  [ -n "$PACK" ] || die "a pack is needed: ./install.sh <owner/name>. A pack holds your repos and conventions (see examples/pack in the engine)."
fi
case "$PACK" in
  *://*|git@*) PACK_URL="$PACK" ;;
  */*) PACK_URL="https://github.com/$PACK.git" ;;
  *) die "pack: give owner/name or a git URL, not '$PACK'" ;;
esac
PACK_NAME="$(basename "${PACK_URL%.git}")"
PACK_DIR="$DEV/$PACK_NAME/main"

# --- requirements -----------------------------------------------------------
say "Checking requirements"
have git  || { say "Installing git";  pkg_install git git git git; }
have curl || { say "Installing curl"; pkg_install curl curl curl curl; }
if ! have gh; then
  say "Installing the GitHub CLI"
  if have apt-get && ! apt-cache show gh >/dev/null 2>&1; then
    warn "gh is not in your apt sources: see https://github.com/cli/cli/blob/trunk/docs/install_linux.md"
    die "install gh, then run this again"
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

# --- GitHub and git identity ------------------------------------------------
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

# --- the pack and the engine ------------------------------------------------
say "Cloning the pack to $PACK_DIR"
if [ -d "$PACK_DIR/.git" ]; then
  echo "  already there"
else
  run mkdir -p "$(dirname "$PACK_DIR")"
  run git clone --recurse-submodules "$PACK_URL" "$PACK_DIR"
fi

ENGINE_DIR="$PACK_DIR/grove"
if [ "$DRY" = 1 ] || [ ! -f "$ENGINE_DIR/grove.py" ]; then
  # A pack that follows a release channel has a gitignored grove/ clone: make it,
  # at the newest release tag.
  say "Cloning the engine to $ENGINE_DIR"
  run git clone "$ENGINE_URL" "$ENGINE_DIR"
  if [ "$DRY" = 0 ]; then
    latest="$(git -C "$ENGINE_DIR" tag --list 'v[0-9]*' --sort=-v:refname | head -n1)"
    [ -z "$latest" ] || git -C "$ENGINE_DIR" checkout --quiet "$latest"
  fi
fi

# --- install ----------------------------------------------------------------
say "Installing the grove command"
run uv tool install --editable "$ENGINE_DIR" --constraints "$ENGINE_DIR/constraints.txt"
ensure_path
run uv tool update-shell >/dev/null 2>&1 || true

say "Setting up this machine"
if [ "$DRY" = 1 ]; then echo "  [dry-run] grove setup install"; else grove setup install; fi

# --- what next --------------------------------------------------------------
cat <<EOF

$(printf '\033[1;32m')Grove is installed.$(printf '\033[0m')

  Open a new shell (so \`grove\` is on PATH), then:

    grove tui                 the live board of your worktrees
    grove new-quick <repo> <Name>   start a change in its own worktree
    grove new-ticket <repo> <id>    start a ticket
    grove setup status        check this machine any time
    grove update              take a new engine release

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
