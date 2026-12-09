# Keeps the FoodScan bot running on Windows: applies migrations, starts the bot,
# restarts it 10 s after any exit. Started at logon by the "FoodScan bot" scheduled task
# (see README, section "Постоянная работа на Windows"). Logs: var\bot.log (rotated at 5 MB).

Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONUTF8 = "1"
New-Item -ItemType Directory -Force var | Out-Null

# Only one copy may run: two bots with the same token steal each other's updates.
$mutex = New-Object System.Threading.Mutex($false, "Local\FoodScanBot")
if (-not $mutex.WaitOne(0)) { exit 0 }

$log = Join-Path $PSScriptRoot "var\bot.log"
try {
    while ($true) {
        if ((Test-Path $log) -and (Get-Item $log).Length -gt 5MB) {
            Move-Item $log "$log.1" -Force
        }
        Add-Content -Path $log -Encoding UTF8 -Value "=== start $(Get-Date -Format s) ==="
        # python -m alembic, not alembic.exe: the .exe launcher hangs on this machine
        cmd /c ".venv\Scripts\python.exe -m alembic upgrade head >> var\bot.log 2>&1"
        cmd /c ".venv\Scripts\python.exe -m bot.main >> var\bot.log 2>&1"
        if ($LASTEXITCODE -eq 3) {
            # The bot refused to start: it already runs on the server (webhook set). Do not retry.
            Add-Content -Path $log -Encoding UTF8 -Value "=== refused at $(Get-Date -Format s): the bot runs on the server, not restarting ==="
            break
        }
        Add-Content -Path $log -Encoding UTF8 -Value "=== exited with code $LASTEXITCODE at $(Get-Date -Format s), restarting in 10 s ==="
        Start-Sleep -Seconds 10
    }
}
finally {
    $mutex.ReleaseMutex()
}
