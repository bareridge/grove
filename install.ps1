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
function Die($m)  {
    Write-Host "xx $m" -ForegroundColor Red
    if ($script:BridgeStopped) { Start-Bridge }
    exit 1
}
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

# --- Replacing grove's own tool environment (GH-223) -----------------------------------------------
# Windows does not delete a program that is running, and `uv tool install` removes the environment of
# a tool it reinstalls. The bridge service (the grove-bridge logon task) and any grove.exe, `grove tui`
# or `grove update` run from that environment, so on a machine that already has grove the install
# failed halfway and left `grove` unusable (it also repairs a machine broken that way). So: look at
# what runs from the environment, stop nothing of yours except the bridge service grove set up, move
# the environment aside, install a fresh one, check that it runs, and put the old one back if any of
# that fails. The bridge service is started again at the end.
$BridgeTask = "grove-bridge"
$script:BridgeStopped = $false

function Test-Admin {
    try { return ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch { return $false }
}

function Start-Bridge {
    $script:BridgeStopped = $false
    $ErrorActionPreference = "Continue"
    $out = schtasks /Run /TN $BridgeTask 2>&1 | Out-String
    if ($LASTEXITCODE -eq 0) { Write-Host "  the bridge service is started again" }
    else { Write-Host ("!! could not start the bridge service ({0}): start it with: grove bridge restart" -f $out.Trim()) -ForegroundColor Yellow }
}

function Get-Holders($EnvDir, $BinDir) {
    $ErrorActionPreference = "Continue"   # 5.1: redirected native stderr must not terminate
    $shim = Join-Path $BinDir "grove.exe"
    $all = @(Get-CimInstance Win32_Process | Select-Object ProcessId, ParentProcessId, Name, ExecutablePath, CommandLine)
    $held = @($all | Where-Object { $_.ExecutablePath -and ($_.ExecutablePath.StartsWith($EnvDir + "\", [StringComparison]::OrdinalIgnoreCase) -or $_.ExecutablePath -ieq $shim) -and $_.ProcessId -ne $PID })
    $taskThere = $false
    $null = schtasks /Query /TN $BridgeTask 2>&1
    if ($LASTEXITCODE -eq 0) { $taskThere = $true }
    $bridgeIds = @{}
    if ($taskThere) { foreach ($p in $held) { if ($p.CommandLine -match 'bridge["'']?\s+["'']?run\b') { $bridgeIds[$p.ProcessId] = $true } } }
    $grew = $true
    while ($grew) {   # what the bridge started is the bridge's
        $grew = $false
        foreach ($p in $held) { if (-not $bridgeIds.ContainsKey($p.ProcessId) -and $bridgeIds.ContainsKey($p.ParentProcessId)) { $bridgeIds[$p.ProcessId] = $true; $grew = $true } }
    }
    return @{ Bridge = @($held | Where-Object { $bridgeIds.ContainsKey($_.ProcessId) }); Others = @($held | Where-Object { -not $bridgeIds.ContainsKey($_.ProcessId) }); TaskThere = $taskThere }
}

function Show-Procs($list) {
    $lines = foreach ($p in $list) {
        $c = ([string]$p.CommandLine) -replace '\s+', ' '
        if ($c.Length -gt 110) { $c = $c.Substring(0, 110) }
        "  $($p.Name) (pid $($p.ProcessId)): $c"
    }
    return ($lines -join "`n")
}

# Before the engine checkout moves (an editable install runs whatever is checked out): refuse early when
# something of the person's runs from grove's environment.
function Assert-GroveToolFree {
    $ErrorActionPreference = "Continue"
    $toolDir = [string](uv tool dir | Select-Object -First 1)
    $binDir = [string](uv tool dir --bin | Select-Object -First 1)
    $ErrorActionPreference = "Stop"
    $envDir = Join-Path $toolDir "grove"
    if (-not (Test-Path $envDir)) { return }
    $h = Get-Holders $envDir $binDir
    if ($h.Others.Count -gt 0) {
        Die ("These are running from grove's own environment, and Windows cannot replace it while they run:`n" + (Show-Procs $h.Others) + "`nClose them and run this again. Nothing was stopped and nothing was changed.")
    }
}

function Install-GroveTool($EngineDir) {
    $constraints = Join-Path $EngineDir "constraints.txt"
    $ErrorActionPreference = "Continue"
    $toolDir = [string](uv tool dir | Select-Object -First 1)
    $binDir = [string](uv tool dir --bin | Select-Object -First 1)
    $ErrorActionPreference = "Stop"
    $envDir = Join-Path $toolDir "grove"
    $backup = "$envDir.old"
    $uvArgs = @("tool", "install", "--editable", "--force", $EngineDir, "--constraints", $constraints)
    if ((-not (Test-Path $envDir)) -and (-not (Test-Path $backup))) {   # a first install: nothing to replace
        & uv @uvArgs
        if ($LASTEXITCODE -ne 0) { Die "uv tool install failed" }
        return
    }
    if ((-not (Test-Path $envDir)) -and (Test-Path $backup)) { Rename-Item $backup $envDir; Write-Host "  put back the environment an earlier run had moved aside" }
    $h = Get-Holders $envDir $binDir
    if ($h.Others.Count -gt 0) {
        Die ("These are running from grove's own environment, and Windows cannot replace it while they run:`n" + (Show-Procs $h.Others) + "`nClose them and run this again. Nothing was stopped and nothing was changed.")
    }
    $up = @{}; $q = $PID
    $procs = @(Get-CimInstance Win32_Process | Select-Object ProcessId, ParentProcessId)
    while ($q -and -not $up.ContainsKey($q)) { $up[$q] = $true; $row = $procs | Where-Object { $_.ProcessId -eq $q } | Select-Object -First 1; if ($row) { $q = $row.ParentProcessId } else { $q = $null } }
    $above = @($h.Bridge | Where-Object { $up.ContainsKey($_.ProcessId) })
    if ($above.Count -gt 0) {
        Die ("This shell was started by the bridge service, and stopping the bridge would stop this installer with it:`n" + (Show-Procs $above) + "`nRun this again from a terminal the bridge did not start. Nothing was stopped and nothing was changed.")
    }
    if ($h.Bridge.Count -gt 0) {
        Say "Stopping the bridge service for the reinstall"
        $script:BridgeStopped = $true
        $ErrorActionPreference = "Continue"
        schtasks /End /TN $BridgeTask 2>&1 | Out-Null
        $ErrorActionPreference = "Stop"
        $until = (Get-Date).AddSeconds(10)
        do { Start-Sleep 1; $h = Get-Holders $envDir $binDir } while ($h.Bridge.Count -gt 0 -and (Get-Date) -lt $until)
        foreach ($p in $h.Bridge) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }   # started by hand, not by the task
        Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine -match 'bridge[\\/]main\.ts' -and $_.CommandLine.Replace("/", "\").ToLower().Contains($EngineDir.ToLower()) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep 1
        $h = Get-Holders $envDir $binDir
        if ($h.Bridge.Count + $h.Others.Count -gt 0) {
            $hint = ""; if (-not (Test-Admin)) { $hint = " Stopping the logon task may need an elevated shell (Run as administrator)." }
            Die ("Could not stop the bridge service; still running:`n" + (Show-Procs ($h.Bridge + $h.Others)) + "`n$hint Nothing was changed.")
        }
    }
    if ((Test-Path $envDir) -and (Test-Path $backup)) {   # an earlier run died while installing: keep whichever one works
        $ErrorActionPreference = "Continue"
        $global:LASTEXITCODE = 1
        try { & (Join-Path $envDir "Scripts\python.exe") (Join-Path $EngineDir "grove.py") --version | Out-Null; if ($LASTEXITCODE -eq 0) { & (Join-Path $envDir "Scripts\python.exe") -c "import psutil, colorama, textual, websockets, pyte, cryptography" | Out-Null } } catch { }
        $works = ($LASTEXITCODE -eq 0)
        $ErrorActionPreference = "Stop"
        if (-not $works) {
            Remove-Item -Recurse -Force $envDir -ErrorAction SilentlyContinue
            if (Test-Path $envDir) { Die "$envDir (left by an earlier run) does not work and cannot be removed: remove it by hand and run this again. Nothing was changed." }
            Rename-Item $backup $envDir
        }
    }
    if (Test-Path $backup) { Remove-Item -Recurse -Force $backup -ErrorAction SilentlyContinue }
    if (Test-Path $backup) { Die "$backup (left by an earlier run) cannot be removed: remove it by hand and run this again. Nothing was changed." }
    try { Rename-Item $envDir $backup -ErrorAction Stop }
    catch { Die "Could not move $envDir aside ($($_.Exception.Message)): something still runs from it. Nothing was changed." }
    $ok = $false
    foreach ($try in 1..3) {   # the grove.exe that was just stopped can outlive its python by a moment
        if ($try -gt 1) { Start-Sleep 3 }
        if (Test-Path $envDir) { Remove-Item -Recurse -Force $envDir -ErrorAction SilentlyContinue }
        & uv @uvArgs
        if ($LASTEXITCODE -ne 0) { continue }
        $ErrorActionPreference = "Continue"
        $global:LASTEXITCODE = 1   # a python that cannot start leaves it as it was: not a pass
        try { & (Join-Path $envDir "Scripts\python.exe") (Join-Path $EngineDir "grove.py") --version | Out-Null; if ($LASTEXITCODE -eq 0) { & (Join-Path $envDir "Scripts\python.exe") -c "import psutil, colorama, textual, websockets, pyte, cryptography" | Out-Null } } catch { }
        $good = ($LASTEXITCODE -eq 0)
        $ErrorActionPreference = "Stop"
        if ($good) { $ok = $true; break }
    }
    if (-not $ok) {
        if (Test-Path $envDir) { Remove-Item -Recurse -Force $envDir -ErrorAction SilentlyContinue }
        Rename-Item $backup $envDir
        Die "The new grove did not install or did not run: the old environment is back (the engine checkout stays at the new release). Fix what uv printed above and run this again."
    }
    Remove-Item -Recurse -Force $backup -ErrorAction SilentlyContinue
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
if (-not $DryRun) { Assert-GroveToolFree }
Ensure-Engine $EngineDir (Join-Path $PackDir "pack.json")

Say "Installing the grove command"
if ($DryRun) { Write-Host "  [dry-run] uv tool install --editable --force $EngineDir (the running bridge service stopped and started again; anything else of yours running from grove's environment refused)" }
else { Install-GroveTool $EngineDir }
Run { uv tool update-shell }
Refresh-Path

Say "Setting up this machine"
if ($DryRun) { Write-Host "  [dry-run] grove setup install" } else { grove setup install; if ($LASTEXITCODE -ne 0) { Die "grove setup install failed" } }
if ($script:BridgeStopped) { Start-Bridge }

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
