"""自改提案：聊天触发、必须由用户确认后才会由本地执行器尝试应用。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum


class ProposalStatus(str, Enum):
    PROPOSED = "proposed"
    APPLYING = "applying"
    APPLIED = "applied"
    REJECTED = "rejected"
    FAILED = "failed"
    REVERTED = "reverted"

    @property
    def label(self) -> str:
        return {
            ProposalStatus.PROPOSED: "待你确认",
            ProposalStatus.APPLYING: "正在隔离测试",
            ProposalStatus.APPLIED: "已应用",
            ProposalStatus.REJECTED: "已放弃",
            ProposalStatus.FAILED: "未应用（测试或校验失败）",
            ProposalStatus.REVERTED: "已撤销",
        }[self]


def _text(value: object, label: str, *, minimum: int, maximum: int) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} 必须是字符串")
    if not minimum <= len(value) <= maximum:
        raise ValueError(f"{label} 长度必须在 {minimum} 到 {maximum} 之间")
    return value


@dataclass(frozen=True)
class SelfDevChange:
    """一个文件内的一处精确替换；old_text 必须在文件中唯一出现。"""

    path: str
    old_text: str
    new_text: str

    def __post_init__(self) -> None:
        _text(self.path, "改动路径", minimum=1, maximum=240)
        _text(self.old_text, "旧片段", minimum=1, maximum=24_000)
        _text(self.new_text, "新片段", minimum=0, maximum=24_000)
        if self.old_text == self.new_text:
            raise ValueError("改动前后不能完全相同")


@dataclass(frozen=True)
class SelfDevProposal:
    id: int = 0
    source_message: str = ""
    title: str = ""
    summary: str = ""
    rationale: str = ""
    diff: str = ""
    changes: tuple[SelfDevChange, ...] = ()
    status: ProposalStatus = ProposalStatus.PROPOSED
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    decided_at: datetime | None = None
    applied_at: datetime | None = None
    test_output: str = ""
    backup_dir: str = ""
    error: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id < 0:
            raise ValueError("提案编号必须是非负整数")
        if not isinstance(self.status, ProposalStatus):
            raise TypeError("status 必须是 ProposalStatus")
        if not isinstance(self.changes, tuple) or any(
            not isinstance(change, SelfDevChange) for change in self.changes
        ):
            raise TypeError("changes 必须是 SelfDevChange 元组")
        if not self.changes:
            raise ValueError("提案至少包含一处改动")
        _text(self.source_message, "来源消息", minimum=1, maximum=1_200)
        _text(self.title, "提案标题", minimum=1, maximum=120)
        _text(self.summary, "提案摘要", minimum=0, maximum=600)
        _text(self.rationale, "提案理由", minimum=0, maximum=800)
        _text(self.diff, "差异文本", minimum=1, maximum=40_000)
        _text(self.test_output, "测试输出", minimum=0, maximum=4_000)
        _text(self.backup_dir, "备份目录", minimum=0, maximum=1_000)
        _text(self.error, "错误信息", minimum=0, maximum=500)
        for value in (self.created_at, self.decided_at, self.applied_at):
            if value is None:
                continue
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("提案时间必须带时区")

    @property
    def pending(self) -> bool:
        return self.status is ProposalStatus.PROPOSED

    @property
    def applied(self) -> bool:
        return self.status is ProposalStatus.APPLIED

    @property
    def files(self) -> tuple[str, ...]:
        ordered: list[str] = []
        for change in self.changes:
            if change.path not in ordered:
                ordered.append(change.path)
        return tuple(ordered)

    def with_status(
        self,
        status: ProposalStatus,
        *,
        decided_at: datetime | None = None,
        applied_at: datetime | None = None,
        test_output: str | None = None,
        backup_dir: str | None = None,
        error: str | None = None,
    ) -> SelfDevProposal:
        return replace(
            self,
            status=status,
            decided_at=self.decided_at if decided_at is None else decided_at,
            applied_at=self.applied_at if applied_at is None else applied_at,
            test_output=self.test_output if test_output is None else test_output,
            backup_dir=self.backup_dir if backup_dir is None else backup_dir,
            error=self.error if error is None else error,
        )


__all__ = ["ProposalStatus", "SelfDevChange", "SelfDevProposal"]
