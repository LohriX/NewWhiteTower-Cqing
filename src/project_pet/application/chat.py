"""聊天窗口的只读视图快照；由运行时组装，UI 不直接访问数据库或客户端。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from project_pet.cognition.models import BudgetOverview, ChatMessage, RoleUsageSummary
from project_pet.cognition.service import CognitionService


@dataclass(frozen=True)
class ChatSnapshot:
    messages: tuple[ChatMessage, ...] = ()
    status_text: str = "未配置认知模型 · 本地自主运行"
    notice: str = ""
    available: bool = False
    busy: bool = False
    budgets: tuple[RoleUsageSummary, ...] = ()
    proactive_enabled: bool = False
    vision_available: bool = False
    proactive_muted_until: datetime | None = None
    overview: BudgetOverview | None = None
    status_detail: str = ""


def build_chat_snapshot(
    cognition: CognitionService | None,
    *,
    busy: bool = False,
    notice: str = "",
    history_limit: int = 200,
) -> ChatSnapshot:
    if cognition is None:
        return ChatSnapshot(status_text="未配置认知模型 · 本地自主运行中", notice=notice, available=False)
    status = cognition.chat_status()
    available = status.ready
    status_detail = ""
    if available:
        status_text = f"认知在线 · {status.provider}/{status.model}"
    else:
        raw_reason = status.reason or "认知模型暂不可用 · 本地自主运行中"
        status_detail = raw_reason
        if "预算" in raw_reason:
            status_text = "本地模式 · 预算已用尽"
        elif "API Key" in raw_reason:
            status_text = "本地模式 · 缺少 API Key"
        elif "熔断" in raw_reason:
            status_text = "本地模式 · 服务暂时熔断"
        elif "尚未配置" in raw_reason or "未启用" in raw_reason:
            status_text = "本地模式 · 未配置模型"
        else:
            status_text = "本地模式 · 认知服务暂不可用"
    try:
        budgets = cognition.usage_summary()
    except Exception:
        budgets = ()
    overview: BudgetOverview | None = None
    budget_provider = getattr(cognition, "budget_overview", None)
    if callable(budget_provider):
        try:
            overview = budget_provider()
        except Exception:
            overview = None
    proactive_enabled = cognition.proactive_enabled
    muted_until = cognition.proactive_muted_until() if proactive_enabled else None
    return ChatSnapshot(
        messages=cognition.history(limit=history_limit),
        status_text=status_text,
        notice=notice,
        available=available,
        busy=bool(busy),
        budgets=budgets,
        proactive_enabled=proactive_enabled,
        vision_available=bool(getattr(cognition, "vision_enabled", False)),
        proactive_muted_until=muted_until,
        overview=overview,
        status_detail=status_detail,
    )
