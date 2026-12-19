# One-time setup: private virtual environment + model download (models about 1.1 GB, packages about 0.4 GB). Nothing is installed system-wide.
# Options:  .\setup.ps1 -Expressive   also fetches Chatterbox Nano (+550 MB)
#           .\setup.ps1 -Dev          also installs the test tools
param([switch]$Expressive, [switch]$Dev)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed with exit code $LASTEXITCODE" }
}

if (-not (Test-Path .venv\Scripts\python.exe)) {
    if (Get-Command uv -ErrorAction SilentlyContinue) { Invoke-Checked uv @("venv", "--python", "3.12", "--seed", ".venv") }
    elseif (Get-Command py -ErrorAction SilentlyContinue) { Invoke-Checked py @("-3.12", "-m", "venv", ".venv") }
    else { throw "Install Python 3.12 (python.org) or uv, then run setup again." }
}
$python = ".venv\Scripts\python.exe"
$requirements = @("-r", "requirements.txt")
if ($Dev) { $requirements += @("-r", "requirements-dev.txt") }
if (Get-Command uv -ErrorAction SilentlyContinue) { Invoke-Checked uv (@("pip", "install", "--python", $python) + $requirements) }
else { Invoke-Checked $python (@("-m", "pip", "install") + $requirements) }

$download = @("scripts\download_models.py")
if ($Expressive) { $download += @("--with", "chatterbox") }
Invoke-Checked $python $download
Write-Host "`nReady. Start with .\run.ps1 (or double-click run.bat)."
