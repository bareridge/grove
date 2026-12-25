# Grove: one-command setup for Windows.
#
#   irm https://raw.githubusercontent.com/bareridge/grove/main/install.ps1 -OutFile install.ps1; powershell -ExecutionPolicy Bypass -File .\install.ps1 <pack>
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

# The release to check out, as `grove update` would: pack.json's "engine" wins ({"tag"} is held,
# {"channel": "edge"} is the edge tag at origin/edge's head, else the newest edge tag the newest release does not contain); otherwise
# the newest vX.Y.Z, never a -edge pre-release.
function Pick-EngineRef($Repo, $PackJson) {
    $ErrorActionPreference = "Continue"   # 5.1: redirected native stderr must not terminate
    $eng = $null
    if (Test-Path $PackJson) { try { $eng = (Get-Content $PackJson -Raw | ConvertFrom-Json).engine } catch { } }
    if ($eng -and $eng.tag) { return "$($eng.tag)".Trim() }
    $tags = @(git -C $Repo tag --list "v[0-9]*" --sort=-v:refname)
    if ($eng -and $eng.channel -eq "edge") {
        $edge = @($tags | Where-Object { $_ -match '^v\d+\.\d+\.\d+-edge\.\d+$' })
        $head = (git -C $Repo rev-parse --verify -q origin/edge 2>$null)
        if ($head) { foreach ($t in $edge) { if ((git -C $Repo rev-parse "$t^{commit}") -eq $head) { return $t } } }
        # No tag at the head: the newest edge tag the newest release does not already contain.
        $stable = $tags | Where-Object { $_ -match '^v\d+\.\d+\.\d+$' } | Select-Object -First 1
        foreach ($t in $edge) {
            if (-not $stable) { return $t }
            git -C $Repo merge-base --is-ancestor $t $stable 2>$null
            if ($LASTEXITCODE -ne 0) { return $t }
        }
        return ($edge | Select-Object -First 1)
    }
    return ($tags | Where-Object { $_ -match '^v\d+\.\d+\.\d+$' } | Select-Object -First 1)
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
    # Windows PowerShell 5.1 turns a native command's redirected stderr into a terminating error under "Stop".
    $ErrorActionPreference = "Continue"
    gh auth status 2>$null | Out-Null
    $signedIn = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = "Stop"
    if (-not $signedIn) { Say "Signing in to GitHub"; gh auth login }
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
# The engine checkout: cloned and put at the chosen release when missing; when it is there, put at
# the pack's "engine" release again (a second run must not leave the wrong version), unless it has
# local changes, which are left alone. With no "engine" in pack.json an existing checkout is the
# pack's own (a submodule pinned by the pack) and is not touched.
function Ensure-Engine($Dir, $PackJson) {
    if ($DryRun) {
        Say "Putting the engine at its release in $Dir"
        Write-Host "  [dry-run] git clone $EngineUrl $Dir (or, if it is there, fetch and check out the release)"
        return
    }
    if (-not (Test-Path (Join-Path $Dir "grove.py"))) {
        Say "Cloning the engine to $Dir"
        git clone $EngineUrl $Dir
        if ($LASTEXITCODE -ne 0) { Die "could not clone the engine" }
    } else {
        $hasEngine = $false
        if (Test-Path $PackJson) { try { $hasEngine = [bool](Get-Content $PackJson -Raw | ConvertFrom-Json).engine } catch { } }
        if (-not $hasEngine) { Write-Host "  the engine is already at $Dir (the pack's own; left as it is)"; return }
        if (git -C $Dir status --porcelain) {
            Write-Host "!! $Dir has local changes: leaving the engine as it is (commit or stash them, then run this again to move it to the pack's release)" -ForegroundColor Yellow
            return
        }
        Say "Checking the engine's release in $Dir"
        git -C $Dir fetch --tags --quiet origin
        if ($LASTEXITCODE -ne 0) { Write-Host "!! could not fetch the engine's releases: using the ones already here" -ForegroundColor Yellow }
    }
    $ref = Pick-EngineRef $Dir $PackJson
    if ($ref) {
        git -C $Dir checkout --quiet $ref
        if ($LASTEXITCODE -ne 0) { Die "could not check out the engine release $ref in $Dir" }
    }
}
Ensure-Engine $EngineDir (Join-Path $PackDir "pack.json")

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
  (install.sh shows a QR code for it on Linux, WSL and macOS; here it is the link)
"@
