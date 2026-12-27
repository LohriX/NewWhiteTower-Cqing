"""SQLite 连接与版本化迁移。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="state_log_and_window",
        statements=(
            """
            CREATE TABLE pet_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                activity TEXT NOT NULL CHECK (activity IN
                    ('idle','walk','sleep','think','work','happy','confused')),
                energy REAL NOT NULL CHECK (energy BETWEEN 0 AND 100),
                curiosity REAL NOT NULL CHECK (curiosity BETWEEN 0 AND 100),
                interests_json TEXT NOT NULL,
                current_goal TEXT,
                plan_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                revision INTEGER NOT NULL CHECK (revision >= 0)
            )
            """,
            """
            CREATE TABLE activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at TEXT NOT NULL,
                kind TEXT NOT NULL,
                message TEXT NOT NULL,
                activity TEXT NOT NULL CHECK (activity IN
                    ('idle','walk','sleep','think','work','happy','confused')),
                metadata_json TEXT NOT NULL DEFAULT '{}'
            )
            """,
            """
            CREATE INDEX idx_activity_log_occurred
            ON activity_log (occurred_at)
            """,
            """
            CREATE TABLE ui_window_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                x INTEGER,
                y INTEGER,
                updated_at TEXT NOT NULL,
                CHECK ((x IS NULL AND y IS NULL) OR (x IS NOT NULL AND y IS NOT NULL))
            )
            """,
        ),
    ),
    Migration(
        version=2,
        name="goals_behavior_stats_and_active_action",
        statements=(
            """
            CREATE TABLE goals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                template TEXT NOT NULL,
                source TEXT NOT NULL CHECK (source IN ('self','user')),
                priority REAL NOT NULL CHECK (priority BETWEEN 0 AND 1),
                status TEXT NOT NULL CHECK (status IN ('active','completed','abandoned')),
                plan_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                CHECK (
                    (status = 'completed' AND completed_at IS NOT NULL)
                    OR (status != 'completed' AND completed_at IS NULL)
                )
            )
            """,
            """
            CREATE INDEX idx_goals_status_id ON goals (status, id DESC)
            """,
            """
            CREATE TABLE behavior_stats (
                behavior TEXT PRIMARY KEY,
                attempts INTEGER NOT NULL CHECK (attempts >= 0),
                successes INTEGER NOT NULL CHECK (successes >= 0 AND successes <= attempts),
                avg_reward REAL NOT NULL CHECK (avg_reward BETWEEN -1 AND 1),
                last_occurred_at TEXT
            )
            """,
            """
            CREATE TABLE autonomy_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                behavior TEXT NOT NULL,
                label TEXT NOT NULL,
                reason TEXT NOT NULL,
                goal_id INTEGER REFERENCES goals(id) ON DELETE SET NULL,
                step_index INTEGER,
                duration_seconds REAL NOT NULL CHECK (duration_seconds > 0),
                remaining_seconds REAL NOT NULL CHECK (remaining_seconds >= 0),
                start_energy REAL NOT NULL CHECK (start_energy BETWEEN 0 AND 100),
                start_curiosity REAL NOT NULL CHECK (start_curiosity BETWEEN 0 AND 100),
                started_at TEXT NOT NULL,
                target_x INTEGER,
                target_y INTEGER,
                target_zone TEXT,
                CHECK (remaining_seconds <= duration_seconds + 0.000000001),
                CHECK (
                    (target_x IS NULL AND target_y IS NULL AND target_zone IS NULL)
                    OR (target_x IS NOT NULL AND target_y IS NOT NULL AND target_zone IS NOT NULL)
                )
            )
            """,
        ),
    ),
    Migration(
        version=3,
        name="long_term_memories_fts_and_consolidation",
        statements=(
            """
            CREATE TABLE memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK (kind IN
                    ('episode','activity_summary','preference','fact')),
                content TEXT NOT NULL,
                memory_key TEXT NOT NULL,
                topic TEXT,
                subject TEXT,
                stance TEXT,
                importance REAL NOT NULL CHECK (importance BETWEEN 0 AND 1),
                confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
                source TEXT NOT NULL CHECK (source IN ('self','user','system')),
                source_event_ids_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_accessed_at TEXT,
                access_count INTEGER NOT NULL DEFAULT 0 CHECK (access_count >= 0),
                occurrence_count INTEGER NOT NULL DEFAULT 1 CHECK (occurrence_count >= 1),
                status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded')),
                superseded_by INTEGER REFERENCES memories(id) ON DELETE SET NULL,
                supersedes_id INTEGER REFERENCES memories(id) ON DELETE SET NULL,
                CHECK (status != 'active' OR superseded_by IS NULL)
            )
            """,
            """
            CREATE UNIQUE INDEX idx_memories_one_active_key
            ON memories (memory_key) WHERE status = 'active'
            """,
            """
            CREATE INDEX idx_memories_status_updated
            ON memories (status, updated_at DESC, id DESC)
            """,
            """
            CREATE VIRTUAL TABLE memory_fts USING fts5(
                content,
                content='memories',
                content_rowid='id',
                tokenize='trigram'
            )
            """,
            """
            CREATE TRIGGER memories_after_insert AFTER INSERT ON memories BEGIN
                INSERT INTO memory_fts(rowid, content) VALUES (new.id, new.content);
            END
            """,
            """
            CREATE TRIGGER memories_after_delete AFTER DELETE ON memories BEGIN
                INSERT INTO memory_fts(memory_fts, rowid, content)
                VALUES ('delete', old.id, old.content);
            END
            """,
            """
            CREATE TRIGGER memories_after_content_update
            AFTER UPDATE OF content ON memories BEGIN
                INSERT INTO memory_fts(memory_fts, rowid, content)
                VALUES ('delete', old.id, old.content);
                INSERT INTO memory_fts(rowid, content) VALUES (new.id, new.content);
            END
            """,
            """
            CREATE TABLE memory_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                goal_cursor INTEGER NOT NULL DEFAULT 0 CHECK (goal_cursor >= 0),
                summary_cursor INTEGER NOT NULL DEFAULT 0 CHECK (summary_cursor >= 0),
                updated_at TEXT
            )
            """,
        ),
    ),
    Migration(
        version=4,
        name="cognition_chat_usage_goal_suggestions_and_proactive",
        statements=(
            """
            CREATE TABLE chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL DEFAULT 1 CHECK (conversation_id >= 1),
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                kind TEXT NOT NULL CHECK (kind IN ('chat', 'proactive', 'error')),
                content TEXT NOT NULL CHECK (length(content) BETWEEN 1 AND 4000),
                created_at TEXT NOT NULL,
                provider TEXT,
                model TEXT,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                CHECK (role = 'assistant' OR kind = 'chat'),
                CHECK (role = 'user' OR kind IN ('chat', 'proactive', 'error'))
            )
            """,
            """
            CREATE INDEX idx_chat_messages_conversation_id
            ON chat_messages (conversation_id, id)
            """,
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
            """,
            """
            CREATE INDEX idx_llm_usage_time_role
            ON llm_usage (occurred_at, role)
            """,
            """
            CREATE TABLE proactive_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                last_proactive_at TEXT,
                last_user_at TEXT,
                awaiting_reply_since TEXT,
                ignored_streak INTEGER NOT NULL DEFAULT 0 CHECK (ignored_streak >= 0),
                delivered_date TEXT,
                delivered_today INTEGER NOT NULL DEFAULT 0 CHECK (delivered_today >= 0),
                muted_until TEXT,
                updated_at TEXT
            )
            """,
        ),
    ),
    Migration(
        version=5,
        name="scheduled_memory_deletions",
        statements=(
            """
            CREATE TABLE memory_deletion_schedules (
                memory_id INTEGER PRIMARY KEY
                    REFERENCES memories(id) ON DELETE CASCADE,
                delete_after TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE INDEX idx_memory_deletion_schedules_due
            ON memory_deletion_schedules (delete_after, memory_id)
            """,
        ),
    ),
    Migration(
        version=6,
        name="memory_retention_policy",
        statements=(
            """
            CREATE TABLE memory_retention_policy (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
                episode_days INTEGER NOT NULL DEFAULT 0
                    CHECK (episode_days BETWEEN 0 AND 36500),
                activity_summary_days INTEGER NOT NULL DEFAULT 0
                    CHECK (activity_summary_days BETWEEN 0 AND 36500),
                preference_days INTEGER NOT NULL DEFAULT 0
                    CHECK (preference_days BETWEEN 0 AND 36500),
                fact_days INTEGER NOT NULL DEFAULT 0
                    CHECK (fact_days BETWEEN 0 AND 36500),
                updated_at TEXT NOT NULL
            )
            """,
        ),
    ),
    Migration(
        version=7,
        name="social_focus_context_learning_and_zone_preferences",
        statements=(
            # 内部状态扩维：社交需要与注意力完整度，与精力/好奇心同级。
            "ALTER TABLE pet_state ADD COLUMN social REAL NOT NULL DEFAULT 50.0 "
            "CHECK (social BETWEEN 0 AND 100)",
            "ALTER TABLE pet_state ADD COLUMN focus REAL NOT NULL DEFAULT 50.0 "
            "CHECK (focus BETWEEN 0 AND 100)",
            # 情境化学习：同一行为在"白天/夜里 × 有人/没人"四种情境下分别学习。
            """
            CREATE TABLE behavior_context_stats (
                behavior TEXT NOT NULL,
                bucket TEXT NOT NULL,
                attempts INTEGER NOT NULL CHECK (attempts >= 0),
                successes INTEGER NOT NULL CHECK (successes >= 0 AND successes <= attempts),
                avg_reward REAL NOT NULL CHECK (avg_reward BETWEEN -1 AND 1),
                last_occurred_at TEXT,
                PRIMARY KEY (behavior, bucket)
            )
            """,
            # 按时段学习位置偏好：同一区域在不同时段被证明"值得去"还是"不值得"。
            """
            CREATE TABLE zone_preferences (
                zone TEXT NOT NULL,
                hour_bucket TEXT NOT NULL,
                visits INTEGER NOT NULL CHECK (visits >= 0),
                avg_reward REAL NOT NULL CHECK (avg_reward BETWEEN -1 AND 1),
                updated_at TEXT NOT NULL,
                PRIMARY KEY (zone, hour_bucket)
            )
            """,
        ),
    ),
    Migration(
        version=8,
        name="memory_valence_and_activity_rollups",
        statements=(
            # 记忆的情绪符号：负值表示"那次不好"，回响会据此避开而不是靠近。
            "ALTER TABLE memories ADD COLUMN valence REAL NOT NULL DEFAULT 0.0 "
            "CHECK (valence BETWEEN -1 AND 1)",
            # 活动日志归档：超过保留期的原始事件按（日期, 类型）折叠成计数，原文不再保留。
            """
            CREATE TABLE activity_daily_rollup (
                day TEXT NOT NULL,
                kind TEXT NOT NULL,
                count INTEGER NOT NULL CHECK (count > 0),
                updated_at TEXT NOT NULL,
                PRIMARY KEY (day, kind)
            )
            """,
        ),
    ),
    Migration(
        version=9,
        name="user_activity_sessions",
        statements=(
            # 用户活动会话：只记录"在哪类应用做了什么"的摘要，不记录原始窗口标题。
            # 追加式迁移，不动上一版的 memories 表，避免在正式库上重建带外键的表。
            """
            CREATE TABLE user_activity_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                app TEXT NOT NULL,
                topic TEXT,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL,
                duration_seconds REAL NOT NULL CHECK (duration_seconds >= 0),
                CHECK (ended_at >= started_at)
            )
            """,
            """
            CREATE INDEX idx_user_activity_sessions_started
            ON user_activity_sessions (started_at DESC)
            """,
        ),
    ),
    Migration(
        version=10,
        name="intents",
        statements=(
            # 念头：被打断没做完的事、想去看你一眼。与 goals 相比刻意做轻。
            """
            CREATE TABLE intents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                label TEXT NOT NULL CHECK (length(label) BETWEEN 1 AND 200),
                behavior TEXT NOT NULL,
                priority REAL NOT NULL CHECK (priority BETWEEN 0 AND 1),
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
                zone TEXT,
                CHECK (expires_at > created_at)
            )
            """,
            """
            CREATE INDEX idx_intents_expires ON intents (expires_at, id)
            """,
        ),
    ),
    Migration(
        version=11,
        name="mood_pressure_and_self_days",
        statements=(
            # 情绪惯性：一次成功或挫败不立刻消失，只按比例慢慢衰减。
            "ALTER TABLE pet_state ADD COLUMN mood_pressure REAL NOT NULL DEFAULT 0.0 "
            "CHECK (mood_pressure BETWEEN -1 AND 1)",
            # 自我叙事：每天收尾时把当天压成一句自述，跨天之后还能被自己和对话引用。
            """
            CREATE TABLE self_days (
                day TEXT PRIMARY KEY,
                summary TEXT NOT NULL CHECK (length(summary) BETWEEN 1 AND 400),
                mood TEXT NOT NULL,
                highlights_json TEXT NOT NULL DEFAULT '[]',
                behavior_count INTEGER NOT NULL DEFAULT 0 CHECK (behavior_count >= 0),
                goal_completed INTEGER NOT NULL DEFAULT 0 CHECK (goal_completed >= 0),
                created_at TEXT NOT NULL
            )
            """,
        ),
    ),
    Migration(
        version=12,
        name="align_llm_usage_role_with_llm_roles",
        statements=(
            # v4 的词表是 ('chat','memory','reflection')，而代码从 LLMRole 写入
            # ('chat','reflect')：反思调用会撞 CHECK，随后被当成账本错误吞掉，
            # 导致反思预算与用量统计永久失真。SQLite 不能原地改 CHECK，只能重建；
            # llm_usage 没有任何外键引用它，因此重建不影响其它表。
            "ALTER TABLE llm_usage RENAME TO llm_usage_v11",
            """
            CREATE TABLE llm_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('chat', 'reflect')),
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
            """,
            """
            INSERT INTO llm_usage(
                id, occurred_at, role, provider, model, input_tokens,
                output_tokens, total_tokens, cost_usd, success, failure_kind,
                latency_ms
            )
            SELECT
                id, occurred_at,
                -- 旧版的 memory（记忆提炼）与 reflection（反思）都是现在 reflect 角色的前身；
                -- 合并词表时把它们归到 reflect，当天已经花掉的预算才能继续被计入。
                CASE WHEN role = 'chat' THEN 'chat' ELSE 'reflect' END,
                provider, model, input_tokens,
                output_tokens, total_tokens, cost_usd, success, failure_kind,
                latency_ms
            FROM llm_usage_v11
            """,
            "DROP TABLE llm_usage_v11",
            """
            CREATE INDEX idx_llm_usage_time_role
            ON llm_usage (occurred_at, role)
            """,
        ),
    ),
    Migration(
        version=13,
        name="agency_action_audit",
        statements=(
            # 行动权限审计：只追加；撤销只改状态，保留完整历史。
            """
            CREATE TABLE agency_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                capability TEXT NOT NULL,
                level TEXT NOT NULL CHECK (level IN ('observe', 'suggest', 'act', 'full')),
                status TEXT NOT NULL CHECK (status IN
                    ('applied', 'undone', 'denied', 'failed', 'expired')),
                summary TEXT NOT NULL CHECK (length(summary) BETWEEN 1 AND 400),
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                expires_at TEXT,
                undone_at TEXT,
                CHECK (status != 'undone' OR undone_at IS NOT NULL)
            )
            """,
            """
            CREATE INDEX idx_agency_actions_created
            ON agency_actions (created_at DESC, id DESC)
            """,
        ),
    ),
    Migration(
        version=14,
        name="model_goal_wishes",
        statements=(
            # 模型提出、本地消费的小愿望。只存文字和模板键，不存可执行步骤。
            """
            CREATE TABLE goal_wishes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 60),
                description TEXT NOT NULL CHECK (length(description) BETWEEN 1 AND 240),
                template TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                consumed_at TEXT,
                CHECK (consumed_at IS NULL OR consumed_at >= created_at)
            )
            """,
            """
            CREATE INDEX idx_goal_wishes_open
            ON goal_wishes (consumed_at, created_at DESC, id DESC)
            """,
        ),
    ),
    Migration(
        version=15,
        name="llm_usage_vision_role",
        statements=(
            # 触发式视觉调用也要进入同一本用量账，否则它不受预算约束。
            # llm_usage 没有外键引用，重建只影响这一张表。
            "ALTER TABLE llm_usage RENAME TO llm_usage_v14",
            """
            CREATE TABLE llm_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('chat', 'reflect', 'vision')),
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
            """,
            """
            INSERT INTO llm_usage(
                id, occurred_at, role, provider, model, input_tokens,
                output_tokens, total_tokens, cost_usd, success, failure_kind,
                latency_ms
            )
            SELECT
                id, occurred_at, role, provider, model, input_tokens,
                output_tokens, total_tokens, cost_usd, success, failure_kind,
                latency_ms
            FROM llm_usage_v14
            """,
            "DROP TABLE llm_usage_v14",
            """
            CREATE INDEX idx_llm_usage_time_role
            ON llm_usage (occurred_at, role)
            """,
        ),
    ),
    Migration(
        version=16,
        name="web_impressions_and_memory_source_detail",
        statements=(
            # 追加列即可，避免重建带 FTS 触发器和外键的 memories 表。
            "ALTER TABLE memories ADD COLUMN source_detail TEXT",
            """
            CREATE TABLE web_impressions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK (kind IN ('search', 'reading')),
                topic_key TEXT NOT NULL CHECK (length(topic_key) BETWEEN 1 AND 160),
                topic TEXT NOT NULL CHECK (length(topic) <= 80),
                query TEXT NOT NULL CHECK (length(query) <= 200),
                source TEXT NOT NULL CHECK (length(source) BETWEEN 1 AND 120),
                title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
                summary TEXT NOT NULL DEFAULT '' CHECK (length(summary) <= 2000),
                event_id INTEGER NOT NULL CHECK (event_id > 0),
                seen_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                spoken_at TEXT,
                engaged_at TEXT,
                memory_id INTEGER,
                promotion_reason TEXT CHECK (
                    promotion_reason IS NULL
                    OR promotion_reason IN ('engaged', 'repeat_topic')
                ),
                promoted_at TEXT,
                CHECK (expires_at > seen_at),
                CHECK (spoken_at IS NULL OR spoken_at >= seen_at),
                CHECK (engaged_at IS NULL OR engaged_at >= seen_at),
                CHECK (promoted_at IS NULL OR promoted_at >= seen_at),
                CHECK (
                    (memory_id IS NULL AND promoted_at IS NULL AND promotion_reason IS NULL)
                    OR (
                        memory_id IS NOT NULL AND memory_id > 0
                        AND promoted_at IS NOT NULL
                        AND promotion_reason IS NOT NULL
                    )
                )
            )
            """,
            """
            CREATE INDEX idx_web_impressions_expires
            ON web_impressions (expires_at, id)
            """,
            """
            CREATE INDEX idx_web_impressions_topic
            ON web_impressions (topic_key, seen_at DESC, id DESC)
            """,
            """
            CREATE INDEX idx_web_impressions_seen
            ON web_impressions (seen_at DESC, id DESC)
            """,
        ),
    ),
    Migration(
        version=17,
        name="goal_wish_plans",
        statements=(
            # 后台目标灵感可用受限步骤；旧愿望保持空计划，继续套用固定模板。
            "ALTER TABLE goal_wishes ADD COLUMN plan_json TEXT NOT NULL DEFAULT '[]'",
        ),
    ),
    Migration(
        version=18,
        name="selfhood_affect_projects_beliefs_chapters_curiosity",
        statements=(
            # 有惯性的情绪底色与低频游标共用一行；不复制人格评分。
            """
            CREATE TABLE self_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                valence REAL NOT NULL DEFAULT 0.0 CHECK (valence BETWEEN -1 AND 1),
                arousal REAL NOT NULL DEFAULT 0.45 CHECK (arousal BETWEEN 0 AND 1),
                security REAL NOT NULL DEFAULT 0.55 CHECK (security BETWEEN 0 AND 1),
                updated_at TEXT NOT NULL,
                last_solitude_at TEXT,
                solitude_day TEXT NOT NULL DEFAULT '',
                solitude_count INTEGER NOT NULL DEFAULT 0 CHECK (solitude_count >= 0),
                open_question TEXT,
                last_thought TEXT,
                last_relationship_message_id INTEGER NOT NULL DEFAULT 0
                    CHECK (last_relationship_message_id >= 0),
                last_observed_event_id INTEGER NOT NULL DEFAULT 0
                    CHECK (last_observed_event_id >= 0),
                last_chapter_day TEXT NOT NULL DEFAULT ''
            )
            """,
            # 同时最多一个活跃核心项目；进度只由里程碑完成数推导。
            """
            CREATE TABLE core_projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                why TEXT NOT NULL DEFAULT '',
                milestones_json TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0 CHECK (progress >= 0),
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'paused', 'completed', 'abandoned')),
                priority REAL NOT NULL DEFAULT 0.8 CHECK (priority BETWEEN 0 AND 1),
                origin TEXT NOT NULL DEFAULT 'seed'
                    CHECK (origin IN ('seed', 'model', 'user')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                CHECK (
                    (status = 'completed' AND completed_at IS NOT NULL)
                    OR (status != 'completed' AND completed_at IS NULL)
                )
            )
            """,
            """
            CREATE UNIQUE INDEX idx_core_projects_one_active
            ON core_projects (status) WHERE status = 'active'
            """,
            """
            CREATE TABLE self_beliefs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                statement TEXT NOT NULL UNIQUE,
                axis TEXT NOT NULL
                    CHECK (axis IN ('curiosity', 'affinity', 'playfulness', 'orderliness', 'resilience')),
                confidence REAL NOT NULL CHECK (confidence BETWEEN 0.2 AND 0.95),
                evidence_count INTEGER NOT NULL DEFAULT 1 CHECK (evidence_count >= 1),
                status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE INDEX idx_self_beliefs_status_confidence
            ON self_beliefs (status, confidence DESC, id DESC)
            """,
            """
            CREATE TABLE life_chapters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                day TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                citations_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE curiosity_questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT NOT NULL,
                topic TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'exploring', 'answered', 'retired')),
                source TEXT NOT NULL DEFAULT 'solitude',
                created_at TEXT NOT NULL,
                explored_at TEXT
            )
            """,
            """
            CREATE INDEX idx_curiosity_questions_status
            ON curiosity_questions (status, id ASC)
            """,
            # 旧愿望默认不绑定项目；唯一活跃项目约束由服务层校验 project_id。
            "ALTER TABLE goal_wishes ADD COLUMN project_id INTEGER NOT NULL DEFAULT 0",
        ),
    ),
    Migration(
        version=19,
        name="workshop_interests_activities_artifacts_and_room",
        statements=(
            # 兴趣不是一次性搜索词：问题、笔记、阶段、无聊度与重访时间都持续保存。
            """
            CREATE TABLE workshop_threads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                question TEXT NOT NULL,
                stage TEXT NOT NULL DEFAULT 'curious'
                    CHECK (stage IN ('curious', 'questioning', 'exploring', 'making',
                                     'revisiting', 'resting', 'completed')),
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'resting', 'completed')),
                notes_json TEXT NOT NULL DEFAULT '[]',
                next_question TEXT NOT NULL DEFAULT '',
                curiosity REAL NOT NULL DEFAULT 0.65 CHECK (curiosity BETWEEN 0 AND 1),
                familiarity REAL NOT NULL DEFAULT 0.08 CHECK (familiarity BETWEEN 0 AND 1),
                boredom REAL NOT NULL DEFAULT 0.04 CHECK (boredom BETWEEN 0 AND 1),
                explorations INTEGER NOT NULL DEFAULT 0 CHECK (explorations >= 0),
                artifacts INTEGER NOT NULL DEFAULT 0 CHECK (artifacts >= 0),
                revisits INTEGER NOT NULL DEFAULT 0 CHECK (revisits >= 0),
                origin TEXT NOT NULL DEFAULT 'seed'
                    CHECK (origin IN ('seed', 'web', 'selfhood', 'activity')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_explored_at TEXT,
                last_web_at TEXT,
                revisit_after TEXT
            )
            """,
            """
            CREATE INDEX idx_workshop_threads_status_updated
            ON workshop_threads (status, updated_at DESC, id DESC)
            """,
            # 每次自主活动都留下经过与结果；失败也记录，不伪装成成功。
            """
            CREATE TABLE workshop_activities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL
                    CHECK (kind IN ('play', 'create', 'study', 'experiment',
                                    'tidy', 'revisit', 'web_note')),
                behavior TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                thread_id INTEGER,
                artifact_id INTEGER,
                success INTEGER NOT NULL DEFAULT 1 CHECK (success IN (0, 1)),
                score REAL NOT NULL DEFAULT 0 CHECK (score BETWEEN 0 AND 1),
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE INDEX idx_workshop_activities_created
            ON workshop_activities (created_at DESC, id DESC)
            """,
            # 作品是具体成果：像素画、诗、游戏记录、实验报告等；details_json 存可渲染结构。
            """
            CREATE TABLE workshop_artifacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL
                    CHECK (kind IN ('pixel_art', 'poem', 'story', 'knowledge_card',
                                    'character', 'melody', 'game_record',
                                    'experiment_report', 'research_note', 'revisit_note')),
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                thread_id INTEGER,
                activity_id INTEGER,
                details_json TEXT NOT NULL DEFAULT '{}',
                in_room INTEGER NOT NULL DEFAULT 0 CHECK (in_room IN (0, 1)),
                room_slot TEXT
                    CHECK (room_slot IS NULL OR room_slot IN ('wall', 'shelf', 'desk', 'floor', 'window')),
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE INDEX idx_workshop_artifacts_created
            ON workshop_artifacts (created_at DESC, id DESC)
            """,
            # 房间是经历的可视化记录：家具、植物、装饰和作品陈列共用一张表。
            """
            CREATE TABLE workshop_room_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                slot TEXT NOT NULL CHECK (slot IN ('wall', 'shelf', 'desk', 'floor', 'window')),
                artifact_id INTEGER,
                acquired_at TEXT NOT NULL
            )
            """,
            """
            CREATE UNIQUE INDEX idx_workshop_room_artifact
            ON workshop_room_items (artifact_id) WHERE artifact_id IS NOT NULL
            """,
        ),
    ),
    Migration(
        version=20,
        name="selfdev_proposals",
        statements=(
            # 聊天触发的代码改动只先落成提案；用户在观察窗确认后，执行器才会在隔离副本尝试。
            """
            CREATE TABLE selfdev_proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_message TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                rationale TEXT NOT NULL,
                diff TEXT NOT NULL,
                changes_json TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('proposed', 'applying', 'applied',
                                      'rejected', 'failed', 'reverted')),
                created_at TEXT NOT NULL,
                decided_at TEXT,
                applied_at TEXT,
                test_output TEXT NOT NULL DEFAULT '',
                backup_dir TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT ''
            )
            """,
            """
            CREATE INDEX idx_selfdev_proposals_created
            ON selfdev_proposals (created_at DESC, id DESC)
            """,
        ),
    ),
)


class Database:
    """一个数据库文件对应一个对象；每次连接都启用 WAL 与外键。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA journal_mode = WAL")
        # WAL + NORMAL 在应用崩溃时保持一致性，并避免每次小提交都等待磁盘刷写；
        # 对桌面宠物的逐次小状态提交来说，这比 FULL 更合适。
        connection.execute("PRAGMA synchronous = NORMAL")
        return connection

    def initialize(self) -> None:
        """按版本顺序应用尚未执行的迁移；重复调用是安全的。"""

        connection = self.connect()
        try:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )
                """
            )
            connection.commit()
            applied = {
                int(row["version"])
                for row in connection.execute("SELECT version FROM schema_migrations")
            }
            for migration in MIGRATIONS:
                if migration.version in applied:
                    continue
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    for statement in migration.statements:
                        connection.execute(statement)
                    connection.execute(
                        "INSERT INTO schema_migrations(version, name, applied_at) "
                        "VALUES (?, ?, ?)",
                        (
                            migration.version,
                            migration.name,
                            datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        ),
                    )
                    connection.execute(f"PRAGMA user_version = {migration.version}")
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
        finally:
            connection.close()
