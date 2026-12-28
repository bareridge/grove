# GH-223: the real upgrade a Windows user does, with the bridge service running, over a local origin that
# holds this commit as a release. Run by .github/workflows/windows-update.yml, one WAY per job:
#   installer           install.ps1 (Windows PowerShell 5.1) over a 1.2.3 install with a running bridge
#   installer-repair    install.ps1 (PowerShell 7) over an install the old way broke (the issue's table)
#   installer-blocked   install.ps1 with a program of the person's running from grove's environment: refused, nothing changed
#   update              grove update with a running bridge, a dependency file changed
#   update-no-bridge    the same without a bridge
#   update-blocked      grove update with a program of the person's running from grove's environment: refused, nothing changed
#   update-rolls-back   grove update to a release whose install fails: the old version still works, the bridge is back
# The runner's logon task ends at once, so the bridge is started by hand (`grove bridge run`), as a
# person's would be by the task; what that leaves unproven is in the pull request.
param([Parameter(Mandatory)][string]$Way)
$ErrorActionPreference = "Continue"
$PSNativeCommandUseErrorActionPreference = $false
$From = "v1.2.3"
$Origin = "file:///C:/origin.git"
$failed = @()
function Check($ok, $what) { if ($ok) { "ok   $what" } else { "FAIL $what"; $script:failed += $what } }
function Last($x) { ($x | Out-String).Trim() -split "`r?`n" | Select-Object -Last 1 }
function Grove-Works { $o = grove --version 2>&1; return ($LASTEXITCODE -eq 0), (Last $o) }
function Start-HandBridge { Start-Process grove -ArgumentList "bridge", "run" -WindowStyle Hidden; Start-Sleep 25 }
function Stop-All { schtasks /End /TN grove-bridge 2>&1 | Out-Null
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "bridge.? .?run|bridge/main.ts|time.sleep\(900\)" -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep 2 }

# --- the world: a local origin holding the last stable release and this commit as a release -------------
git config --global user.name "grove CI"; git config --global user.email "ci@example.com"
git config --global --add safe.directory "*"
$sha = (git rev-parse HEAD).Trim()
git clone -q --bare . C:\origin.git
git -C C:\origin.git branch -f ci-from "$From^{commit}"
git -C C:\origin.git branch -f ci $sha
git -C C:\origin.git tag -f v1.2.4-edge.900 $sha | Out-Null
# a later release that changes a dependency file, and one whose install cannot work
function New-Release($tag, $mutate) {
    $w = "C:\rel-$tag"; git clone -q C:\origin.git $w; git -C $w checkout -q $sha
    & $mutate $w
    # -f: edge has real tags of these names by now; this moves them only in the throwaway local origin
    git -C $w commit -qam $tag; git -C $w push -q origin "HEAD:refs/heads/ci-$tag"; git -C $w tag -f $tag | Out-Null; git -C $w push -q -f origin "refs/tags/$tag"
}
New-Release "v1.2.5-edge.1" { param($w) Add-Content "$w\pyproject.toml" "`n# release check: a changed file makes grove update reinstall`n" }
New-Release "v1.2.5-edge.2" { param($w) (Get-Content "$w\pyproject.toml" -Raw).Replace('dependencies = ["psutil>=6",', 'dependencies = ["grove-release-check-no-such-package>=9", "psutil>=6",') | Set-Content "$w\pyproject.toml" -NoNewline }

New-Item -ItemType Directory -Force C:\packs, C:\dev | Out-Null
$pack = "C:\dev\my-pack\main"
New-Item -ItemType Directory -Force C:\dev\my-pack | Out-Null
Copy-Item -Recurse .\examples\pack $pack
Set-Location $pack
git init -q -b main; "grove/" | Out-File -Encoding ascii .gitignore
function Set-Engine($json) { $j = Get-Content pack.json -Raw | ConvertFrom-Json; $j | Add-Member -Force engine ($json | ConvertFrom-Json); $j | ConvertTo-Json -Depth 9 | Set-Content pack.json -Encoding utf8; git add -A; git commit -qam engine }
git add -A; git commit -qm pack
git clone -q $Origin grove
git -C grove checkout -q $From
uv tool install --editable .\grove --constraints .\grove\constraints.txt 2>&1 | Select-Object -Last 2
grove setup install 2>&1 | Select-Object -Last 1
$works, $v = Grove-Works; "FROM installed: $v"; if (-not $works) { "cannot install $From"; exit 1 }
if ($Way -notmatch "no-bridge") { grove bridge setup --allow someone@example.com 2>&1 | Select-Object -Last 2; Start-HandBridge; "bridge: $(Last (grove bridge status 2>&1))" }
$envDir = Join-Path (uv tool dir | Select-Object -First 1) "grove"
$envPython = Join-Path $envDir "Scripts\python.exe"
$installer = "$env:GITHUB_WORKSPACE\install.ps1"
$ps5 = { param($a) powershell -NoProfile -ExecutionPolicy Bypass -File $installer -Pack file:///C:/packs/my-pack.git -Dev C:\dev -EngineUrl $Origin -NoClaude 2>&1 }
$gitLog = "$env:USERPROFILE\.grove\engine-update.log"; Remove-Item $gitLog -ErrorAction SilentlyContinue
function Wait-Helper { foreach ($i in 1..60) { Start-Sleep 3; if ((Test-Path $gitLog) -and ((Get-Content $gitLog -Raw) -match "done: grove is updated|FAILED|setup install failed")) { break } }
    if (Test-Path $gitLog) { "--- engine-update.log"; Get-Content $gitLog | Select-Object -Last 40 } else { "no engine-update.log" } }
function Hold-Env { Start-Process $envPython -ArgumentList "-c", '"import time; time.sleep(900)"' -WindowStyle Hidden; Start-Sleep 2
    $held = Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $envPython }; "holder running: $(@($held).Count)" }
