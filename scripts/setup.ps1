# Create the isolated environment and install pinned dependencies.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$VenvDir = Join-Path $Root ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    $PyCommand = Get-Command py -ErrorAction SilentlyContinue
    if (-not $PyCommand) {
        throw "Python launcher 'py' was not found. Install Python 3.12 first: py install 3.12 -y"
    }
    Write-Host "Creating isolated virtual environment..."
    & py -3.12 -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create .venv" }
}

Write-Host "Installing pinned dependencies..."
& $VenvPython -m pip install --disable-pip-version-check -r requirements.lock
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }

Write-Host "Installing Project Pet in editable mode..."
& $VenvPython -m pip install --disable-pip-version-check --no-build-isolation --no-deps -e .
if ($LASTEXITCODE -ne 0) { throw "Editable install failed" }

& $VenvPython -m pip check
if ($LASTEXITCODE -ne 0) { throw "Dependency check failed" }

Write-Host "Environment is ready."
Write-Host "Run: powershell -ExecutionPolicy Bypass -File scripts\run.ps1"

