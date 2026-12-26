$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $VenvPython)) {
    throw "未找到项目虚拟环境。请先运行 scripts\setup.ps1。"
}
$PyInstallerVersion = & $VenvPython -c "import PyInstaller; print(PyInstaller.__version__)" 2>$null
if ($LASTEXITCODE -ne 0 -or -not $PyInstallerVersion) {
    throw "缺少打包构建依赖 PyInstaller。请运行：.venv\Scripts\python.exe -m pip install -r requirements-build.lock"
}

$Version = (& $VenvPython -c "import project_pet; print(project_pet.__version__)").Trim()
# 通过 Base64 传递 UTF-8 阶段名，避免 Windows PowerShell 5.1 原生 stdout 代码页误读中文。
$StageEncoded = (& $VenvPython -c "import base64; from project_pet.release_notes import CURRENT_STAGE; print(base64.b64encode(CURRENT_STAGE.encode('utf-8')).decode('ascii'))").Trim()
$Stage = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($StageEncoded))
$DistRoot = Join-Path $Root "dist"
$AppDir = Join-Path $DistRoot "ProjectPet"
$WorkDir = Join-Path $Root "build\pyinstaller"
$Icon = Join-Path $Root "assets\pet\default\pet.ico"
$Assets = Join-Path $Root "assets\pet\default"
$ShortcutScript = Join-Path $Root "scripts\create_shortcut.ps1"
$Entry = Join-Path $Root "src\project_pet\__main__.py"
if (-not (Test-Path -LiteralPath $Assets) -or -not (Test-Path -LiteralPath $Icon) -or -not (Test-Path -LiteralPath $Entry)) {
    throw "缺少打包所需素材或入口文件。"
}

# 仅清理本脚本的固定生成目录，不触碰备份、正式素材或用户数据。
if (Test-Path -LiteralPath $AppDir) { Remove-Item -LiteralPath $AppDir -Recurse -Force }
if (Test-Path -LiteralPath $WorkDir) { Remove-Item -LiteralPath $WorkDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $DistRoot, $WorkDir | Out-Null

$BuildArgs = @(
    "-m", "PyInstaller",
    "--noconfirm", "--clean", "--windowed",
    "--name", "ProjectPet",
    "--distpath", $DistRoot,
    "--workpath", $WorkDir,
    "--specpath", $WorkDir,
    "--icon", $Icon,
    "--paths", (Join-Path $Root "src"),
    "--add-data", "$Assets;assets\pet\default",
    "--add-data", "$ShortcutScript;scripts",
    "--hidden-import", "qasync",
    "--hidden-import", "soundcard",
    "--hidden-import", "soundcard.mediafoundation",
    # 瘦身：Pillow 只是开发期生成占位素材的依赖，源码里没有任何 import，
    # 之前会被误收集进包（约 13MB）；tkinter 属于 PyInstaller 的通用误收。
    "--exclude-module", "PIL",
    "--exclude-module", "PIL.Image",
    "--exclude-module", "PIL.ImageTk",
    "--exclude-module", "tkinter",
    $Entry
)
Write-Host "正在打包 Project Pet $Version（$Stage），PyInstaller $PyInstallerVersion..."
& $VenvPython @BuildArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 构建失败，退出码 $LASTEXITCODE" }

# 瘦身：纯 Widget 应用不会用到 Qt 的软件 OpenGL 兜底实现与自带翻译包。
# 这两项合计约 27MB，删除后不影响窗口、动画、托盘或 HTTPS 请求。
$InternalDir = Join-Path $AppDir "_internal"
foreach ($Obsolete in @(
    (Join-Path $InternalDir "PySide6\opengl32sw.dll"),
    (Join-Path $InternalDir "opengl32sw.dll"),
    (Join-Path $InternalDir "PySide6\translations")
)) {
    if (Test-Path -LiteralPath $Obsolete) {
        Remove-Item -LiteralPath $Obsolete -Recurse -Force
        Write-Host "已移除多余运行时：$Obsolete"
    }
}

$Exe = Join-Path $AppDir "ProjectPet.exe"
if (-not (Test-Path -LiteralPath $Exe)) { throw "构建结束但未找到 ProjectPet.exe" }
$BundledPet = Join-Path $AppDir "_internal\assets\pet\default\manifest.json"
$BundledShortcut = Join-Path $AppDir "_internal\scripts\create_shortcut.ps1"
if (-not (Test-Path -LiteralPath $BundledPet) -or -not (Test-Path -LiteralPath $BundledShortcut)) {
    throw "打包输出缺少资源文件（宠物清单或快捷方式脚本）。"
}

$BuiltAt = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss zzz")
$VersionFile = Join-Path $AppDir "VERSION.txt"
@(
    "Project Pet $Version（$Stage）",
    "入口：ProjectPet.exe（Windows x64，无控制台窗口）",
    "构建时间：$BuiltAt",
    "数据目录：%LOCALAPPDATA%\ProjectPet（与程序目录分离，升级覆盖本目录不会删除用户数据）",
    "升级方式：完全退出 Project Pet 后替换整个 ProjectPet 目录；应用已不再内置备份/恢复，如需保留长期数据请先自行冷复制本机 pet.db",
    "构建依赖：PyInstaller $PyInstallerVersion；详见源码仓库 requirements-build.lock"
) | Set-Content -LiteralPath $VersionFile -Encoding UTF8

$ExeHash = (Get-FileHash -LiteralPath $Exe -Algorithm SHA256).Hash.ToLowerInvariant()
$VersionHash = (Get-FileHash -LiteralPath $VersionFile -Algorithm SHA256).Hash.ToLowerInvariant()
@(
    "$ExeHash  ProjectPet.exe",
    "$VersionHash  VERSION.txt"
) | Set-Content -LiteralPath (Join-Path $AppDir "SHA256SUMS.txt") -Encoding ASCII

$ZipName = "ProjectPet-$Version-win-x64.zip"
$ZipPath = Join-Path $DistRoot $ZipName
if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
Compress-Archive -Path $AppDir -DestinationPath $ZipPath -CompressionLevel Optimal
$ZipHash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
[System.IO.File]::WriteAllText(
    "$ZipPath.sha256",
    "$ZipHash  $ZipName`n",
    (New-Object System.Text.UTF8Encoding($false))
)

Write-Host "打包完成：$Exe"
Write-Host "便携压缩包：$ZipPath"
Write-Host "压缩包 SHA-256：$ZipHash"
Write-Host "升级/恢复说明：$VersionFile"
