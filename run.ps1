# Starts Narratune on http://127.0.0.1:8170/ and opens your browser. Extra arguments are passed through (--port, --no-browser).
Set-Location $PSScriptRoot
if (-not (Test-Path .venv\Scripts\python.exe)) { Write-Host "Run .\setup.ps1 first."; exit 1 }
& .venv\Scripts\python.exe -m narratune.server @args
