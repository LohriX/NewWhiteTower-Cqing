"""用量账本的数据库契约：角色词表必须与 LLMRole 一致。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from project_pet.cognition.models import LLMRole
from project_pet.infrastructure.repositories import SQLiteStateStore

START = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def _append(store: SQLiteStateStore, role: LLMRole, at: datetime) -> None:
    store.cognition.append_usage(
        occurred_at=at,
        role=role.value,
        provider="test",
        model="test-model",
        input_tokens=10,
        output_tokens=5,
        cost_usd=0.001,
        success=True,
        failure_kind=None,
        latency_ms=12.0,
    )


def test_every_llm_role_can_be_written_and_counted(tmp_path: Path) -> None:
    store = SQLiteStateStore(tmp_path / "pet.db")
    try:
        for index, role in enumerate(LLMRole):
            _append(store, role, START + timedelta(seconds=index))
        start, end = START - timedelta(minutes=1), START + timedelta(hours=1)
        reflect = store.cognition.usage_between(start, end, role=LLMRole.REFLECT.value)
        assert reflect.calls == 1
        chat = store.cognition.usage_between(start, end, role=LLMRole.CHAT.value)
        assert chat.calls == 1
        everything = store.cognition.usage_between(start, end)
        assert everything.calls == len(LLMRole)
    finally:
        store.close()


def test_v11_usage_rows_survive_the_role_vocabulary_migration(tmp_path: Path) -> None:
    """正式库升级时不能因为改 CHECK 丢掉历史用量。"""

    path = tmp_path / "legacy.db"
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, "
            "name TEXT NOT NULL, applied_at TEXT NOT NULL)"
        )
        for version in range(1, 12):
            connection.execute(
                "INSERT INTO schema_migrations(version, name, applied_at) "
                "VALUES (?, 'legacy', '2026-01-01T00:00:00+00:00')",
                (version,),
            )
        connection.execute(
            """
            CREATE TABLE llm_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('chat', 'memory', 'reflection')),
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
                output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
                total_tokens INTEGER NOT NULL DEFAULT 0 CHECK (total_tokens >= 0),
                cost_usd REAL NOT NULL DEFAULT 0 CHECK (cost_usd >= 0),
                success INTEGER NOT NULL CHECK (success IN (0, 1)),
                failure_kind TEXT,
                latency_ms REAL NOT NULL DEFAULT 0 CHECK (latency_ms >= 0)
            )
            """
        )
        connection.execute(
            "INSERT INTO llm_usage(occurred_at, role, provider, model, input_tokens, "
            "output_tokens, total_tokens, cost_usd, success, latency_ms) "
            "VALUES ('2026-12-20T12:00:00+00:00', 'chat', 'old', 'old-model', "
            "3, 2, 5, 0.01, 1, 8.0)"
        )
        for role in ("reflection", "memory"):
            connection.execute(
                "INSERT INTO llm_usage(occurred_at, role, provider, model, input_tokens, "
                "output_tokens, total_tokens, cost_usd, success, latency_ms) "
                "VALUES ('2026-12-20T12:00:01+00:00', ?, 'old', 'old-model', "
                "4, 1, 5, 0.01, 1, 8.0)",
                (role,),
            )
        # 真实 v11 库早已有长期记忆表；v16 会在这张表上追加来源说明列。
        connection.execute("CREATE TABLE memories (id INTEGER PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()

    store = SQLiteStateStore(path)
    try:
        start, end = START - timedelta(minutes=1), START + timedelta(minutes=1)
        old = store.cognition.usage_between(start, end)
        assert old.calls == 3 and old.total_tokens == 15
        # 两种旧反思角色合并进 reflect，历史用量与当天预算口径不再分裂。
        assert (
            store.cognition.usage_between(start, end, role="reflect").calls == 2
        )
        _append(store, LLMRole.REFLECT, START)
        reflect = store.cognition.usage_between(start, end, role="reflect")
        assert reflect.calls == 3
    finally:
        store.close()
