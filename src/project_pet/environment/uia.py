"""读取 Windows 窗口标题与可访问文本，作为“看屏幕”的文字底稿。

只在用户明确要求看屏幕时调用一次，不后台持续读取；只取窗口标题与
``Text`` 控件（不读输入框的值），随后做脱敏并随本次视觉请求一起发送。
UI Automation 不可用、超时或任何异常都返回 ``None``，视觉链路继续走截图。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass

from project_pet.environment.activity import redact_sensitive

logger = logging.getLogger(__name__)

# 形如“密码: abc”“token=xxx”的片段整体打码；不碰普通句子。
_SECRET_RE = re.compile(
    r"(?i)(password|passwd|pwd|密码|口令|token|api[_\s-]?key|secret|验证码|私钥)"
    r"\s*[:：=]\s*\S+"
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MAX_TOTAL_CHARS = 4000


@dataclass(frozen=True)
class WindowText:
    """一个可见顶层窗口的标题、矩形与可读文本。"""

    title: str
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    text: tuple[str, ...] = ()


@dataclass(frozen=True)
class SceneText:
    """一次桌面文字快照；只保留解释屏幕所需的最小内容。"""

    foreground_title: str | None
    windows: tuple[WindowText, ...]

    def prompt_block(self, *, limit: int = 2000) -> str | None:
        """压成给视觉模型对照的文字块；没有可用内容时返回 ``None``。"""

        lines: list[str] = []
        if self.foreground_title:
            lines.append(f"前台窗口：{self.foreground_title}")
        for window in self.windows:
            text = " / ".join(window.text)
            if not window.title and not text:
                continue
            label = window.title or "（无标题窗口）"
            if text:
                lines.append(f"- 「{label}」：{text}")
            else:
                lines.append(f"- 「{label}」")
        block = "\n".join(line for line in lines if line.strip())
        if not block:
            return None
        return block if len(block) <= limit else block[: max(1, limit - 1)] + "…"


def _clean_text(value: object, *, maximum: int = 300) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = _CONTROL_RE.sub(" ", value)
    cleaned = " ".join(cleaned.split())
    cleaned = redact_sensitive(cleaned)
    cleaned = _SECRET_RE.sub(lambda match: match.group(1) + "：…", cleaned)
    return cleaned[:maximum].strip()


def _parse_payload(payload: object) -> SceneText | None:
    if isinstance(payload, dict):
        items = [payload]
    elif isinstance(payload, list):
        items = payload
    else:
        return None
    windows: list[WindowText] = []
    foreground: str | None = None
    total = 0
    for raw in items:
        if not isinstance(raw, dict):
            continue
        title = _clean_text(raw.get("title"), maximum=120)
        if not title and not raw.get("text"):
            continue
        if title and foreground is None and raw.get("foreground"):
            foreground = title
        texts: list[str] = []
        raw_text = raw.get("text")
        if isinstance(raw_text, str):
            raw_text = [raw_text]
        if isinstance(raw_text, list):
            for item in raw_text:
                cleaned = _clean_text(item, maximum=220)
                if cleaned and cleaned not in texts:
                    texts.append(cleaned)
                total += len(cleaned)
                if total >= _MAX_TOTAL_CHARS:
                    break
        windows.append(
            WindowText(
                title=title,
                x=int(raw.get("x") or 0),
                y=int(raw.get("y") or 0),
                width=int(raw.get("width") or 0),
                height=int(raw.get("height") or 0),
                text=tuple(texts),
            )
        )
        if total >= _MAX_TOTAL_CHARS:
            break
    if not windows:
        return None
    return SceneText(foreground_title=foreground, windows=tuple(windows))


# PowerShell 只在本机读 UI 自动化树；输出用标记包住，避免混入警告文本。
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class PetWin {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
}
"@
$A = [System.Windows.Automation.AutomationElement]
$root = $A::RootElement
$anyCondition = [System.Windows.Automation.Condition]::TrueCondition
$textType = [System.Windows.Automation.ControlType]::Text
$textCondition = New-Object System.Windows.Automation.PropertyCondition -ArgumentList $A::ControlTypeProperty, $textType
$handle = [PetWin]::GetForegroundWindow()
$builder = New-Object System.Text.StringBuilder 512
if ($handle -ne [IntPtr]::Zero) { [void][PetWin]::GetWindowText($handle, $builder, 512) }
$foregroundTitle = $builder.ToString().Trim()
$items = @()
foreach ($window in $root.FindAll([System.Windows.Automation.TreeScope]::Children, $anyCondition)) {
    try {
        $title = $window.Current.Name
        if ([string]::IsNullOrWhiteSpace($title)) { continue }
        $rect = $window.Current.BoundingRectangle
        if ($rect.Width -lt 80 -or $rect.Height -lt 80) { continue }
        $texts = @()
        foreach ($node in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $textCondition)) {
            $value = $node.Current.Name
            if (-not [string]::IsNullOrWhiteSpace($value)) { $texts += $value.Trim() }
            if ($texts.Count -ge 40) { break }
        }
        $items += [pscustomobject]@{
            title = $title
            foreground = ($title -eq $foregroundTitle)
            x = [int]$rect.X
            y = [int]$rect.Y
            width = [int]$rect.Width
            height = [int]$rect.Height
            text = @($texts | Select-Object -Unique -First 40)
        }
        if ($items.Count -ge 8) { break }
    } catch { continue }
}
Write-Output '<PET_UIA>'
Write-Output (ConvertTo-Json -InputObject @($items) -Compress -Depth 4)
Write-Output '</PET_UIA>'
"""


def read_scene_text(*, timeout: float = 5.0) -> SceneText | None:
    """读一次桌面窗口文字；失败返回 ``None``，绝不抛给主循环。"""

    executable = shutil.which("powershell.exe") or shutil.which("pwsh")
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        logger.debug("读取窗口文字失败", exc_info=True)
        return None
    output = completed.stdout or ""
    start = output.find("<PET_UIA>")
    end = output.find("</PET_UIA>")
    if start < 0 or end <= start:
        return None
    payload_text = output[start + len("<PET_UIA>") : end].strip()
    if not payload_text:
        return None
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError:
        return None
    return _parse_payload(payload)
