# One-time setup without Docker (Windows PowerShell). Needs Python 3.11+ and Node 20+.
#   powershell -ExecutionPolicy Bypass -File scripts/setup.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
if (-not (Test-Path .venv)) { python -m venv .venv }
& .\.venv\Scripts\python.exe -m ensurepip --upgrade   # venvs made by uv have no pip
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -e "backend[local,dev]"
& .\.venv\Scripts\python.exe scripts\download_models.py
Push-Location backend; & ..\.venv\Scripts\python.exe -m callpilot.seed --if-empty; Pop-Location
Push-Location web; npm install; Pop-Location
Write-Host "Setup done. Start everything with: powershell -File scripts/dev.ps1"
