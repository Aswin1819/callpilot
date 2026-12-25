# Start API (8106), voice server (8206) and web (3106) without Docker. Ctrl+C stops all three.
#   powershell -ExecutionPolicy Bypass -File scripts/dev.ps1
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
$backend = Join-Path $root "backend"
$web = Join-Path $root "web"

$api = Start-Process -PassThru -NoNewWindow -WorkingDirectory $backend -FilePath $py `
  -ArgumentList "-m", "uvicorn", "callpilot.api.main:app", "--port", "8106"
$voice = Start-Process -PassThru -NoNewWindow -WorkingDirectory $backend -FilePath $py `
  -ArgumentList "-m", "uvicorn", "callpilot.voice.server:app", "--port", "8206"
$webProc = Start-Process -PassThru -NoNewWindow -WorkingDirectory $web -FilePath "npm.cmd" `
  -ArgumentList "run", "dev"
$procs = @($api, $voice, $webProc)

Write-Host "CallPilot: web http://localhost:3106  API http://localhost:8106/docs  voice ws://localhost:8206"
try {
  Wait-Process -Id ($procs | ForEach-Object { $_.Id })
} finally {
  foreach ($p in $procs) { Stop-Process -Id $p.Id -ErrorAction SilentlyContinue }
}
