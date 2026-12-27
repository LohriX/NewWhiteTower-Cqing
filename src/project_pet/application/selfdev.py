"""自改工坊：聊天触发提案，用户确认后才在隔离副本测试并尝试应用。

桌宠永远拿不到 shell、任意写文件或自动应用权限。模型只能从允许的源码/文档里
提出小范围精确替换；真正的写回只发生在本模块的用户确认执行器里，而且先在
不含 .git/.venv 的临时副本运行 compileall 与全量 pytest，全部通过才写回。
"""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from project_pet.application.narrative import local_day_bounds
from project_pet.cognition.service import CognitionService
from project_pet.domain.selfdev import (
    ProposalStatus,
    SelfDevChange,
    SelfDevProposal,
)
from project_pet.infrastructure.paths import user_data_dir
from project_pet.state.service import PetStateService, utc_now

logger = logging.getLogger(__name__)

DEFAULT_MAX_PROPOSALS_PER_DAY = 6
HARD_MAX_PROPOSALS_PER_DAY = 12
_MAX_FILES_IN_PROPOSAL = 3
_MAX_FILE_CHARS = 9_000
_MAX_EDITS = 6
_MAX_PROMPT_CHARS = 32_000
_MSGS_PER_PROPOSAL = 2

_CHANGE_ACTION = (
    r"(?:改|改一下|改掉|改成|改为|改得|修改|调整|重写|新增|添加|加上|加个|加一个|实现|修复|"
    r"优化|完善|升级|去掉|删除|替换|换成|换掉|扩展|增强)"
)
_CHANGE_TARGET = (
    r"(?:代码|项目|程序|功能|模块|页面|台词|文案|行为|作品|游戏|界面|显示|逻辑|bug|工坊|"
    r"观察窗|气泡|房间|像素画|小诗|故事|实验|标题|按钮|布局|README|readme|文档|问候|提醒|"
    r"回复|句子|文字|颜色|声音|动画|动作|人设|性格)"
)
_INTENT_PATTERN = re.compile(
    rf"{_CHANGE_ACTION}.{{0,20}}{_CHANGE_TARGET}|{_CHANGE_TARGET}.{{0,12}}{_CHANGE_ACTION}"
)
_EXPLICIT_SELFDEV = re.compile(r"自改工坊|改代码|修改代码|改一下项目|修改项目代码|写个补丁")


def wants_code_change(text: str) -> bool:
    """本地规则判断：只有明确的“改项目/加功能/修 bug”才触发提案，普通聊天不触发。"""

    if not isinstance(text, str):
        return False
    cleaned = " ".join(text.split()).strip()
    if not cleaned or len(cleaned) > 1200:
        return False
    if _EXPLICIT_SELFDEV.search(cleaned):
        return True
    return bool(_INTENT_PATTERN.search(cleaned))


@dataclass(frozen=True)
class SelfDevConfig:
    enabled: bool = False
    workspace: str = ""
    max_proposals_per_day: int = DEFAULT_MAX_PROPOSALS_PER_DAY


class SelfDevConfigError(ValueError):
    pass


def selfdev_config_path() -> Path:
    override = os.environ.get("PROJECT_PET_SELFDEV_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    return user_data_dir() / "selfdev.json"


def default_workspace() -> Path | None:
    """源码 checkout 的默认工作区；打包后的临时目录不会自动当作可改项目。"""

    override = os.environ.get("PROJECT_PET_WORKSPACE")
    if override:
        candidate = Path(override).expanduser().resolve()
    else:
        candidate = Path(__file__).resolve().parents[3]
    if (candidate / "src" / "project_pet").is_dir() and (candidate / "pyproject.toml").is_file():
        return candidate
    return None


def load_selfdev_config(path: Path | str | None = None) -> SelfDevConfig:
    target = Path(path) if path is not None else selfdev_config_path()
    if not target.exists():
        return SelfDevConfig()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SelfDevConfigError(f"读取 selfdev.json 失败：{type(exc).__name__}") from exc
    if not isinstance(raw, dict):
        raise SelfDevConfigError("selfdev.json 顶层必须是对象")
    if set(raw) - {"enabled", "workspace", "max_proposals_per_day"}:
        raise SelfDevConfigError("selfdev.json 包含不支持的字段")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise SelfDevConfigError("enabled 必须是布尔值")
    workspace = raw.get("workspace", "")
    if not isinstance(workspace, str) or len(workspace) > 500:
        raise SelfDevConfigError("workspace 必须是不超过 500 字符的路径字符串")
    limit = raw.get("max_proposals_per_day", DEFAULT_MAX_PROPOSALS_PER_DAY)
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= HARD_MAX_PROPOSALS_PER_DAY
    ):
        raise SelfDevConfigError(
            f"max_proposals_per_day 必须是 1 到 {HARD_MAX_PROPOSALS_PER_DAY} 的整数"
        )
    return SelfDevConfig(enabled=enabled, workspace=workspace.strip(), max_proposals_per_day=limit)


