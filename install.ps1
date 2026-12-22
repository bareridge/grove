# Grove: one-command setup for Windows.
#
#   irm https://raw.githubusercontent.com/bareridge/grove/main/install.ps1 -OutFile install.ps1; .\install.ps1 <pack>
#
# <pack> is your pack's repo: owner/name, or a git URL. It is cloned to C:\dev\<name>\main
# (or -Dev). Installs what is missing (Git, gh, uv, Claude Code) with winget, signs in to
# GitHub, installs the grove command, runs `grove setup install`, then says how to use it
# and points to Grove Mobile. Safe to run again: each step checks first.
param(
    [string]$Pack = "",
    [string]$Dev = "C:\dev",
    [string]$EngineUrl = "https://github.com/bareridge/grove.git",
    [switch]$NoClaude,
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$MobileUrl = "https://github.com/bareridge/grove-mobile"

function Say($m)  { Write-Host "==> $m" -ForegroundColor Green }
function Die($m)  { Write-Host "xx $m" -ForegroundColor Red; exit 1 }
function Have($c) { [bool](Get-Command $c -ErrorAction SilentlyContinue) }
function Run([scriptblock]$b) { if ($DryRun) { Write-Host "  [dry-run] $b" } else { & $b; if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { Die "failed: $b" } } }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User") + ";$env:USERPROFILE\.local\bin"
}

if (-not $Pack) { $Pack = Read-Host "Your pack's repo (owner/name or a git URL)" }
if (-not $Pack) { Die "a pack is needed: .\install.ps1 <owner/name> (see examples/pack in the engine)" }
if ($Pack -match "://|^git@") { $PackUrl = $Pack }
elseif ($Pack -match "^[^/]+/[^/]+$") { $PackUrl = "https://github.com/$Pack.git" }
else { Die "pack: give owner/name or a git URL, not '$Pack'" }
$PackName = ($PackUrl -replace "\.git$","" -split "[/:]")[-1]
$PackDir = Join-Path $Dev "$PackName\main"

Say "Checking requirements"
if (-not (Have winget) -and -not ((Have git) -and (Have gh) -and (Have uv))) { Die "winget is missing: install Git for Windows, the GitHub CLI and uv yourself, then run this again" }
if (-not (Have git)) { Say "Installing Git"; Run { winget install --id Git.Git -e --accept-source-agreements --accept-package-agreements }; Refresh-Path }
if (-not (Have gh))  { Say "Installing the GitHub CLI"; Run { winget install --id GitHub.cli -e --accept-source-agreements --accept-package-agreements }; Refresh-Path }
if (-not (Have uv))  { Say "Installing uv"; Run { powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex" }; Refresh-Path }
if (-not $NoClaude -and -not (Have claude)) {
    Say "Installing Claude Code"
    Run { powershell -ExecutionPolicy ByPass -c "irm https://claude.ai/install.ps1 | iex" }
    Refresh-Path
}

if (-not $DryRun) {
    gh auth status 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { Say "Signing in to GitHub"; gh auth login }
    gh auth setup-git
    if (-not (git config --global user.name))  { git config --global user.name  (Read-Host "Your name for commits") }
    if (-not (git config --global user.email)) { git config --global user.email (Read-Host "Your email for commits") }
} else { Write-Host "  [dry-run] gh auth login (if needed); gh auth setup-git; git identity if unset" }

Say "Cloning the pack to $PackDir"
if (Test-Path (Join-Path $PackDir ".git")) { Write-Host "  already there" }
else {
    Run { New-Item -ItemType Directory -Force -Path (Split-Path $PackDir) | Out-Null }
    Run { git clone --recurse-submodules $PackUrl $PackDir }
}

$EngineDir = Join-Path $PackDir "grove"
if ($DryRun -or -not (Test-Path (Join-Path $EngineDir "grove.py"))) {
    Say "Cloning the engine to $EngineDir"
    Run { git clone $EngineUrl $EngineDir }
    if (-not $DryRun) {
        $latest = (git -C $EngineDir tag --list "v[0-9]*" --sort=-v:refname | Select-Object -First 1)
        if ($latest) { git -C $EngineDir checkout --quiet $latest }
    }
}

Say "Installing the grove command"
Run { uv tool install --editable $EngineDir --constraints (Join-Path $EngineDir "constraints.txt") }
Run { uv tool update-shell }
Refresh-Path

Say "Setting up this machine"
if ($DryRun) { Write-Host "  [dry-run] grove setup install" } else { grove setup install; if ($LASTEXITCODE -ne 0) { Die "grove setup install failed" } }

Write-Host ""
Write-Host "Grove is installed." -ForegroundColor Green
Write-Host @"

  Open a new terminal (so grove is on PATH), then:

    grove tui                       the live board of your worktrees
    grove new-quick <repo> <Name>   start a change in its own worktree
    grove new-ticket <repo> <id>    start a ticket
    grove setup status              check this machine any time
    grove update                    take a new engine release

  In Claude Code, /start-ticket, /finish-ticket and /remove do the same.

  Grove Mobile runs your agents from your phone and sends you a note when one
  needs you:  $MobileUrl
  (a QR code for it is shown by install.sh; on Windows, open the link or run
   uvx --from qrcode qr $MobileUrl)
"@
