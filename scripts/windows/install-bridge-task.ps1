<#
.SYNOPSIS
Runs grove-bridge at logon on Windows, with no console window, from
a run copy of the repo that moves to new code when you choose.

.DESCRIPTION
The bridge runs from its own clone of this repo, the run copy (by default
%LOCALAPPDATA%\grove-bridge\run), not from a checkout you develop in. Your own
pulls, branches and worktrees then never change what the phone is served; the
run copy moves only by its auto-update, the phone's Settings > Check for
updates, or -Update / -Rollback here.

Writes a launcher, %USERPROFILE%\.grove\<task>.cmd, that sets the bridge's
environment and runs `bun bridge/main.ts` from the run copy, appending its
output to %USERPROFILE%\.grove\<task>.log. The launcher is the bridge's
supervisor: when bun exits (after an update that changed bridge code, or a
crash) it starts it again a few seconds later. Then registers a scheduled task
that runs the launcher at your logon through `conhost.exe --headless`, so no
window opens (a plain .cmd action opens a console that stops the bridge when
closed).

Re-running it updates the launcher and the task in place, keeping the settings
you don't pass again, and restarts the bridge if it was running. An install
from before run copies (the bridge running from a dev checkout) moves to the
run copy this way. Nothing personal goes in the repo: your Tailscale login is
only written to the launcher in your profile.

.PARAMETER AllowUsers
Tailscale login(s) allowed in (GM_ALLOW_USERS). Required on the first install;
kept from the launcher after that.

.PARAMETER RunPath
The run copy: the clone the bridge runs from. Default
%LOCALAPPDATA%\grove-bridge\run (run-<task> for a task with another name). If
it doesn't exist it is cloned from this checkout's origin, on the channel's
branch (main, or edge). Kept from the launcher once set. -RepoPath is an older
name for it.

.PARAMETER Channel
stable (the default) or edge (GM_UPDATE_CHANNEL): which branch the run copy
follows, main or edge. Edge is where changes are tried before they reach main
(the README's "The edge channel"). Changing it moves the run copy onto the
other branch's newest commit (origin/main or origin/edge) and restarts the
bridge if it was running; -Channel stable goes back. Auto-update, -Update and
Check for updates on the phone then follow that branch. Kept from the launcher.

.PARAMETER AutoUpdate
on (the default) or off (GM_AUTO_UPDATE). On: the bridge fast-forwards the run
copy to origin/main (origin/edge on the edge channel) every GM_UPDATE_MINUTES
(30) and restarts if bridge code changed. Off: it moves only when you tap
Settings > Check for updates on the phone, or run -Update. Kept from the
launcher.

.PARAMETER RequireChecks
on or off (the default) (GM_UPDATE_REQUIRE_CHECKS). On: the bridge's own
updates move only to the newest origin/main (or origin/edge) commit whose
GitHub checks all passed, read with `gh`; if they can't be read it doesn't
update. -Update here is not held back by it. Kept from the launcher.

.PARAMETER Port
Port on 127.0.0.1 (GM_PORT). Default 7341. `tailscale serve` must point at it.
Kept from the launcher.

.PARAMETER HerdrSocketPath
HERDR_SOCKET_PATH for the bridge. Default %APPDATA%\herdr\herdr.sock, herdr's
own default, expanded when the bridge starts. Kept from the launcher.

.PARAMETER Groves
The groves this bridge serves (GM_GROVES), as JSON: a list of
{"id", "name", "command" or "wsl", "herdr", "color"}. Unset (the default), the
bridge serves the one grove on PATH, as before. For Windows and WSL on one PC:
'[{"id":"windows","name":"Windows"},{"id":"wsl","name":"WSL","wsl":true}]'.
The README's "More than one grove" explains each field. -Groves none removes
the setting. Kept from the launcher.

.PARAMETER TrustedOrigins
Origins besides its own whose pages may use this bridge (GM_TRUSTED_ORIGINS):
the other bridges whose app should talk to this one, comma-separated, like
'https://desk.example.ts.net,https://laptop.example.ts.net' (a bare host means
https). A browser page from any other origin is refused. -TrustedOrigins none
removes the setting. Kept from the launcher.

.PARAMETER Name
What the app calls this bridge (GM_NAME). Default: the machine's name.
-Name none removes the setting. Kept from the launcher.

.PARAMETER BunPath
bun.exe to run. Default: the one on PATH now, written in as a full path.

.PARAMETER TaskName
Scheduled task name. Default "grove-bridge". The launcher and log are
named after it.

.PARAMETER Start
After installing, start the bridge now (unless something already listens on
the port; use -Restart for that). A bridge that was running is restarted
anyway.

.PARAMETER Restart
Stop the bridge (the launcher and whatever listens on the port) and start the
task again.

.PARAMETER Update
Move the run copy to the newest commit of its channel's branch (origin/main,
or origin/edge), or to -Ref, print the commits that came in, and restart the
bridge.

