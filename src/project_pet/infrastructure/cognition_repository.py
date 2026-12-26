"""SQLite 认知仓储：对话、Token/费用账本与主动交流状态。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timezone
from functools import partial
from typing import Any

from project_pet.infrastructure.serialization import decode_json, parse_time, utc_iso
from project_pet.cognition.models import (
    ChatMessage,
    MessageKind,
    MessageRole,
    ProactiveState,
    UsageRecord,
    UsageTotals,
)


# 认知库统一用一个时间 label；读列时仍逐列传 label，报错能定位到具体列。
_utc_iso = partial(utc_iso, label="认知数据时间")


def _decode_object(raw: str, label: str) -> dict[str, Any]:
    decoded = decode_json(raw, label)
    if not isinstance(decoded, dict):
        raise ValueError(f"数据库字段 {label} 必须是 JSON 对象")
    return decoded


class SQLiteCognitionRepository:
    """与状态、记忆共用同一连接；只持久化必要的对话、账本和主动状态。"""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    # ------------------------------------------------------------------ 对话

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> ChatMessage:
        return ChatMessage(
            id=int(row["id"]),
            role=MessageRole(row["role"]),
            kind=MessageKind(row["kind"]),
            content=row["content"],
        created_at=parse_time(row["created_at"], label="created_at") or datetime.now(timezone.utc),
            provider=row["provider"],
            model=row["model"],
            metadata=_decode_object(row["metadata_json"], "chat_messages.metadata_json"),
            conversation_id=int(row["conversation_id"]),
        )

    def append_message(
        self,
        *,
        role: MessageRole,
        kind: MessageKind,
        content: str,
        created_at: datetime,
        provider: str | None = None,
        model: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        conversation_id: int = 1,
    ) -> ChatMessage:
        if not isinstance(role, MessageRole):
            raise TypeError("role 必须是 MessageRole")
        if not isinstance(kind, MessageKind):
            raise TypeError("kind 必须是 MessageKind")
        if not isinstance(content, str) or not content.strip() or len(content) > 4000:
            raise ValueError("消息内容必须是 1 到 4000 个字符")
        if isinstance(conversation_id, bool) or not isinstance(conversation_id, int) or conversation_id <= 0:
            raise ValueError("conversation_id 必须是正整数")
        encoded = json.dumps(dict(metadata or {}), ensure_ascii=False, sort_keys=True)
        with self._connection:
            cursor = self._connection.execute(
                "INSERT INTO chat_messages(conversation_id, role, kind, content, created_at, "
                "provider, model, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    role.value,
                    kind.value,
                    content.strip(),
                    _utc_iso(created_at),
                    provider,
                    model,
                    encoded,
                ),
            )
        if cursor.lastrowid is None:
            raise RuntimeError("对话消息写入后没有返回编号")
        message = self.get_message(int(cursor.lastrowid))
        if message is None:
            raise RuntimeError("对话消息写入后无法读取")
        return message

    def get_message(self, message_id: int) -> ChatMessage | None:
        row = self._connection.execute(
            "SELECT * FROM chat_messages WHERE id = ?", (message_id,)
        ).fetchone()
        return None if row is None else self._row_to_message(row)

    def list_messages(
        self, *, limit: int = 100, conversation_id: int = 1
    ) -> tuple[ChatMessage, ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit 必须是 1 到 500 的整数")
        if isinstance(conversation_id, bool) or not isinstance(conversation_id, int) or conversation_id <= 0:
            raise ValueError("conversation_id 必须是正整数")
        rows = self._connection.execute(
            "SELECT * FROM chat_messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
            (conversation_id, limit),
        ).fetchall()
        return tuple(self._row_to_message(row) for row in reversed(rows))

    # ------------------------------------------------------------------ 用量账本

    def append_usage(
        self,
        *,
        occurred_at: datetime,
        role: str,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        success: bool,
        failure_kind: str | None,
        latency_ms: float,
    ) -> int:
        for label, value in (
            ("input_tokens", input_tokens),
            ("output_tokens", output_tokens),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 必须是非负整数")
        if cost_usd < 0 or latency_ms < 0:
            raise ValueError("费用与延迟必须是非负数")
        with self._connection:
            cursor = self._connection.execute(
                "INSERT INTO llm_usage(occurred_at, role, provider, model, input_tokens, "
                "output_tokens, total_tokens, cost_usd, success, failure_kind, latency_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _utc_iso(occurred_at),
                    role,
                    provider,
                    model,
                    input_tokens,
                    output_tokens,
                    input_tokens + output_tokens,
                    float(cost_usd),
                    1 if success else 0,
                    failure_kind,
                    float(latency_ms),
                ),
            )
        if cursor.lastrowid is None:
            raise RuntimeError("用量账本写入后没有返回编号")
        return int(cursor.lastrowid)

    def usage_between(
        self,
        start: datetime,
        end: datetime,
        *,
        role: str | None = None,
        provider: str | None = None,
    ) -> UsageTotals:
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("用量查询时间必须带时区")
        clauses = ["occurred_at >= ?", "occurred_at < ?"]
        parameters: list[object] = [_utc_iso(start), _utc_iso(end)]
        if role is not None:
            clauses.append("role = ?")
            parameters.append(role)
        if provider is not None:
            clauses.append("provider = ?")
            parameters.append(provider)
        row = self._connection.execute(
            "SELECT COUNT(*) AS calls, "
            "COALESCE(SUM(input_tokens), 0) AS input_tokens, "
            "COALESCE(SUM(output_tokens), 0) AS output_tokens, "
            "COALESCE(SUM(total_tokens), 0) AS total_tokens, "
            "COALESCE(SUM(cost_usd), 0) AS cost_usd "
            "FROM llm_usage WHERE " + " AND ".join(clauses),
            parameters,
        ).fetchone()
        return UsageTotals(
            calls=int(row["calls"]),
            input_tokens=int(row["input_tokens"]),
            output_tokens=int(row["output_tokens"]),
            total_tokens=int(row["total_tokens"]),
            cost_usd=float(row["cost_usd"]),
        )

    def list_usage(
        self,
        start: datetime,
        end: datetime,
        *,
        limit: int = 10_000,
    ) -> tuple[UsageRecord, ...]:
        """按时间顺序返回逐次用量记录，供用户导出本地账本。"""

        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("用量查询时间必须带时区")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit 必须是大于 0 的整数")
        rows = self._connection.execute(
            "SELECT id, occurred_at, role, provider, model, input_tokens, output_tokens, "
            "total_tokens, cost_usd, success, failure_kind, latency_ms "
            "FROM llm_usage WHERE occurred_at >= ? AND occurred_at < ? "
            "ORDER BY occurred_at, id LIMIT ?",
            (_utc_iso(start), _utc_iso(end), limit),
        ).fetchall()
        return tuple(
            UsageRecord(
                id=int(row["id"]),
        occurred_at=parse_time(row["occurred_at"], label="occurred_at") or start.astimezone(timezone.utc),
                role=str(row["role"]),
                provider=str(row["provider"]),
                model=str(row["model"]),
                input_tokens=int(row["input_tokens"]),
                output_tokens=int(row["output_tokens"]),
                total_tokens=int(row["total_tokens"]),
                cost_usd=float(row["cost_usd"]),
                success=bool(row["success"]),
                failure_kind=row["failure_kind"],
                latency_ms=float(row["latency_ms"]),
            )
            for row in rows
        )

    # ------------------------------------------------------------------ 主动交流状态

    def load_proactive_state(self) -> ProactiveState:
        row = self._connection.execute(
            "SELECT * FROM proactive_state WHERE id = 1"
        ).fetchone()
        if row is None:
            return ProactiveState()
        return ProactiveState(
            last_proactive_at=parse_time(row["last_proactive_at"], label="last_proactive_at"),
            last_user_at=parse_time(row["last_user_at"], label="last_user_at"),
            awaiting_reply_since=parse_time(row["awaiting_reply_since"], label="awaiting_reply_since"),
            ignored_streak=int(row["ignored_streak"]),
            delivered_date=row["delivered_date"],
            delivered_today=int(row["delivered_today"]),
            muted_until=parse_time(row["muted_until"], label="muted_until"),
            updated_at=parse_time(row["updated_at"], label="updated_at"),
        )

    def save_proactive_state(self, state: ProactiveState) -> None:
        with self._connection:
            self._connection.execute(
                """
                INSERT INTO proactive_state(
                    id, last_proactive_at, last_user_at, awaiting_reply_since,
                    ignored_streak, delivered_date, delivered_today, muted_until, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    last_proactive_at = excluded.last_proactive_at,
                    last_user_at = excluded.last_user_at,
                    awaiting_reply_since = excluded.awaiting_reply_since,
                    ignored_streak = excluded.ignored_streak,
                    delivered_date = excluded.delivered_date,
                    delivered_today = excluded.delivered_today,
                    muted_until = excluded.muted_until,
                    updated_at = excluded.updated_at
                """,
                (
                    _utc_iso(state.last_proactive_at) if state.last_proactive_at is not None else None,
                    _utc_iso(state.last_user_at) if state.last_user_at is not None else None,
                    _utc_iso(state.awaiting_reply_since) if state.awaiting_reply_since is not None else None,
                    state.ignored_streak,
                    state.delivered_date,
                    state.delivered_today,
                    _utc_iso(state.muted_until) if state.muted_until is not None else None,
                    _utc_iso(state.updated_at) if state.updated_at is not None else None,
                ),
            )