def resolve_workspace(configured: str = "") -> Path | None:
    if configured:
        candidate = Path(configured).expanduser().resolve()
        if (candidate / "src" / "project_pet").is_dir() and (candidate / "pyproject.toml").is_file():
            return candidate
        return None
    return default_workspace()


_ALLOWED_TOP_FILES = frozenset({"README.md", "PROJECT.md", "CURRENT_STATUS.md", "CHANGELOG.md"})
_ALLOWED_ROOTS = ("src/project_pet/", "tests/", "docs/")
_BLOCKED_PARTS = frozenset({".git", ".venv", "build", "dist", "__pycache__", ".pytest_cache", ".tmp"})
_GUARDED_SOURCE_PREFIXES = (
    "src/project_pet/cognition/",
    "src/project_pet/infrastructure/",
    "src/project_pet/application/selfdev.py",
    "src/project_pet/application/runtime.py",
    "src/project_pet/application/window_lifecycle.py",
    "src/project_pet/application/cognition_scheduler.py",
    "src/project_pet/application/agency.py",
    "src/project_pet/bootstrap.py",
    "src/project_pet/__main__.py",
    "src/project_pet/presentation/observer/window.py",
    "src/project_pet/presentation/observer/selfdev_page.py",
    "src/project_pet/presentation/observer/__init__.py",
)
_GUARDED_TEST_FILES = frozenset(
    {
        "tests/test_selfdev.py",
        "tests/test_usage_ledger.py",
        "tests/test_cognition_slim.py",
        "tests/test_bootstrap_wiring.py",
        "tests/test_state_database.py",
        "tests/test_agency.py",
        "tests/test_web_reading.py",
        "tests/test_web_search.py",
        "tests/test_vision.py",
        "tests/process_acceptance.py",
    }
)
_SENSITIVE_WORDS = ("secret", "credential", "password", "token", "api_key", "apikey", ".env")


def editable_reason(workspace: Path, relpath: str) -> str | None:
    """返回 None 表示允许；否则返回给用户看的拒绝原因。"""

    if not isinstance(relpath, str) or not relpath.strip() or len(relpath) > 240:
        return "路径不合法"
    if "\\" in relpath or relpath.startswith("/") or ":" in relpath:
        return "只接受工作区内的相对路径"
    pure = PurePosixPath(relpath)
    if any(part in {"", ".", ".."} for part in pure.parts):
        return "路径包含越级或空片段"
    normalized = pure.as_posix()
    lowered = normalized.casefold()
    parts = set(pure.parts)
    if parts & _BLOCKED_PARTS:
        return "这是敏感/构建/版本控制目录，自改工坊永不触碰"
    if any(word in lowered for word in _SENSITIVE_WORDS):
        return "路径看起来像凭据或密钥文件"
    suffix = pure.suffix.casefold()
    if suffix not in {".py", ".md", ".json"}:
        return "只允许 Python 源码、Markdown 文档和示例 JSON"
    if suffix == ".json":
        if len(pure.parts) != 2 or pure.parts[0] != "config" or not pure.name.endswith(".example.json"):
            return "JSON 只允许 config/*.example.json 示例配置"
    elif normalized in _ALLOWED_TOP_FILES:
        pass
    elif normalized.startswith("docs/"):
        if suffix != ".md":
            return "docs 只允许 Markdown 文档"
    elif normalized.startswith(_ALLOWED_ROOTS):
        if suffix != ".py":
            return "源码目录只允许 Python 文件"
    else:
        return "不在允许的源码、测试、文档或示例配置范围内"
    if normalized.startswith(_GUARDED_SOURCE_PREFIXES):
        return "这是启动、自改、预算、权限、网络或数据库护栏，禁止自动改动"
    if normalized in _GUARDED_TEST_FILES or normalized.startswith("tests/test_selfdev"):
        return "这是自改或安全护栏测试，禁止自动改动"
    root = workspace.resolve()
    target = workspace / normalized
    try:
        resolved = target.resolve(strict=False)
        resolved.relative_to(root)
    except (OSError, ValueError):
        return "路径解析后逃出了工作区"
    if target.is_symlink():
        return "不允许修改符号链接"
    return None