.PARAMETER Ref
With -Update: a commit or tag to move to instead of the branch's newest.

.PARAMETER Rollback
Move the run copy back to the commit it was on before its last move (by
-Update, -Rollback or the bridge's own update), and restart the bridge.
Running it again goes forward again.

.PARAMETER Uninstall
Stop the bridge, then remove the task and the launcher. The log and the run
copy stay.

.EXAMPLE
.\scripts\windows\install-bridge-task.ps1 -AllowUsers you@example.com -Start

.EXAMPLE
.\scripts\windows\install-bridge-task.ps1 -AutoUpdate off

.EXAMPLE
.\scripts\windows\install-bridge-task.ps1 -Channel edge

.EXAMPLE
.\scripts\windows\install-bridge-task.ps1 -Groves '[{"id":"windows","name":"Windows"},{"id":"wsl","name":"WSL","wsl":true}]'

.EXAMPLE
.\scripts\windows\install-bridge-task.ps1 -TrustedOrigins 'https://desk.example.ts.net'

.EXAMPLE
.\scripts\windows\install-bridge-task.ps1 -Update

.EXAMPLE
.\scripts\windows\install-bridge-task.ps1 -Rollback

.EXAMPLE
.\scripts\windows\install-bridge-task.ps1 -Uninstall
#>
[CmdletBinding(DefaultParameterSetName = 'Install')]
param(
    [Parameter(ParameterSetName = 'Install')]
    [string[]] $AllowUsers,

    [Parameter(ParameterSetName = 'Install')]
    [Alias('RepoPath')]
    [string] $RunPath,

    [Parameter(ParameterSetName = 'Install')]
    [ValidateSet('stable', 'edge')]
    [string] $Channel,

    [Parameter(ParameterSetName = 'Install')]
    [ValidateSet('on', 'off')]
    [string] $AutoUpdate,

    [Parameter(ParameterSetName = 'Install')]
    [ValidateSet('on', 'off')]
    [string] $RequireChecks,

    [Parameter(ParameterSetName = 'Install')]
    [Parameter(ParameterSetName = 'Restart')]
    [ValidateRange(1, 65535)]
    [int] $Port,

    [Parameter(ParameterSetName = 'Install')]
    [string] $HerdrSocketPath,

    [Parameter(ParameterSetName = 'Install')]
    [string] $Groves,

    [Parameter(ParameterSetName = 'Install')]
    [string] $TrustedOrigins,

    [Parameter(ParameterSetName = 'Install')]
    [string] $Name,

    [Parameter(ParameterSetName = 'Install')]
    [string] $BunPath,

    [Parameter(ParameterSetName = 'Install')]
    [switch] $Start,

    [Parameter(ParameterSetName = 'Restart', Mandatory = $true)]
    [switch] $Restart,

    [Parameter(ParameterSetName = 'Update', Mandatory = $true)]
    [switch] $Update,

    [Parameter(ParameterSetName = 'Update')]
    [string] $Ref,

    [Parameter(ParameterSetName = 'Rollback', Mandatory = $true)]
    [switch] $Rollback,

    [Parameter(ParameterSetName = 'Uninstall', Mandatory = $true)]
    [switch] $Uninstall,

    [ValidateNotNullOrEmpty()]
    [string] $TaskName = 'grove-bridge'
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$DefaultTask = 'grove-bridge'
$DefaultPort = 7341
$DefaultSocket = '%APPDATA%\herdr\herdr.sock'
# Where the bridge keeps the commit before its last update (see bridge/update.ts).
$PreviousKey = 'grove-bridge.previous'
# The branch each update channel follows (CHANNEL_BRANCH in bridge/update.ts).
$ChannelBranch = @{ stable = 'main'; edge = 'edge' }
# Seconds the launcher waits before starting bun again.
$RestartDelay = 3
$GroveDir = Join-Path $env:USERPROFILE '.grove'
$BaseName = ($TaskName -replace '[^A-Za-z0-9._-]+', '-').Trim('-')
if (-not $BaseName) { throw "TaskName '$TaskName' has no usable characters for a file name." }
$CmdPath = Join-Path $GroveDir "$BaseName.cmd"
$LogPath = Join-Path $GroveDir "$BaseName.log"
$ScriptName = $MyInvocation.MyCommand.Name
$TaskArg = if ($TaskName -ne $DefaultTask) { " -TaskName '$TaskName'" } else { '' }

function Get-ExistingTask {
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue |
        Where-Object { $_.TaskPath -eq '\' } | Select-Object -First 1
}

function Read-Launcher {
    # The installed launcher's settings: its set "NAME=value" lines, and the
    # folder it runs from (RunFrom, from its cd line; older launchers have
    # nothing else saying where).
    $found = @{}
    if (Test-Path -LiteralPath $CmdPath) {
        foreach ($line in Get-Content -LiteralPath $CmdPath) {
            if ($line -match '^set "([A-Z_]+)=(.*)"$') { $found[$Matches[1]] = $Matches[2] }
            elseif ($line -match '^cd /d "(.*)"$') { $found['RunFrom'] = $Matches[1] }
        }
    }
    return $found
}

function Get-LauncherChannel([hashtable] $Launcher) {
    # The launcher's GM_UPDATE_CHANNEL; one written before channels follows main.
    if ($Launcher.ContainsKey('GM_UPDATE_CHANNEL') -and $ChannelBranch.ContainsKey($Launcher['GM_UPDATE_CHANNEL'])) { return $Launcher['GM_UPDATE_CHANNEL'] }
    return 'stable'
}

function Get-LauncherPort([hashtable] $Launcher) {
    if ($Launcher.ContainsKey('GM_PORT')) { return [int]$Launcher['GM_PORT'] }
    return $DefaultPort
}

function Get-Listeners([int] $OnPort) {
    @(Get-NetTCPConnection -LocalPort $OnPort -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique)
}

function Get-LauncherProcesses {
    # The cmd.exe running this task's launcher, found by its command line
    # (cmd.exe /c "<launcher>"), whether bun is running under it or not.
    @(Get-CimInstance Win32_Process -Filter "Name = 'cmd.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($CmdPath, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
}

function Test-Running {
    $task = Get-ExistingTask
    return [bool](($task -and $task.State -eq 'Running') -or @(Get-LauncherProcesses).Count -gt 0)
}

function Wait-Until([scriptblock] $Condition, [int] $Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $Condition) { return $true }
        Start-Sleep -Milliseconds 250
    }
    return [bool](& $Condition)
}

function Stop-Bridge([int] $OnPort) {
    # The launcher starts bun again whenever it exits, so stop the launcher
    # first. bun, its child, keeps running without it; stop it by its port.
    foreach ($proc in Get-LauncherProcesses) {
        Write-Host "Stopping the launcher (cmd.exe, pid $($proc.ProcessId))"
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    }
    foreach ($procId in Get-Listeners $OnPort) {
        $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
        $name = if ($proc) { $proc.ProcessName } else { '?' }
        Write-Host "Stopping $name (pid $procId), listening on port $OnPort"
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    }
    $task = Get-ExistingTask
    if ($task) {
        # The task ends on its own once the launcher exits; stop it if it
        # lingers, so a new start isn't ignored (MultipleInstances IgnoreNew).
        $ended = Wait-Until { (Get-ScheduledTask -TaskName $TaskName).State -ne 'Running' } 5
        if (-not $ended) { Stop-ScheduledTask -TaskName $TaskName }
    }
    if (-not (Wait-Until { @(Get-Listeners $OnPort).Count -eq 0 } 10)) {
        throw "Something still listens on port $OnPort."
    }
}

function Start-Bridge([int] $OnPort) {
    Start-ScheduledTask -TaskName $TaskName
    if (Wait-Until { @(Get-Listeners $OnPort).Count -gt 0 } 20) {
        Write-Host "Bridge listening on 127.0.0.1:$OnPort. Log: $LogPath"
    } else {
        Write-Warning "Started the task, but nothing listens on port $OnPort yet. See the log: $LogPath"
    }
}

function Restart-IfInstalled([hashtable] $Launcher) {
    if (-not (Get-ExistingTask)) {
        Write-Host "No task '$TaskName', so nothing to restart."
        return
    }
    $onPort = Get-LauncherPort $Launcher
    Stop-Bridge $onPort
    Start-Bridge $onPort
}

function Find-Bun {
    if ($BunPath) {
        if (-not (Test-Path -LiteralPath $BunPath -PathType Leaf)) { throw "BunPath not found: $BunPath" }
        return (Resolve-Path -LiteralPath $BunPath).Path
    }
    $cmd = Get-Command bun -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -like '*.exe' } | Select-Object -First 1
    if (-not $cmd) { throw 'bun.exe is not on PATH. Install Bun (winget install Oven-sh.Bun) or pass -BunPath.' }
    $path = $cmd.Source
    # winget puts a symlink on PATH; write in the real exe it points at.
    $item = Get-Item -LiteralPath $path
    if ($item.LinkType -eq 'SymbolicLink' -and $item.Target) {
        $target = @($item.Target)[0]
        if (-not [IO.Path]::IsPathRooted($target)) { $target = Join-Path $item.DirectoryName $target }
        if (Test-Path -LiteralPath $target -PathType Leaf) { $path = (Resolve-Path -LiteralPath $target).Path }
    }
    return $path
}

function Assert-CmdSafe([string] $What, [string] $Value) {
    # Values go inside set "NAME=value" lines and quoted paths in the launcher.
    if ($Value -match '["\r\n]') { throw "$What can't contain quotes or line breaks: $Value" }
}

function Assert-Groves([string] $Json) {
    # GM_GROVES goes into the launcher as set "GM_GROVES=<json>". cmd.exe reads the
    # JSON's quotes as its own, so the characters it acts on outside quotes (and %,
    # which it expands anywhere) can't be in it. The bridge checks each grove's fields
    # itself, and logs why it ignores a setting it can't use.
    if ($Json -match '[\r\n%^&|<>]') { throw "Groves can't contain line breaks or any of % ^ & | < >: $Json" }
    # Windows PowerShell's ConvertFrom-Json writes a JSON list as one object; through a variable it unrolls.
    try { $parsed = ConvertFrom-Json -InputObject $Json; $list = @($parsed) } catch { throw "Groves isn't JSON: $Json" }
    if (-not $Json.TrimStart().StartsWith('[') -or $list.Count -eq 0) { throw 'Groves is a JSON list of groves, like [{"id":"windows"},{"id":"wsl","wsl":true}].' }
    foreach ($g in $list) {
        if (-not ($g.PSObject.Properties.Name -contains 'id') -or -not ($g.id -is [string]) -or -not $g.id) { throw "Every grove in Groves needs an id: $Json" }
    }
    return @($list | ForEach-Object { $_.id })
}

function Invoke-Git {
    # Invoke-Git <dir> <git args...>: git -C <dir>, throwing on failure, returning
    # its output lines. Plain $args, so git's own -q and --flags pass through.
    $in = $args[0]
    $gitArgs = @($args | Select-Object -Skip 1)
    $out = & git -C $in @gitArgs
    if ($LASTEXITCODE -ne 0) { throw "git $($gitArgs -join ' ') failed in $in (exit $LASTEXITCODE)." }
    if ($null -ne $out) { $out }
}

function Test-Git {
    # Test-Git <dir> <git args...>: git's exit code as yes or no, for questions
    # like merge-base --is-ancestor. What git prints is dropped.
    $ErrorActionPreference = 'Continue'
    $in = $args[0]
    $gitArgs = @($args | Select-Object -Skip 1)
    & git -C $in @gitArgs 2>&1 | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Install-Dependencies([string] $Root) {
    # The same as the bridge's own update (bun.lock isn't committed, so this
    # resolves from package.json).
    $bun = Find-Bun
    Push-Location -LiteralPath $Root
    try {
        & $bun install --frozen-lockfile
        if ($LASTEXITCODE -ne 0) { throw "bun install failed in $Root (exit $LASTEXITCODE)." }
    } finally { Pop-Location }
}

function Assert-RunCopy([string] $Root) {
    if (-not (Test-Path -LiteralPath (Join-Path $Root 'bridge\main.ts'))) {
        throw "$Root is not a grove-bridge checkout (no bridge\main.ts)."
    }
    if (-not (Test-Git $Root rev-parse --git-dir)) { throw "$Root is not a git checkout, so it can't be updated." }
}

function Get-RunCopy([hashtable] $Launcher) {
    if (-not $Launcher.ContainsKey('GM_RUN_COPY')) {
        if (-not (Test-Path -LiteralPath $CmdPath)) { throw "No launcher for task '$TaskName' ($CmdPath). Install it first." }
        throw "The launcher was written before run copies. Re-run $ScriptName$TaskArg (it keeps your settings) to move it to one."
    }
    $root = $Launcher['GM_RUN_COPY']
    Assert-RunCopy $root
    return $root
}

function Move-RunCopy([string] $Root, [string] $Target, [hashtable] $Launcher) {
    # Moves the run copy's branch (main, or edge on the edge channel) to $Target,
    # shows what changed, and records where it was for -Rollback. Returns $false
    # if it was already there.
    $branch = $ChannelBranch[(Get-LauncherChannel $Launcher)]
    if ((Invoke-Git $Root rev-parse --abbrev-ref HEAD) -ne $branch) { throw "$Root is not on $branch. Re-run $ScriptName$TaskArg (it keeps your settings) to put it back on its channel's branch." }
    if (Invoke-Git $Root status --porcelain --untracked-files=no) { throw "$Root has uncommitted changes; it is a run copy, so nothing should change it by hand." }
    $from = Invoke-Git $Root rev-parse HEAD
    $short = { param($sha) $sha.Substring(0, 7) }
    if ($from -eq $Target) {
        Write-Host "Already at $(& $short $Target)."
        return $false
    }
    $coming = @(Invoke-Git $Root log --oneline "$from..$Target")
    $leaving = @(Invoke-Git $Root log --oneline "$Target..$from")
    if ($coming.Count) { Write-Host "Coming in:"; $coming | ForEach-Object { Write-Host "  $_" } }
    if ($leaving.Count) { Write-Host "Going back past:"; $leaving | ForEach-Object { Write-Host "  $_" } }
    $files = @(Invoke-Git $Root diff --name-only $from $Target)
    # --keep, not --hard: it refuses rather than throw away a local change.
    Invoke-Git $Root reset -q --keep $Target | Out-Null
    Invoke-Git $Root config $PreviousKey $from | Out-Null
    Write-Host "Run copy moved $(& $short $from) -> $(& $short $Target). $ScriptName -Rollback$TaskArg goes back."
    if ($files | Where-Object { $_ -match '^(package\.json|bun\.lockb?)$' }) { Install-Dependencies $Root }

    $tip = Invoke-Git $Root rev-parse "origin/$branch"
    $auto = -not ($Launcher.ContainsKey('GM_AUTO_UPDATE') -and $Launcher['GM_AUTO_UPDATE'] -eq '0')
    if ($auto -and $Target -ne $tip -and (Test-Git $Root merge-base --is-ancestor $Target $tip)) {
        Write-Warning "Auto-update is on, so the bridge moves forward to origin/$branch again at its next check. To stay here: $ScriptName -AutoUpdate off$TaskArg"
    }
    return $true
}

switch ($PSCmdlet.ParameterSetName) {
    'Uninstall' {
        $task = Get-ExistingTask
        if (Test-Running) { Stop-Bridge (Get-LauncherPort (Read-Launcher)) }
        if ($task) {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
            Write-Host "Removed task '$TaskName'"
        } else {
            Write-Host "No task '$TaskName'"
        }
        $launcher = Read-Launcher
        if (Test-Path -LiteralPath $CmdPath) {
            Remove-Item -LiteralPath $CmdPath -Force
            Write-Host "Removed $CmdPath"
        }
        if (Test-Path -LiteralPath $LogPath) { Write-Host "Log kept: $LogPath" }
        if ($launcher.ContainsKey('GM_RUN_COPY')) { Write-Host "Run copy kept: $($launcher['GM_RUN_COPY'])" }
        return
    }

    'Restart' {
        if (-not (Get-ExistingTask)) { throw "No task '$TaskName'. Install it first." }
        $onPort = if ($PSBoundParameters.ContainsKey('Port')) { $Port } else { Get-LauncherPort (Read-Launcher) }
        Stop-Bridge $onPort
        Start-Bridge $onPort
        return
    }

    'Update' {
        $launcher = Read-Launcher
        $root = Get-RunCopy $launcher
        $branch = $ChannelBranch[(Get-LauncherChannel $launcher)]
        if ($Ref) {
            Invoke-Git $root fetch -q --tags origin $branch | Out-Null
            $target = & git -C $root rev-parse -q --verify "$Ref^{commit}"
            if ($LASTEXITCODE -ne 0 -or -not $target) { throw "No commit or tag '$Ref' in $root (fetched origin)." }
        } else {
            Invoke-Git $root fetch -q origin $branch | Out-Null
            $target = Invoke-Git $root rev-parse "origin/$branch"
        }
        if (Move-RunCopy $root $target $launcher) { Restart-IfInstalled $launcher }
        return
    }

    'Rollback' {
        $launcher = Read-Launcher
        $root = Get-RunCopy $launcher
        $previous = & git -C $root config --get $PreviousKey
        if ($LASTEXITCODE -ne 0 -or -not $previous) { throw "No earlier version recorded in ${root}: it hasn't been updated yet." }
        if (Move-RunCopy $root $previous $launcher) { Restart-IfInstalled $launcher }
        return
    }

    'Install' {
        # Anything not passed again is kept from the launcher already installed.
        $old = Read-Launcher
        $oldPort = Get-LauncherPort $old

        if ($PSBoundParameters.ContainsKey('AllowUsers')) {
            $users = @($AllowUsers | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
        } elseif ($old.ContainsKey('GM_ALLOW_USERS')) {
            $users = @($old['GM_ALLOW_USERS'] -split ',')
        } else {
            throw 'AllowUsers is needed on the first install: the Tailscale login(s) allowed in.'
        }
        if ($users.Count -eq 0) { throw 'AllowUsers needs at least one Tailscale login.' }
        foreach ($u in $users) {
            if ($u -match '[\s"%^&|<>]') { throw "Not a Tailscale login: '$u'" }
        }
        $allow = $users -join ','

        if (-not $PSBoundParameters.ContainsKey('Port') -and $old.ContainsKey('GM_PORT')) { $Port = [int]$old['GM_PORT'] }
        if (-not $HerdrSocketPath) { $HerdrSocketPath = if ($old.ContainsKey('HERDR_SOCKET_PATH')) { $old['HERDR_SOCKET_PATH'] } else { $DefaultSocket } }
        if (-not $AutoUpdate) { $AutoUpdate = if ($old.ContainsKey('GM_AUTO_UPDATE') -and $old['GM_AUTO_UPDATE'] -eq '0') { 'off' } else { 'on' } }
        if ($PSBoundParameters.ContainsKey('Groves')) {
            $grovesJson = if ($Groves.Trim() -eq 'none') { '' } else { $Groves.Trim() }
        } else {
            $grovesJson = if ($old.ContainsKey('GM_GROVES')) { $old['GM_GROVES'] } else { '' }
        }
        $groveIds = @(if ($grovesJson) { Assert-Groves $grovesJson })
        # Plain settings: passed (none removes), else kept from the launcher. The bridge
        # checks each origin itself and logs the ones it ignores.
        $origins = if ($PSBoundParameters.ContainsKey('TrustedOrigins')) { if ($TrustedOrigins.Trim() -eq 'none') { '' } else { (@($TrustedOrigins -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })) -join ',' } } elseif ($old.ContainsKey('GM_TRUSTED_ORIGINS')) { $old['GM_TRUSTED_ORIGINS'] } else { '' }
        if ($origins -match '[\s"%^&|<>]') { throw "TrustedOrigins are origins like https://desk.example.ts.net, comma-separated: $origins" }
        $bridgeName = if ($PSBoundParameters.ContainsKey('Name')) { if ($Name.Trim() -eq 'none') { '' } else { $Name.Trim() } } elseif ($old.ContainsKey('GM_NAME')) { $old['GM_NAME'] } else { '' }
        if ($bridgeName -match '["\r\n%^&|<>]') { throw "Name can't contain quotes, line breaks or any of % ^ & | < >: $bridgeName" }
        if (-not $Channel) { $Channel = Get-LauncherChannel $old }
        $channelBranchName = $ChannelBranch[$Channel]
        if (-not $RequireChecks) { $RequireChecks = if ($old.ContainsKey('GM_UPDATE_REQUIRE_CHECKS') -and $old['GM_UPDATE_REQUIRE_CHECKS'] -eq '1') { 'on' } else { 'off' } }

        # The run copy. A launcher from before run copies only has its cd line,
        # usually a dev checkout: that one is left behind for the default.
        if (-not $RunPath) {
            if ($old.ContainsKey('GM_RUN_COPY')) { $RunPath = $old['GM_RUN_COPY'] }
            else {
                $leaf = if ($TaskName -eq $DefaultTask) { 'run' } else { "run-$BaseName" }
                $RunPath = Join-Path (Join-Path $env:LOCALAPPDATA 'grove-bridge') $leaf
            }
        }
        $RunPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($RunPath).TrimEnd('\')
        $fresh = -not (Test-Path -LiteralPath (Join-Path $RunPath 'bridge\main.ts'))
        if ($fresh) {
            if ((Test-Path -LiteralPath $RunPath) -and @(Get-ChildItem -LiteralPath $RunPath -Force).Count) {
                throw "$RunPath exists and isn't a grove-bridge checkout. Pass another -RunPath."
            }
            $origin = & git -C $PSScriptRoot remote get-url origin
            if ($LASTEXITCODE -ne 0 -or -not $origin) { throw "Can't read the origin of the checkout this script is in, to clone the run copy from." }
            Write-Host "Cloning the run copy from $origin into $RunPath"
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $RunPath) | Out-Null
            & git clone -q --branch $channelBranchName $origin $RunPath
            if ($LASTEXITCODE -ne 0) { throw "git clone failed (exit $LASTEXITCODE). Does origin have a branch '$channelBranchName'?" }
        }
        Assert-RunCopy $RunPath
        # A run copy on another branch (a channel change, or one from before channels)
        # moves to the newest commit of its channel's branch. -Rollback doesn't undo it:
        # -Channel does. It is a run copy, so a local change stops it instead.
        $branch = Invoke-Git $RunPath rev-parse --abbrev-ref HEAD
        $switchTo = $null
        if ($branch -ne $channelBranchName) {
            if (Invoke-Git $RunPath status --porcelain --untracked-files=no) { throw "$RunPath has uncommitted changes, so it can't move to $channelBranchName; it is a run copy, so nothing should change it by hand." }
            Invoke-Git $RunPath fetch -q origin $channelBranchName | Out-Null
            $switchTo = Invoke-Git $RunPath rev-parse "origin/$channelBranchName"
        }

        $bun = Find-Bun
        foreach ($pair in @(@('RunPath', $RunPath), @('BunPath', $bun), @('HerdrSocketPath', $HerdrSocketPath), @('Launcher path', $CmdPath))) {
            Assert-CmdSafe $pair[0] $pair[1]
        }
        if ($fresh) { Install-Dependencies $RunPath }

        # A running bridge runs the old launcher, and cmd.exe reads a batch file
        # as it goes, so stop it before rewriting the file, and start it after.
        $wasRunning = Test-Running
        if ($wasRunning) { Stop-Bridge $oldPort }

        if ($switchTo) {
            $from = Invoke-Git $RunPath rev-parse HEAD
            # -B: the branch is made, or moved, to origin's tip, and tracks it.
            Invoke-Git $RunPath checkout -q -B $channelBranchName --track "origin/$channelBranchName" | Out-Null
            # The commit -Rollback would go back to was on the other branch: forget it.
            Test-Git $RunPath config --unset $PreviousKey | Out-Null
            Write-Host "Run copy moved from $branch ($($from.Substring(0, 7))) to $channelBranchName ($($switchTo.Substring(0, 7))), the $Channel channel."
            $files = @(Invoke-Git $RunPath diff --name-only $from $switchTo)
            if ($files | Where-Object { $_ -match '^(package\.json|bun\.lockb?)$' }) { Install-Dependencies $RunPath }
        }

        $lines = @(
            '@echo off'
            "rem grove-bridge, started at logon by the scheduled task `"$TaskName`"."
            "rem Written by scripts\windows\install-bridge-task.ps1; re-run it to change this file."
            "set `"GM_ALLOW_USERS=$allow`""
            "set `"HERDR_SOCKET_PATH=$HerdrSocketPath`""
        )
        if ($PSBoundParameters.ContainsKey('Port') -or $old.ContainsKey('GM_PORT')) { $lines += "set `"GM_PORT=$Port`"" }
        $lines += "set `"GM_UPDATE_CHANNEL=$Channel`""
        $lines += "set `"GM_AUTO_UPDATE=$(if ($AutoUpdate -eq 'on') { '1' } else { '0' })`""
        if ($RequireChecks -eq 'on') { $lines += 'set "GM_UPDATE_REQUIRE_CHECKS=1"' }
        if ($grovesJson) { $lines += "set `"GM_GROVES=$grovesJson`"" }
        if ($origins) { $lines += "set `"GM_TRUSTED_ORIGINS=$origins`"" }
        if ($bridgeName) { $lines += "set `"GM_NAME=$bridgeName`"" }
        $lines += @(
            "set `"GM_RUN_COPY=$RunPath`""
            'rem This file restarts the bridge when it exits, so the bridge only has to exit after an update.'
            'set "GM_SUPERVISED=1"'
            "cd /d `"$RunPath`""
            ':run'
            "echo [%date% %time%] starting bridge >> `"$LogPath`""
            "`"$bun`" bridge/main.ts >> `"$LogPath`" 2>&1"
            "echo [%date% %time%] bridge exited (%errorlevel%), starting it again in $RestartDelay s >> `"$LogPath`""
            "ping -n $($RestartDelay + 1) 127.0.0.1 > nul"
            'goto run'
        )
        New-Item -ItemType Directory -Force -Path $GroveDir | Out-Null
        # cmd.exe reads a batch file in the console code page; ANSI is right for
        # the paths here (ASCII in the usual case).
        Set-Content -LiteralPath $CmdPath -Value $lines -Encoding Default
        Write-Host "Wrote $CmdPath"
        if ($old.ContainsKey('RunFrom') -and $old['RunFrom'] -ne $RunPath) { Write-Host "The bridge now runs from $RunPath (was $($old['RunFrom']))." }
        Write-Host "Run copy: $RunPath. Channel: $Channel ($channelBranchName). Auto-update: $AutoUpdate. Green only: $RequireChecks."
        Write-Host "Groves: $(if ($groveIds.Count) { $groveIds -join ', ' } else { 'the one on PATH' })"
        Write-Host "Name: $(if ($bridgeName) { $bridgeName } else { 'the machine''s name' }). Trusted origins: $(if ($origins) { $origins } else { 'none besides its own' })"

        $conhost = Join-Path $env:SystemRoot 'System32\conhost.exe'
        $user = "$env:USERDOMAIN\$env:USERNAME"
        $action = New-ScheduledTaskAction -Execute $conhost -Argument "--headless cmd.exe /c `"$CmdPath`"" -WorkingDirectory $RunPath
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
            -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
        $verb = if (Get-ExistingTask) { 'Updated' } else { 'Registered' }
        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
            -Settings $settings -Description "grove-bridge from $RunPath. Log: $LogPath" -Force | Out-Null
        Write-Host "$verb task '$TaskName': runs at logon of $user, no window"

        $onPort = if ($PSBoundParameters.ContainsKey('Port') -or $old.ContainsKey('GM_PORT')) { $Port } else { $DefaultPort }
        if ($wasRunning) {
            Start-Bridge $onPort
        } elseif ($Start) {
            if (@(Get-Listeners $onPort).Count -gt 0) {
                Write-Host "Something already listens on port $onPort; not starting. Use -Restart to replace it."
            } else {
                Start-Bridge $onPort
            }
        } else {
            Write-Host "Starts at next logon. To start now: $ScriptName -Restart$TaskArg"
        }
    }
}
