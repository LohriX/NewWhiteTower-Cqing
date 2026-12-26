param([switch]$Debug, [switch]$Inspector, [switch]$Changelog, [switch]$Chat)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    throw "Environment not found. Run scripts\setup.ps1 first."
}

$RunArgs = @("-m", "project_pet")
if ($Debug) { $RunArgs += "--debug" }
if ($Inspector) { $RunArgs += "--inspector" }
if ($Changelog) { $RunArgs += "--changelog" }
if ($Chat) { $RunArgs += "--chat" }
& $VenvPython @RunArgs
exit $LASTEXITCODE