def editable_files(workspace: Path) -> tuple[str, ...]:
    """列出当前工作区里真正可被提案修改的既有文件。"""

    found: list[str] = []
    try:
        for path in workspace.rglob("*"):
            if not path.is_file():
                continue
            try:
                rel = path.relative_to(workspace).as_posix()
            except ValueError:
                continue
            if editable_reason(workspace, rel) is None:
                found.append(rel)
    except OSError:
        logger.exception("扫描自改工作区失败")
    return tuple(sorted(found))


def _parse_json_object(raw: str | None) -> dict[str, Any] | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            return None
        try:
            value = json.loads(match.group(0))
            return value if isinstance(value, dict) else None
        except json.JSONDecodeError:
            return None


def _clip(value: object, maximum: int, fallback: str = "") -> str:
    if not isinstance(value, str):
        return fallback
    text = " ".join(value.split()).strip()
    if not text:
        return fallback
    return text if len(text) <= maximum else text[: max(1, maximum - 1)] + "…"


def _tail(value: str, maximum: int = 1_800) -> str:
    return value if len(value) <= maximum else value[-maximum:]


_FALLBACK_HINTS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("台词", "气泡", "口头禅", "语气", "说话"), ("src/project_pet/presentation/lines.py", "src/project_pet/application/persona.py")),
    (("作品", "诗", "故事", "游戏", "迷宫", "房间", "像素画", "实验", "工坊"), ("src/project_pet/workshop/engine.py", "src/project_pet/presentation/observer/workshop_page.py", "src/project_pet/application/workshop.py")),
    (("阅读", "订阅", "见闻", "文章"), ("src/project_pet/presentation/observer/web_page.py", "src/project_pet/application/web_reading.py")),
    (("记忆", "回忆", "忘记"), ("src/project_pet/presentation/observer/memory_page.py", "src/project_pet/application/memory_service.py")),
)


def _fallback_files(request: str, allowed: tuple[str, ...]) -> list[str]:
    chosen: list[str] = []
    for cues, candidates in _FALLBACK_HINTS:
        if not any(cue in request for cue in cues):
            continue
        for candidate in candidates:
            if candidate in allowed and candidate not in chosen:
                chosen.append(candidate)
        if len(chosen) >= _MAX_FILES_IN_PROPOSAL:
            break
    if not chosen:
        for candidate in ("src/project_pet/presentation/lines.py", "README.md"):
            if candidate in allowed and candidate not in chosen:
                chosen.append(candidate)
    return chosen[:_MAX_FILES_IN_PROPOSAL]


def _file_brief(path: Path) -> str:
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith(("#", '"""', "from ", "import ")):
                return _clip(stripped, 70)
    except (OSError, UnicodeDecodeError):
        pass
    return ""


