"""低频独处思考：模型只提出经过严格校验的念头、问题、信念或项目。"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from project_pet.environment.search import SearchConfigError, validate_topic
from project_pet.selfhood.models import TRAIT_AXES

logger = logging.getLogger(__name__)

MAX_THOUGHT_CHARS = 100
MAX_QUESTION_CHARS = 100
MAX_CURIOSITY_CHARS = 56
MAX_PROJECT_TITLE_CHARS = 28
MAX_PROJECT_DESCRIPTION_CHARS = 120
MAX_PROJECT_WHY_CHARS = 80
MAX_MILESTONE_CHARS = 40

SOLITUDE_SYSTEM_PROMPT = """你是这只桌面宠物独处时的内在声音。只根据提供的本机事实，安静地想一会儿；不要编造没发生的事，不要声称拥有真实主观意识，也不要命令用户做什么。
输出严格 JSON，不要解释或代码块：
{"thought":"...或null","open_question":"...或null","mood_note":"...或null","belief":{"statement":"我...","axis":"curiosity|affinity|playfulness|orderliness|resilience","confidence":0.65}或null,"project":{"title":"...","description":"...","why":"...","milestones":["...","...","..."]}或null,"curiosity":{"question":"...","topic":"..."}或null}
要求：
- thought 是第一人称私下念头，6–100 字；open_question 是还留在心里的问题，6–100 字；mood_note 是 2–24 字的心情词；
- belief 只在事实支持时提出，必须是以“我”开头的 6–80 字 tentative 看法，confidence 在 0.3–0.9；
- project 只在上下文没有活跃核心项目时提出：title 2–28 字、description 6–120 字、why 0–80 字，2–5 个 2–40 字里程碑；
- curiosity 是真正想知道的问题（6–56 字，不含网址），topic 是 2–12 字纯文字主题；
- 不写网址、HTML、代码或对用户的指令；没有值得留下的内容就全部填 null，不要凑数。"""


@dataclass(frozen=True)
class SolitudeResult:
    thought: str | None = None
    open_question: str | None = None
    mood_note: str | None = None
    belief: Mapping[str, object] | None = None
    project: Mapping[str, object] | None = None
    curiosity: Mapping[str, object] | None = None

    @property
    def has_content(self) -> bool:
        return any(
            item is not None
            for item in (
                self.thought,
                self.open_question,
                self.belief,
                self.project,
                self.curiosity,
            )
        )


def _clean(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _safe_text(value: object, minimum: int, maximum: int) -> str | None:
    cleaned = _clean(value)
    if not minimum <= len(cleaned) <= maximum:
        return None
    lowered = cleaned.casefold()
    if any(
        token in lowered
        for token in ("<", ">", "http://", "https://", "www.", "javascript:")
    ):
        return None
    return cleaned


def _parse_belief(raw: object) -> dict[str, object] | None:
    if not isinstance(raw, Mapping):
        return None
    statement = _safe_text(raw.get("statement"), 6, 80)
    axis = raw.get("axis")
    confidence = raw.get("confidence")
    if statement is None or not statement.startswith("我"):
        return None
    if not isinstance(axis, str) or axis not in TRAIT_AXES:
        return None
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not math.isfinite(float(confidence))
        or not 0.2 <= float(confidence) <= 0.95
    ):
        return None
    return {
        "statement": statement,
        "axis": axis,
        "confidence": round(float(confidence), 3),
    }


def _parse_project(raw: object) -> dict[str, object] | None:
    if not isinstance(raw, Mapping):
        return None
    title = _safe_text(raw.get("title"), 2, MAX_PROJECT_TITLE_CHARS)
    description = _safe_text(
        raw.get("description"), 6, MAX_PROJECT_DESCRIPTION_CHARS
    )
    if title is None or description is None:
        return None
    raw_why = raw.get("why")
    if raw_why is None or raw_why == "":
        why = ""
    else:
        checked_why = _safe_text(raw_why, 0, MAX_PROJECT_WHY_CHARS)
        if checked_why is None:
            return None
        why = checked_why
    raw_milestones = raw.get("milestones")
    if not isinstance(raw_milestones, list) or not 2 <= len(raw_milestones) <= 5:
        return None
    milestones: list[str] = []
    for item in raw_milestones:
        checked = _safe_text(item, 2, MAX_MILESTONE_CHARS)
        if checked is None or checked in milestones:
            return None
        milestones.append(checked)
    return {
        "title": title,
        "description": description,
        "why": why,
        "milestones": milestones,
    }


def _parse_curiosity(raw: object) -> dict[str, object] | None:
    if not isinstance(raw, Mapping):
        return None
    question = _safe_text(raw.get("question"), 6, MAX_CURIOSITY_CHARS)
    topic = raw.get("topic")
    if question is None or not isinstance(topic, str):
        return None
    try:
        checked_topic = validate_topic(topic.strip())
    except SearchConfigError:
        return None
    return {"question": question, "topic": checked_topic}


def parse_solitude(raw: str | None) -> SolitudeResult | None:
    """严格解析独处 JSON；单个字段不合法只丢弃该字段，整段无效则返回 None。"""

    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        logger.info("独处思考返回的不是合法 JSON，忽略本次结果")
        return None
    if not isinstance(data, dict):
        return None
    result = SolitudeResult(
        thought=_safe_text(data.get("thought"), 6, MAX_THOUGHT_CHARS),
        open_question=_safe_text(
            data.get("open_question"), 6, MAX_QUESTION_CHARS
        ),
        mood_note=_safe_text(data.get("mood_note"), 2, 24),
        belief=_parse_belief(data.get("belief")),
        project=_parse_project(data.get("project")),
        curiosity=_parse_curiosity(data.get("curiosity")),
    )
    return result if result.has_content else None


class SolitudeThinker:
    """低频调用 reflect 角色；失败、预算不足或格式不合法时静默跳过。"""

    def __init__(
        self,
        cognition: Any,
        selfhood: Any,
        *,
        max_per_day: int = 3,
        cooldown_minutes: int = 180,
        max_tokens: int = 260,
    ) -> None:
        for name, value, minimum, maximum in (
            ("max_per_day", max_per_day, 1, 8),
            ("cooldown_minutes", cooldown_minutes, 30, 1440),
            ("max_tokens", max_tokens, 100, 1000),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not minimum <= value <= maximum
            ):
                raise ValueError(f"{name} 必须是 {minimum} 到 {maximum} 的整数")
        self._cognition = cognition
        self._selfhood = selfhood
        self._max_per_day = max_per_day
        self._cooldown_minutes = cooldown_minutes
        self._max_tokens = max_tokens

    @property
    def enabled(self) -> bool:
        return bool(
            self._selfhood is not None
            and getattr(self._cognition, "reflect_enabled", False)
            and callable(getattr(self._cognition, "reflect", None))
        )

    def claim_due(self, now: datetime | None = None) -> bool:
        if not self.enabled:
            return False
        try:
            return bool(
                self._selfhood.claim_solitude(
                    max_per_day=self._max_per_day,
                    cooldown_minutes=self._cooldown_minutes,
                    now=now,
                )
            )
        except Exception:
            logger.exception("占用独处时段失败；本次不调用模型")
            return False

    async def propose(self, now: datetime | None = None) -> SolitudeResult | None:
        """调用方需先通过 ``claim_due``；只把合法结果交给自我层落库。"""

        if not self.enabled:
            return None
        def fallback_project() -> None:
            try:
                self._selfhood.ensure_seed_project(now)
            except Exception:
                logger.exception("独处兜底种子项目失败；不影响本地自主循环")
        try:
            context = self._selfhood.life_context(now)
            user = context.prompt_block()
        except Exception:
            logger.exception("组装独处上下文失败；本次不调用模型")
            fallback_project()
            return None
        try:
            raw = await self._cognition.reflect(
                system=SOLITUDE_SYSTEM_PROMPT,
                user=user,
                max_tokens=self._max_tokens,
                json_mode=True,
            )
        except Exception:
            logger.exception("独处思考模型调用出现未预期错误；本次跳过")
            fallback_project()
            return None
        result = parse_solitude(raw)
        if result is None:
            logger.info("独处思考没有合法内容；本次不改变自我状态")
            fallback_project()
            return None
        try:
            summary = self._selfhood.apply_solitude(result, now=now)
        except Exception:
            logger.exception("应用独处结果失败；本次不改变自我状态")
            fallback_project()
            return None
        logger.info(
            "独处思考已落库：%s",
            "、".join(sorted(str(key) for key in summary)) or "无变化",
        )
        return result

    async def maybe_think(self, now: datetime | None = None) -> SolitudeResult | None:
        if not self.claim_due(now):
            return None
        return await self.propose(now)
