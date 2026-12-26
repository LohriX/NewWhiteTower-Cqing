param(
    [string]$Root = "",
    [string]$ShortcutDirectory = "",
    [string]$Name = "Project Pet.lnk",
    [string]$Executable = "",
    [string]$Arguments = "",
    [string]$WorkingDirectory = "",
    [string]$IconPath = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$HasExplicitArguments = $PSBoundParameters.ContainsKey("Arguments")

if (-not $Root) {
    $Root = Split-Path -Parent $PSScriptRoot
}
$Root = (Resolve-Path -LiteralPath $Root).Path
if (-not $Executable) {
    $Executable = Join-Path $Root ".venv\Scripts\pythonw.exe"
    if (-not (Test-Path -LiteralPath $Executable)) {
        $Executable = Join-Path $Root ".venv\Scripts\python.exe"
    }
}
if (-not (Test-Path -LiteralPath $Executable)) {
    throw "找不到快捷方式目标程序；源码运行请先执行 scripts\setup.ps1"
}
if (-not $HasExplicitArguments) {
    $Arguments = "-m project_pet"
}
if (-not $WorkingDirectory) {
    $WorkingDirectory = $Root
}
if (-not $IconPath) {
    $IconPath = Join-Path $Root "assets\pet\default\pet.ico"
}
if (-not $ShortcutDirectory) {
    $ShortcutDirectory = [Environment]::GetFolderPath("Desktop")
    if (-not $ShortcutDirectory) {
        $ShortcutDirectory = Join-Path $env:USERPROFILE "Desktop"
    }
}
New-Item -ItemType Directory -Force -Path $ShortcutDirectory | Out-Null

$ShortcutPath = Join-Path $ShortcutDirectory $Name
$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $Executable
$Shortcut.Arguments = $Arguments
$Shortcut.WorkingDirectory = $WorkingDirectory
$Shortcut.Description = "Project Pet · 桌面宠物"
if (Test-Path -LiteralPath $IconPath) {
    $Shortcut.IconLocation = "$IconPath,0"
}
$Shortcut.WindowStyle = 1
$Shortcut.Save()
Write-Output $ShortcutPath