class SelfDevService:
    """提案生成与用户确认后的隔离执行器；不向模型开放任何文件写入能力。"""

    def __init__(
        self,
        repo: object,
        state: PetStateService,
        cognition: CognitionService | None = None,
        *,
        workspace: Path | None,
        backup_root: Path,
        enabled: bool = True,
        max_proposals_per_day: int = DEFAULT_MAX_PROPOSALS_PER_DAY,
        clock: Callable[[], datetime] = utc_now,
        command_runner: Callable[[list[str], Path, float], tuple[int, str]] | None = None,
    ) -> None:
        self._repo = repo
        self._state = state
        self._cognition = cognition
        self._workspace = None if workspace is None else Path(workspace).resolve()
        self._backup_root = Path(backup_root).resolve()
        self._enabled = bool(enabled)
        self._limit = max(1, min(int(max_proposals_per_day), HARD_MAX_PROPOSALS_PER_DAY))
        self._clock = clock
        self._runner = command_runner if command_runner is not None else self._default_runner
        self._applying: set[int] = set()
        self._proposing = False

    @staticmethod
    def _default_runner(
        command: list[str], cwd: Path, timeout: float
    ) -> tuple[int, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(cwd / "src")
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            completed = subprocess.run(
                command,
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            output = (completed.stdout or "") + ("\n" + completed.stderr if completed.stderr else "")
            return completed.returncode, output
        except subprocess.TimeoutExpired as exc:
            output = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
            return 124, f"命令超时（{int(timeout)} 秒）\n{output}"
        except OSError as exc:
            return 127, f"无法启动测试命令：{type(exc).__name__}"

    # ------------------------------------------------------------------ 配置与状态

    @property
    def available(self) -> bool:
        return bool(
            self._enabled
            and self._workspace is not None
            and (self._workspace / "src" / "project_pet").is_dir()
        )

    @property
    def workspace(self) -> Path | None:
        return self._workspace

    @property
    def config(self) -> SelfDevConfig:
        return SelfDevConfig(
            enabled=self.available,
            workspace="" if self._workspace is None else str(self._workspace),
            max_proposals_per_day=self._limit,
        )

    @property
    def status_text(self) -> str:
        if not self._enabled:
            return "自改工坊未启用 · 聊天不会生成改动提案"
        if self._workspace is None:
            return "没有可编辑的源码工作区 · 自改工坊暂不可用"
        return "已启用 · 只生成待确认提案；你点“应用”后才在隔离副本测试并尝试写回"

    def accepts_chat(self, text: str) -> bool:
        return self.available and self._cognition is not None and wants_code_change(text)

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = self._clock() if supplied is None else supplied
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("自改时钟必须返回带时区的时间")
        return value.astimezone(timezone.utc)

    def list_proposals(self, *, limit: int = 30) -> tuple[SelfDevProposal, ...]:
        return self._repo.list(limit=limit)

    def _count_today(self, moment: datetime) -> int:
        start, _end = local_day_bounds(moment)
        return int(self._repo.count_since(start))

    def _event(self, kind: str, message: str, metadata: dict[str, object]) -> None:
        try:
            self._state.record_event(kind, message, metadata)
        except Exception:
            logger.exception("记录自改工坊事件失败；提案状态仍保存在数据库中")

    # ------------------------------------------------------------------ 聊天 → 提案

    async def maybe_propose(self, message: str, *, now: datetime | None = None) -> SelfDevProposal | None:
        if not self.accepts_chat(message):
            return None
        assert self._cognition is not None and self._workspace is not None
        moment = self._now(now)
        if self._count_today(moment) >= self._limit:
            self._event(
                "selfdev_limited",
                "今天的自改提案数量已到上限，明天再继续想。",
                {"limit": self._limit},
            )
            return None
        allowed = editable_files(self._workspace)
        if not allowed:
            self._event("selfdev_failed", "没有可编辑的源码或文档，无法形成提案。", {"reason": "no_allowed_files"})
            return None

        if self._proposing:
            return None
        self._proposing = True
        try:
            try:
                proposal = await self._generate(message, allowed, moment)
            except Exception:
                logger.exception("生成自改提案失败")
                proposal = None
            if proposal is None:
                self._event(
                    "selfdev_failed",
                    "这次没整理成可用的代码改动提案；项目文件没有被改动。",
                    {"reason": "model_or_validation_failed"},
                )
                return None
            saved = self._repo.save(proposal)
            self._event(
                "selfdev_proposed",
                f"把聊天里的改动想法写成了待确认提案《{saved.title}》",
                {"proposal_id": saved.id, "files": list(saved.files), "title": saved.title},
            )
            return saved
        finally:
            self._proposing = False

    async def _generate(
        self, message: str, allowed: tuple[str, ...], moment: datetime
    ) -> SelfDevProposal | None:
        assert self._cognition is not None and self._workspace is not None
        selected = await self._select_files(message, allowed)
        if not selected:
            return None

        blocks: list[str] = []
        remaining = _MAX_PROMPT_CHARS
        header = f"用户请求：{message}\n\n以下文件是本次允许编辑的内容：\n"
        remaining -= len(header)
        for rel in selected:
            path = self._workspace / rel
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            clipped = content[:_MAX_FILE_CHARS]
            warning = (
                "\n[...文件内容较长，只展示前 9000 字符；不要修改未展示的部分]"
                if len(content) > _MAX_FILE_CHARS
                else ""
            )
            block = f"\n<<<FILE {rel}>>>\n{clipped}{warning}\n<<<END FILE>>>\n"
            if len(block) > remaining:
                break
            blocks.append(block)
            remaining -= len(block)
        if not blocks:
            return None

        system = (
            "你是 Project Pet 的受控代码工坊编辑器。你只能提出小范围、可审阅的源码或文档改动；"
            "不能执行命令、读写其他文件、修改受保护文件，也不能要求用户提供凭据。"
            "只输出严格 JSON，不要解释或 Markdown 代码块："
            '{"title":"不超过24字","summary":"不超过80字","rationale":"不超过100字",'
            '"edits":[{"path":"文件路径","old_text":"文件中唯一存在的旧片段",'
            '"new_text":"替换后的新片段"}]}。'
            "要求：最多 6 处编辑；old_text 必须从给定文件内容里逐字符原样复制且只出现一次；"
            "每处改动保持小而完整，不要整文件重写；不要改测试期望、权限、预算、启动或数据库。"
            "如果请求落在禁止范围或信息不足，输出 {\"refuse\":\"简短原因\"}。"
        )
        user = header + "".join(blocks) + f"\n用户原始请求：{message}"
        raw = await self._cognition.generate_code_json(
            system=system, user=user, max_tokens=2_000
        )
        payload = _parse_json_object(raw)
        if payload is None or payload.get("refuse"):
            return None
        edits = payload.get("edits")
        if not isinstance(edits, list) or not 1 <= len(edits) <= _MAX_EDITS:
            return None
        return self._build_proposal(message, payload, edits, moment)

    async def _select_files(self, message: str, allowed: tuple[str, ...]) -> list[str]:
        assert self._cognition is not None and self._workspace is not None
        lines: list[str] = []
        for rel in allowed:
            brief = _file_brief(self._workspace / rel)
            lines.append(f"- {rel}" + (f" — {brief}" if brief else ""))
        system = (
            "你是 Project Pet 的代码工坊规划器。根据用户请求，从给定候选路径里选出最相关的"
            f" 1 到 {_MAX_FILES_IN_PROPOSAL} 个已有文件；只能选列表里的路径。"
            "只输出严格 JSON，不要解释或代码块："
            '{"files":["路径1","路径2"],"reason":"不超过60字"}。'
            "如果请求是在要求改项目代码/文档，就选出最需要改的文件；如果请求不明确或涉及禁止改动的内容，"
            '输出 {"files":[],"reason":"原因"}。'
        )
        user = f"用户请求：{message}\n\n候选文件：\n" + "\n".join(lines)
        raw = await self._cognition.generate_code_json(
            system=system, user=user[:_MAX_PROMPT_CHARS], max_tokens=220
        )
        payload = _parse_json_object(raw)
        picked: list[str] = []
        if payload and isinstance(payload.get("files"), list):
            for value in payload["files"]:
                if (
                    isinstance(value, str)
                    and value in allowed
                    and editable_reason(self._workspace, value) is None
                    and value not in picked
                ):
                    picked.append(value)
                if len(picked) >= _MAX_FILES_IN_PROPOSAL:
                    break
        if picked:
            return picked
        if payload and payload.get("files") == []:
            return []
        return _fallback_files(message, allowed)

    def _build_proposal(
        self,
        message: str,
        payload: dict[str, Any],
        edits: list[Any],
        moment: datetime,
    ) -> SelfDevProposal | None:
        assert self._workspace is not None
        working: dict[str, str] = {}
        originals: dict[str, str] = {}
        changes: list[SelfDevChange] = []
        for item in edits:
            if not isinstance(item, dict):
                return None
            path_value = item.get("path")
            old_value = item.get("old_text")
            new_value = item.get("new_text")
            if not all(isinstance(value, str) for value in (path_value, old_value, new_value)):
                return None
            rel = path_value.strip()
            if editable_reason(self._workspace, rel) is not None:
                return None
            if not old_value or len(old_value) > 24_000 or len(new_value) > 24_000:
                return None
            target = self._workspace / rel
            if not target.is_file():
                return None
            if rel not in originals:
                try:
                    originals[rel] = target.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    return None
                working[rel] = originals[rel]
            current = working[rel]
            if current.count(old_value) != 1:
                return None
            updated = current.replace(old_value, new_value, 1)
            if updated == current or len(updated) > 120_000:
                return None
            working[rel] = updated
            try:
                changes.append(SelfDevChange(rel, old_value, new_value))
            except (TypeError, ValueError):
                return None
        if not changes:
            return None
        diff_parts: list[str] = []
        for rel in originals:
            diff_parts.extend(
                difflib.unified_diff(
                    originals[rel].splitlines(keepends=True),
                    working[rel].splitlines(keepends=True),
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                    n=3,
                )
            )
        diff = "".join(diff_parts).strip()
        if not diff:
            return None
        diff = diff[:40_000]
        title = _clip(payload.get("title"), 120, "来自聊天的改动提案")
        summary = _clip(payload.get("summary"), 600)
        rationale = _clip(payload.get("rationale"), 800)
        return SelfDevProposal(
            id=0,
            source_message=message,
            title=title,
            summary=summary,
            rationale=rationale,
            diff=diff,
            changes=tuple(changes),
            status=ProposalStatus.PROPOSED,
            created_at=moment,
        )

    # ------------------------------------------------------------------ 用户确认 → 应用

    def _content_after_changes(
        self, original: str, changes: list[SelfDevChange]
    ) -> str:
        current = original
        for change in changes:
            if current.count(change.old_text) != 1:
                raise ValueError("文件当前内容已变化，旧片段不再唯一匹配")
            current = current.replace(change.old_text, change.new_text, 1)
        return current

    def _prepare_current(
        self, proposal: SelfDevProposal
    ) -> tuple[dict[str, str], dict[str, str]]:
        """读取当前真实文件并验证所有改动仍可精确应用，返回原内容与目标内容。"""

        assert self._workspace is not None
        originals: dict[str, str] = {}
        finals: dict[str, str] = {}
        by_file: dict[str, list[SelfDevChange]] = {}
        for change in proposal.changes:
            if editable_reason(self._workspace, change.path) is not None:
                raise ValueError("提案包含不允许修改的路径")
            by_file.setdefault(change.path, []).append(change)
        for rel, changes in by_file.items():
            target = self._workspace / rel
            if not target.is_file() or target.is_symlink():
                raise ValueError("目标文件不存在或已被替换为符号链接")
            try:
                original = target.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise ValueError("无法读取目标文件") from exc
            originals[rel] = original
            finals[rel] = self._content_after_changes(original, changes)
        return originals, finals

    def _copy_workspace(self, destination: Path) -> None:
        assert self._workspace is not None

        def ignore(_directory: str, names: list[str]) -> set[str]:
            ignored = {".git", ".venv", "build", "dist", "__pycache__", ".pytest_cache", ".tmp"}
            return {name for name in names if name in ignored or name.endswith(".pyc")}

        shutil.copytree(self._workspace, destination, ignore=ignore, dirs_exist_ok=True)

    @staticmethod
    def _write_atomic(target: Path, content: str) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.selfdev-tmp")
        temp.write_text(content, encoding="utf-8")
        os.replace(temp, target)

    def _run_isolation(self, finals: dict[str, str]) -> tuple[bool, str]:
        assert self._workspace is not None
        temp_root = Path(tempfile.mkdtemp(prefix="pet-selfdev-"))
        try:
            self._copy_workspace(temp_root)
            # 不复制庞大的 .venv；只为快捷方式测试提供它检查存在性的两个启动器副本。
            for executable in ("pythonw.exe", "python.exe"):
                source_exe = self._workspace / ".venv" / "Scripts" / executable
                if source_exe.is_file():
                    target_exe = temp_root / ".venv" / "Scripts" / executable
                    target_exe.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source_exe, target_exe)
            for rel, content in finals.items():
                target = temp_root / rel
                if target.is_symlink():
                    return False, f"隔离副本里的 {rel} 是符号链接，拒绝写入"
                self._write_atomic(target, content)
            logs: list[str] = []
            compile_code, compile_output = self._runner(
                [sys.executable, "-m", "compileall", "-q", "src", "tests", "tools", "scripts"],
                temp_root,
                120.0,
            )
            logs.append(f"compileall: exit {compile_code}\n{_tail(compile_output, 700)}")
            if compile_code != 0:
                return False, "\n".join(logs)
            test_code, test_output = self._runner(
                [sys.executable, "-m", "pytest", "-q"], temp_root, 300.0
            )
            logs.append(f"pytest: exit {test_code}\n{_tail(test_output, 1_200)}")
            return test_code == 0, "\n".join(logs)
        except Exception as exc:
            logger.exception("隔离副本测试出现异常")
            return False, f"隔离测试异常：{type(exc).__name__}"
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    def _make_backup(
        self, proposal: SelfDevProposal, originals: dict[str, str], moment: datetime
    ) -> Path:
        directory = self._backup_root / (
            f"proposal-{proposal.id}-{moment.astimezone().strftime('%Y%m%d-%H%M%S')}"
        )
        directory.mkdir(parents=True, exist_ok=True)
        for rel, content in originals.items():
            self._write_atomic(directory / "files" / rel, content)
        self._write_atomic(
            directory / "backup.json",
            json.dumps(
                {
                    "proposal_id": proposal.id,
                    "files": sorted(originals),
                    "backed_up_at": moment.isoformat(),
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        return directory

    def apply(self, proposal_id: int) -> SelfDevProposal | None:
        """用户确认后的唯一写回入口：隔离测试通过才覆盖真实文件，失败不改工作区。"""

        if not self.available:
            return None
        if isinstance(proposal_id, bool) or not isinstance(proposal_id, int) or proposal_id <= 0:
            return None
        proposal = self._repo.get(proposal_id)
        if proposal is None or not proposal.pending or proposal_id in self._applying:
            return proposal
        moment = self._now()
        self._applying.add(proposal_id)
        applying = self._repo.update(
            proposal.with_status(ProposalStatus.APPLYING, decided_at=moment)
        )
        try:
            try:
                originals, finals = self._prepare_current(applying)
            except ValueError as exc:
                failed = self._repo.update(
                    applying.with_status(ProposalStatus.FAILED, error=str(exc)[:500])
                )
                self._event(
                    "selfdev_failed",
                    f"自改提案《{failed.title}》无法应用：{failed.error}",
                    {"proposal_id": failed.id, "reason": failed.error},
                )
                return failed
            passed, output = self._run_isolation(finals)
            if not passed:
                failed = self._repo.update(
                    applying.with_status(
                        ProposalStatus.FAILED,
                        test_output=output[:4_000],
                        error="隔离测试未通过，真实工作区没有被改动。",
                    )
                )
                self._event(
                    "selfdev_failed",
                    f"自改提案《{failed.title}》没有通过隔离测试，项目文件保持原样。",
                    {"proposal_id": failed.id, "reason": "isolation_test_failed"},
                )
                return failed
            backup_dir = self._make_backup(applying, originals, moment)
            written: list[str] = []
            assert self._workspace is not None
            try:
                for rel, content in finals.items():
                    self._write_atomic(self._workspace / rel, content)
                    written.append(rel)
            except OSError as exc:
                for rel in written:
                    try:
                        self._write_atomic(self._workspace / rel, originals[rel])
                    except OSError:
                        logger.exception("写回失败后的原文件恢复也失败：%s", rel)
                failed = self._repo.update(
                    applying.with_status(
                        ProposalStatus.FAILED,
                        test_output=output[:4_000],
                        backup_dir=str(backup_dir),
                        error=f"写回工作区失败，已尝试恢复原文件：{type(exc).__name__}",
                    )
                )
                self._event(
                    "selfdev_failed",
                    f"自改提案《{failed.title}》写回失败，已尝试恢复原文件。",
                    {"proposal_id": failed.id, "reason": "write_failed"},
                )
                return failed
            applied = self._repo.update(
                applying.with_status(
                    ProposalStatus.APPLIED,
                    applied_at=self._now(),
                    test_output=output[:4_000],
                    backup_dir=str(backup_dir),
                    error="",
                )
            )
            self._event(
                "selfdev_applied",
                f"你确认后应用了自改提案《{applied.title}》，隔离测试全部通过。",
                {
                    "proposal_id": applied.id,
                    "files": list(applied.files),
                    "backup_dir": str(backup_dir),
                },
            )
            return applied
        finally:
            self._applying.discard(proposal_id)

    def reject(self, proposal_id: int) -> SelfDevProposal | None:
        proposal = self._repo.get(proposal_id)
        if proposal is None or not proposal.pending:
            return proposal
        moment = self._now()
        rejected = self._repo.update(
            proposal.with_status(ProposalStatus.REJECTED, decided_at=moment)
        )
        self._event(
            "selfdev_rejected",
            f"你放弃了自改提案《{rejected.title}》，项目文件保持原样。",
            {"proposal_id": rejected.id},
        )
        return rejected

    def revert(self, proposal_id: int) -> SelfDevProposal | None:
        """撤销已应用提案：仅当文件仍是该提案写完的内容时才恢复备份。"""

        proposal = self._repo.get(proposal_id)
        if proposal is None or not proposal.applied:
            return proposal
        assert self._workspace is not None
        try:
            backup = Path(proposal.backup_dir).resolve()
            backup.relative_to(self._backup_root)
        except (OSError, ValueError):
            return self._mark_revert_failed(proposal, "备份目录不在受控范围内")
        by_file: dict[str, list[SelfDevChange]] = {}
        for change in proposal.changes:
            if editable_reason(self._workspace, change.path) is not None:
                return self._mark_revert_failed(proposal, "提案包含不允许修改的路径")
            by_file.setdefault(change.path, []).append(change)
        originals: dict[str, str] = {}
        expected: dict[str, str] = {}
        for rel, changes in by_file.items():
            backup_file = backup / "files" / rel
            try:
                original = backup_file.read_text(encoding="utf-8")
                expected[rel] = self._content_after_changes(original, changes)
                current = (self._workspace / rel).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError, ValueError):
                return self._mark_revert_failed(proposal, "备份缺失或文件当前内容无法核对")
            if current != expected[rel]:
                return self._mark_revert_failed(
                    proposal, "文件在应用后又被改动，未自动撤销以免覆盖新修改"
                )
            originals[rel] = original
        try:
            for rel, content in originals.items():
                self._write_atomic(self._workspace / rel, content)
        except OSError as exc:
            return self._mark_revert_failed(proposal, f"恢复备份失败：{type(exc).__name__}")
        reverted = self._repo.update(
            proposal.with_status(ProposalStatus.REVERTED, error="")
        )
        self._event(
            "selfdev_reverted",
            f"你撤销了自改提案《{reverted.title}》，已恢复原文件。",
            {"proposal_id": reverted.id, "files": list(reverted.files)},
        )
        return reverted

    def _mark_revert_failed(self, proposal: SelfDevProposal, reason: str) -> SelfDevProposal:
        updated = self._repo.update(proposal.with_status(proposal.status, error=reason[:500]))
        self._event(
            "selfdev_revert_failed",
            f"没能撤销自改提案《{updated.title}》：{updated.error}",
            {"proposal_id": updated.id, "reason": updated.error},
        )
        return updated


__all__ = [
    "DEFAULT_MAX_PROPOSALS_PER_DAY",
    "HARD_MAX_PROPOSALS_PER_DAY",
    "SelfDevConfig",
    "SelfDevConfigError",
    "SelfDevService",
    "default_workspace",
    "editable_files",
    "editable_reason",
    "load_selfdev_config",
    "resolve_workspace",
    "selfdev_config_path",
    "wants_code_change",
]
