# Remove regenerable caches and packaging work directories; keep assets, dist and backups.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$removed = 0
foreach ($relative in @(".pytest_cache", "build\pyinstaller")) {
    $path = Join-Path $Root $relative
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Recurse -Force
        $removed++
    }
}
Get-ChildItem -Path "src", "tests", "tools" -Directory -Recurse -Filter "__pycache__" -ErrorAction SilentlyContinue |
    ForEach-Object {
        Remove-Item -LiteralPath $_.FullName -Recurse -Force
        $removed++
    }
Write-Output "Cleaned $removed regenerable cache/work items; assets, dist and build/backups are kept."
