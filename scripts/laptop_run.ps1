# One check from this Windows laptop: pull state, run main.py, push state.
# Started every 3 minutes by Task Scheduler (scripts/laptop_install.ps1),
# hidden via scripts/laptop_run.vbs. Log: %LOCALAPPDATA%\bms-monitor\bms.log
#
# BookMyShow's Cloudflare lets this Windows client through while it often
# blocks GitHub's Linux runners. GitHub skips its own check while
# data/laptop_heartbeat.json is fresh, so the two never double-alert.

$ErrorActionPreference = 'Continue'
$repo = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $env:LOCALAPPDATA 'bms-monitor'
$log = Join-Path $logDir 'bms.log'
New-Item -ItemType Directory -Force $logDir | Out-Null

function Write-Log([string]$text) {
    Add-Content -Path $log -Value $text -Encoding utf8
}

# Run a native command, appending its output (stdout + stderr) to the log as
# UTF-8 text. $LASTEXITCODE is the command's exit code afterwards.
function Invoke-Logged([scriptblock]$command) {
    & $command 2>&1 | ForEach-Object { "$_" } | Add-Content -Path $log -Encoding utf8
}

# Read Python's UTF-8 output (emoji in alert titles) correctly.
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# Never overlap: skip if the previous check is still running.
$mutex = New-Object System.Threading.Mutex($false, 'Global\bms-monitor-laptop')
if (-not $mutex.WaitOne(0)) {
    Write-Log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') previous run still going; skipped"
    exit 0
}

try {
    Set-Location $repo
    Write-Log "=== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ==="

    # On a rebase conflict in a state file keep the laptop's (local, newer)
    # copy: during a rebase "theirs" is the commit being replayed, i.e. ours.
    Invoke-Logged { git pull --rebase -X theirs -q origin main }
    if ($LASTEXITCODE -ne 0) {
        git rebase --abort *> $null
        Write-Log 'git pull failed (offline?); using local state'
    }

    $env:LOOP_COUNT = '1'
    $env:DRY_RUN = 'false'
    $env:PYTHONIOENCODING = 'utf-8'
    Invoke-Logged { & "$repo\.venv\Scripts\python.exe" main.py }
    $code = $LASTEXITCODE

    # Tell GitHub the laptop checked (written even when BookMyShow refused:
    # that case has its own MONITOR NOT CHECKING alert).
    $now = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    $hb = "{`n  `"last_seen`": `"$now`",`n  `"runner`": `"laptop`"`n}`n"
    [System.IO.File]::WriteAllText((Join-Path $repo 'data\laptop_heartbeat.json'), $hb)

    git add data/bms_state*.json data/laptop_heartbeat.json
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) {
        Invoke-Logged { git commit -q -m 'chore: update bms_state.json [skip ci]' }
        foreach ($attempt in 1..3) {
            Invoke-Logged { git pull --rebase -X theirs -q origin main }
            if ($LASTEXITCODE -eq 0) {
                Invoke-Logged { git push -q origin HEAD:main }
                if ($LASTEXITCODE -eq 0) { Write-Log 'State pushed.'; break }
            } else {
                git rebase --abort *> $null
            }
            Write-Log "Push attempt $attempt failed; retrying..."
            Start-Sleep -Seconds (5 * $attempt)
        }
    }
    Write-Log "main.py exit $code"
}
finally {
    $mutex.ReleaseMutex()
    # Keep the log small.
    $lines = Get-Content $log -Tail 3000 -Encoding utf8
    Set-Content -Path $log -Value $lines -Encoding utf8
}