# the pack follows the release under test
Set-Engine '{"tag": "v1.2.4-edge.900"}'

switch ($Way) {
  "installer" {
    $out = & $ps5; $out | Select-Object -Last 14; "installer exit $LASTEXITCODE"
    Check ($LASTEXITCODE -eq 0) "the installer exits 0 over a running bridge (Windows PowerShell 5.1)"
  }
  "installer-repair" {
    uv tool install --editable --reinstall .\grove --constraints .\grove\constraints.txt 2>&1 | Select-Object -Last 2   # the issue's broken state
    git -C grove fetch -q --tags origin; git -C grove checkout -q v1.2.4-edge.900
    uv tool install --editable --reinstall .\grove --constraints .\grove\constraints.txt 2>&1 | Select-Object -Last 2
    $works, $v = Grove-Works; "before the installer, grove works: $works"
    pwsh -NoProfile -File $installer -Pack file:///C:/packs/my-pack.git -Dev C:\dev -EngineUrl $Origin -NoClaude 2>&1 | Select-Object -Last 14; "installer exit $LASTEXITCODE"
    Check ($LASTEXITCODE -eq 0) "the installer exits 0 (PowerShell 7)"
  }
  "installer-blocked" {
    Hold-Env
    $out = & $ps5; $out | Select-Object -Last 8; "installer exit $LASTEXITCODE"
    Check ($LASTEXITCODE -ne 0) "the installer refuses"
    Check (($out | Out-String) -match "python.exe \(pid \d+\)") "it names what blocks"
    Check ((Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $envPython }).Count -ge 1) "the person's program was not stopped"
    $works, $v = Grove-Works; Check $works "grove still works: $v"
    Check ($v -notmatch "edge.900") "nothing was changed ($v)"
  }
  default {
    # grove update is the new code from here: install this release through the installer first
    $out = & $ps5; "installer exit $LASTEXITCODE"; if ($LASTEXITCODE -ne 0) { $out | Select-Object -Last 20; exit 1 }
    Set-Engine '{"channel": "edge"}'
    if ($Way -ne "update-no-bridge") { Stop-All; Start-HandBridge; "bridge: $(Last (grove bridge status 2>&1))" }
    $to = if ($Way -eq "update-rolls-back") { "v1.2.5-edge.2" } else { "v1.2.5-edge.1" }
    if ($Way -eq "update-blocked") { Hold-Env }
    $out = grove update --to $to 2>&1; $out | Select-Object -Last 12; "update exit $LASTEXITCODE"; $code = $LASTEXITCODE
    switch ($Way) {
      "update-blocked" {
        Check ($code -ne 0) "grove update refuses"
        Check (($out | Out-String) -match "python.exe \(pid \d+\)") "it names what blocks"
        Check ((Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $envPython }).Count -ge 1) "the person's program was not stopped"
        $works, $v = Grove-Works; Check $works "grove still works: $v"
        Check ((git -C grove describe --tags --exact-match) -match "edge.900") "nothing was changed: the engine is still at edge.900"
      }
      "update-rolls-back" {
        Wait-Helper
        $works, $v = Grove-Works; Check $works "the old grove works after the failed reinstall: $v"
        Check ((Get-Content $gitLog -Raw) -match "FAILED") "the log says it failed"
        Check ((Get-Content $gitLog -Raw) -match "the old environment is back") "the log says the old environment is back"
        Check ((Get-Content $gitLog -Raw) -match "the bridge service is started again|could not start the bridge service") "the helper tried to start the bridge service again"
        Check ((git -C grove describe --tags --exact-match) -match "edge.900") "the engine is back at the old release"
        Check (-not (Test-Path "$envDir.old")) "no environment is left aside"
      }
      default {
        Check ($code -eq 0) "grove update exits 0"
        Wait-Helper
        $works, $v = Grove-Works; Check $works "grove works after the update: $v"
        Check ((Get-Content $gitLog -Raw) -match "done: grove is updated") "the helper finished"
        Check ((git -C grove describe --tags --exact-match) -match "edge.1") "the engine is at the new release"
      }
    }
  }
}

# afterwards: what grove did with the bridge, then start it by hand as the logon task would (it ends at once here)
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "bridge.? .?run" } | ForEach-Object { "bridge process after: $($_.ProcessId) $($_.Name)" }
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "time.sleep\(900\)" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Stop-All
if ($Way -notmatch "blocked") {
  Start-HandBridge
  $ok = $false
  foreach ($i in 0..8) { Start-Sleep 10; $o = (grove notify --strict "Test" "Hello" 2>&1 | Out-String).Trim(); $c = $LASTEXITCODE
    "$(($i+1)*10) s: exit $c  $(($o -split "`n")[-1])"; if ($c -eq 0) { $ok = $true; break } }
  Check $ok "grove notify --strict reaches the bridge started by hand"
}
if ($failed.Count) { "FAILED: " + ($failed -join "; "); exit 1 }
"RESULT $Way ok"; exit 0
