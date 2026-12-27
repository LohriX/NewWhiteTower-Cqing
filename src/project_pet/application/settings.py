"""观察窗“模型与对话”只读摘要；不提供供应商、预算或凭据写入。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from project_pet.cognition.config import (
    HARD_DAILY_CALL_BUDGET,
    HARD_DAILY_TOKEN_BUDGET,
    PROACTIVE_CHECK_EVERY_TICKS,
    CognitionConfig,
    ConfigurationError,
    load_cognition_config,
)
from project_pet.cognition.credentials import credential_source
from project_pet.cognition.models import BudgetOverview, LLMRole, ROLE_LABELS
from project_pet.cognition.service import CognitionService

_SOURCE_LABELS = {
    "env": "环境变量",
    "credential_manager": "Windows 凭据管理器（已有只读凭据）",
    "dpapi_file": "DPAPI 加密文件（已有只读凭据）",
    None: "未检测到",
}


@dataclass(frozen=True)
class CognitionSettingsView:
    config_path: str = ""
    status_text: str = "本地模式"
    detail_text: str = ""
    provider_model_text: str = "尚未配置"
    roles_text: str = ""
    credential_text: str = "未检测到"
    request_policy_text: str = ""
    budget_text: str = ""
    usage_text: str = ""
    roles_usage_text: str = ""
    proactive_text: str = ""
    notice: str = ""

    def signature(self) -> tuple[object, ...]:
        return (
            self.config_path, self.status_text, self.detail_text,
            self.provider_model_text, self.credential_text,
            self.roles_text,
            self.request_policy_text, self.budget_text, self.usage_text,
            self.roles_usage_text,
            self.proactive_text, self.notice,
        )


def _config_for(cognition: CognitionService | None, config_path: Path | str) -> CognitionConfig:
    if cognition is not None:
        return cognition.config
    return load_cognition_config(config_path)


def role_summary(config: CognitionConfig) -> str:
    """一行一个角色，明确写出 provider 与 model；观察台不再只显示 chat。"""

    lines: list[str] = []
    for role_key, role in config.roles.items():
        provider = config.provider_for(role_key)
        provider_name = (
            (provider.label or role.provider).strip()
            if provider is not None
            else role.provider
        ) or role.provider
        label = ROLE_LABELS.get(str(role_key), str(role_key))
        lines.append(f"{label}：{provider_name} / {role.model}")
    return "\n".join(lines)


def role_usage_summary(overview: BudgetOverview) -> str:
    """各角色独立额度与今日用量；总计够用不代表每个角色都还能发请求。"""

    if not overview.roles:
        return ""
    lines: list[str] = []
    for item in overview.roles:
        label = ROLE_LABELS.get(item.role.value, item.role.value)
        state = "已用完" if item.exhausted else "可用"
        lines.append(
            f"{label}：{item.calls}/{item.call_budget} 次 · "
            f"{item.total_tokens}/{item.token_budget} tokens · "
            f"${item.cost_usd:.4f}/${item.cost_budget_usd:.2f} · {state}"
        )
    return (
        "角色用量（各自配额）：\n"
        + "\n".join(lines)
        + "\n总计与角色配额同时生效、先到先停；反思/看屏幕用完只停自己，总计或对话用完才切换全局本地模式。"
    )


def build_settings_snapshot(
    cognition: CognitionService | None,
    *,
    config_path: Path | str,
    notice: str = "",
) -> CognitionSettingsView:
    """生成只读摘要；不修改配置、不读 Key 明文，全部 Token 护栏为硬上限。"""

    config_file = Path(config_path)
    try:
        config = _config_for(cognition, config_file)
    except ConfigurationError:
        return CognitionSettingsView(
            config_path=str(config_file), status_text="本地模式 · 配置无效",
            detail_text="认知配置无法解析；桌宠仍在本地自主生活。",
            budget_text=f"硬上限：每日 {HARD_DAILY_CALL_BUDGET} 次 / {HARD_DAILY_TOKEN_BUDGET} tokens，单次输出最多 400 tokens。",
            notice=notice,
        )
    proactive = config.proactive
    proactive_text = (
        f"主动开口：{'开启' if proactive.enabled else '关闭'} · 冷却至少 {proactive.cooldown_minutes} 分钟 · 每日最多 {proactive.daily_limit} 次 · 夜间安静 {proactive.quiet_start_hour:02d}:00–{proactive.quiet_end_hour:02d}:00"
    )
    if not config.enabled or cognition is None:
        return CognitionSettingsView(
            config_path=str(config_file), status_text="本地模式",
            detail_text="未启用认知模型。普通自主行为与规则记忆完全不依赖 LLM。",
            budget_text=f"硬上限：每日 {HARD_DAILY_CALL_BUDGET} 次 / {HARD_DAILY_TOKEN_BUDGET} tokens，单次输出最多 400 tokens。",
            proactive_text=proactive_text, notice=notice,
        )
    role = config.role_for(next(iter(config.roles)))
    provider = config.provider_for(next(iter(config.roles)))
    if role is None or provider is None:
        return CognitionSettingsView(config_path=str(config_file), status_text="本地模式 · 配置不完整", notice=notice)
    provider_name = (provider.label or role.provider).strip() or role.provider
    source = credential_source(provider.api_key_env, provider.credential_target)
    status = cognition.chat_status()
    overview = cognition.budget_overview()
    used_text = (
        f"今日用量：调用 {overview.calls}/{overview.call_budget} 次 · tokens {overview.total_tokens}/{overview.token_budget} · 估算费用 ${overview.cost_usd:.4f}/${overview.cost_budget_usd:.2f}"
    )
    if len(overview.roles) > 1:
        used_text += "（总计，含各角色）"
    if overview.local_only:
        used_text += " · 已自动进入本地模式"
    budget_text = (
        f"硬上限：每日 {overview.call_budget} 次 / {overview.token_budget} tokens / ${overview.cost_budget_usd:.2f}；"
        f"单次输出最多 {role.max_tokens} tokens，最多重试 {provider.max_retries} 次；"
        f"上下文最多 {config.recent_message_limit} 条近期消息、2 条相关记忆。"
        f"主动交流每 {PROACTIVE_CHECK_EVERY_TICKS} 个心跳才检查一次。"
    )
    return CognitionSettingsView(
        config_path=str(config_file),
        status_text=("认知在线" if status.ready else "本地模式 · 认知暂不可用"),
        detail_text=(
            (status.reason or "仅在用户发消息或本地时机满足时调用，普通自主 tick 不调用。")
            + (
                " 视觉角色：只说“看看这个/看看屏幕”时抓一帧全屏，平时不抓屏。"
                if config.role_for(LLMRole.VISION) is not None
                else ""
            )
        ),
        provider_model_text=f"{provider_name} / {role.model}",
        roles_text=role_summary(config),
        credential_text=_SOURCE_LABELS.get(source, source or "未检测到"),
        request_policy_text=f"超时 {provider.timeout_seconds:g}s · 最多重试 {provider.max_retries} 次 · 熔断阈值 {provider.circuit_failure_threshold} 次 / 冷却 {provider.circuit_cooldown_seconds:g}s",
        budget_text=budget_text,
        usage_text=used_text,
        roles_usage_text=role_usage_summary(overview),
        proactive_text=proactive_text,
        notice=notice,
    )
