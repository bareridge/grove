<#
.SYNOPSIS
  Put C:\dev on a Windows Dev Drive (ReFS, Defender performance mode), keeping every path the same.

.DESCRIPTION
  Shrinks C: by -SizeGB, makes a Dev Drive partition in that space and mounts it at the folder
  C:\dev (no drive letter), so every path stays C:\dev\... : git worktrees (their .git files
  hold absolute paths), grove, herdr, Claude Code's per-folder memory and scheduled tasks need
  no change. What was in C:\dev is copied onto it from C:\dev.old, which is kept until you
  delete it. uv's and npm's caches move to C:\dev\.cache (same drive: uv can hard-link again).

  Run it in an elevated Windows PowerShell started outside C:\dev, after closing everything that
  runs in C:\dev. Closing herdr's window is not enough: its server keeps every workspace's
  agents and shells running; "herdr server stop" ends them (claude --continue resumes a
  session afterwards). -Check only looks and reports; it changes nothing; elevated, it also
  reads how far C: can shrink. Directory junctions are not copied (an old worktree's .venv link
  to main's venv, say): it lists them first.

  Measured on one machine (28 GB, 289,000 files): the copy took 37 s; a 3,300-file checkout
  ~1.5x faster than on NTFS; small commands (git status, grove board) about the same, as their
  cost is starting git.exe and python.exe, which stay on C:. README: "A Dev Drive for <dev>".

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File devdrive.ps1 -Check
  powershell -ExecutionPolicy Bypass -File devdrive.ps1            # elevated; asks before it starts
#>
param(
    [int]$SizeGB = 200,
    [switch]$Check
)
$ErrorActionPreference = "Stop"
$Dev = "C:\dev"
$Old = "C:\dev.old"

function Say($msg, $color = "Gray") { Write-Host $msg -ForegroundColor $color }
function Ask($msg) {
    $a = Read-Host "$msg [y/N]"
    if ($a -notmatch '^(y|yes)$') { Say "Stopped. Nothing further was changed." Yellow; exit 1 }
}

# --- checks (also the whole of -Check) -------------------------------------------------------
$problems = @()
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
$build = [int](Get-CimInstance Win32_OperatingSystem).BuildNumber
Say "Windows build $build; elevated: $admin"
if ($build -lt 22621) { $problems += "Dev Drive needs Windows 11 22H2 (build 22621) or later." }
if (-not $Check -and -not $admin) { $problems += "Run it in an elevated PowerShell (Run as administrator)." }

$here = (Get-Location).Path
if ($here -like "$Dev*") { $problems += "This PowerShell is inside $Dev ($here): cd C:\ first." }
if (Test-Path $Old) { $problems += "$Old exists already: a previous run? Look at it, and move it away, before running again." }

$cpart = Get-Partition -DriveLetter C
try {
    $range = Get-PartitionSupportedSize -DriveLetter C -ErrorAction Stop
    $canShrinkGB = [math]::Floor(($cpart.Size - $range.SizeMin) / 1GB)
} catch {
    $canShrinkGB = $null  # reading it needs elevation: -Check without it says so
}
$freeGB = [math]::Floor((Get-Volume -DriveLetter C).SizeRemaining / 1GB)
$devGB = [math]::Round(((Get-ChildItem $Dev -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum) / 1GB, 1)
Say "C: free $freeGB GB; can shrink by up to $(if ($null -eq $canShrinkGB) { '? (needs elevation to read)' } else { "$canShrinkGB GB" }); C:\dev holds $devGB GB; Dev Drive size $SizeGB GB"
if ($SizeGB -lt 50) { $problems += "A Dev Drive is at least 50 GB." }
if ($null -ne $canShrinkGB -and $SizeGB -gt $canShrinkGB) { $problems += "C: can only shrink by $canShrinkGB GB now (unmovable files near its end: pagefile, hibernation file, restore points). Use -SizeGB $canShrinkGB or less." }
if ($null -eq $canShrinkGB -and -not $Check) { $problems += "Could not read how far C: can shrink." }
if ($devGB + 20 -gt $SizeGB) { $problems += "C:\dev ($devGB GB) leaves too little room in $SizeGB GB: raise -SizeGB." }

# What still has a working directory (or a program) inside C:\dev: grove's own check.
$holders = @(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like "$Dev\*" })
$grove = Get-Command grove -ErrorAction SilentlyContinue
if ($grove) {
    $out = & $grove.Source holders $Dev 2>$null
    if ($out -and $out -notmatch "^Nothing holds") { Say "Holding C:\dev now (grove holders):" Yellow; $out | ForEach-Object { Say "  $_" Yellow }; $problems += "Close what holds $Dev (above). Most of it is usually herdr's: its server keeps every workspace running after its window closes, so stop it with 'herdr server stop'. Anything left (an ssh tunnel, an editor): Stop-Process -Id <PID>." }
} elseif ($holders) { $problems += "Programs run from $Dev ($($holders.Count)): close them ('herdr server stop' for herdr's)." }

# Junctions are not copied (robocopy /XJ): say which, before anything changes.
if (Test-Path $Dev) {
    $links = @(Get-ChildItem $Dev -Recurse -Force -Attributes ReparsePoint -ErrorAction SilentlyContinue | Where-Object LinkType)
    foreach ($l in $links) { Say "Not copied ($($l.LinkType)): $($l.FullName) -> $($l.Target)" Yellow }
    if ($links) { Say "  (an old worktree's .venv link to main's venv is not needed: grove makes each worktree its own .venv)" }
    if ((Get-Item $Dev -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { $problems += "$Dev is a mounted volume already (a Dev Drive from an earlier run?): nothing to do." }
}
$tasks = @(Get-ScheduledTask | Where-Object { ($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments) $($_.WorkingDirectory)" }) -match [regex]::Escape($Dev) })
foreach ($t in $tasks) { Say "Scheduled task using C:\dev: $($t.TaskPath)$($t.TaskName) ($($t.State)): it keeps working (same paths); don't let it run mid-copy." }

if ($problems) { Say "`nNot ready:" Red; $problems | ForEach-Object { Say "  - $_" Red } }
if ($Check) { if (-not $problems) { Say "`nReady: run it again elevated, without -Check." Green }; exit ([int][bool]$problems) }
if ($problems) { exit 1 }

# --- the change ----------------------------------------------------------------------------
Say "`nThis will: shrink C: by $SizeGB GB; make a Dev Drive (ReFS) there, mounted at $Dev with no drive letter;" Cyan
Say "rename $Dev to $Old and copy it onto the Dev Drive; move uv's and npm's caches to $Dev\.cache." Cyan
Say "$Old is kept: delete it yourself once everything works." Cyan
Ask "Go ahead?"

# Only the enabled ones are paused, so only they are resumed: a task disabled on purpose stays so.
$paused = @($tasks | Where-Object { $_.State -ne "Disabled" })
foreach ($t in $paused) { Disable-ScheduledTask -InputObject $t | Out-Null; Say "paused task $($t.TaskName)" }

Say "1/6 rename $Dev -> $Old" Cyan
Rename-Item $Dev $Old   # fails, changing nothing, if anything still has a file open in it

Say "2/6 shrink C: by $SizeGB GB" Cyan
Resize-Partition -DriveLetter C -Size ($cpart.Size - $SizeGB * 1GB)

Say "3/6 new partition, formatted as a Dev Drive (ReFS)" Cyan
$part = New-Partition -DiskNumber $cpart.DiskNumber -UseMaximumSize
$part | Format-Volume -DevDrive -FileSystem ReFS -NewFileSystemLabel "dev" -Confirm:$false | Out-Null
New-Item -ItemType Directory $Dev | Out-Null
$part | Add-PartitionAccessPath -AccessPath "$Dev\"
fsutil devdrv trust "$Dev\" | Out-Null      # trusted: Defender scans it in performance mode
fsutil devdrv query "$Dev\" | Where-Object { $_.Trim() } | ForEach-Object { Say "  $_" }

Say "4/6 copy $Old -> $Dev (a few minutes for ~$devGB GB)" Cyan
robocopy $Old $Dev /E /COPY:DAT /DCOPY:DAT /XJ /MT:32 /R:1 /W:1 /NFL /NDL /NP /NJH
if ($LASTEXITCODE -ge 8) { Say "robocopy reported failures (exit $LASTEXITCODE): $Old is untouched; see above. Paused tasks stay paused until you enable them." Red; exit 1 }

Say "5/6 package caches onto the Dev Drive" Cyan
New-Item -ItemType Directory -Force "$Dev\.cache\uv", "$Dev\.cache\npm" | Out-Null
[Environment]::SetEnvironmentVariable("UV_CACHE_DIR", "$Dev\.cache\uv", "User")
[Environment]::SetEnvironmentVariable("npm_config_cache", "$Dev\.cache\npm", "User")

Say "6/6 check" Cyan
$bad = 0
Get-ChildItem $Dev -Directory | Where-Object { Test-Path "$($_.FullName)\main\.git" } | ForEach-Object {
    $base = "$($_.FullName)\main"
    $wt = git -C $base worktree list 2>&1
    $st = git -C $base status --porcelain 2>&1
    if ($LASTEXITCODE) { $bad++; Say "  $($_.Name): git failed: $st" Red } else { Say "  $($_.Name): ok, $(@($wt).Count) worktree(s)" Green }
}
$real = python -c "import os; print(os.path.realpath(r'$Dev'))" 2>$null
Say "  realpath of ${Dev}: $real"
foreach ($t in $paused) { Enable-ScheduledTask -InputObject $t | Out-Null; Say "resumed task $($t.TaskName)" }
if ($bad) { Say "`nSomething is off (above). $Old still has everything." Red; exit 1 }
Say "`nDone. $Dev is a Dev Drive. Open a new terminal (for UV_CACHE_DIR), start herdr, and check grove board." Green
Say "When you are happy, delete $Old (Remove-Item -Recurse -Force $Old) to get the $devGB GB back." Green
