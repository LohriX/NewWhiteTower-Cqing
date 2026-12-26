"""在终端查看内部状态、自主目标、行为统计和最近决策，方便调试。

用法：.venv/Scripts/python.exe -X utf8 tools/inspect_state.py
打开日常数据目录中的 pet.db（旧版本数据库会先升级结构）。只读取已保存数据。
"""

from __future__ import annotations

from project_pet.autonomy.behaviors import BEHAVIORS
from project_pet.autonomy.models import GoalStatus
from project_pet.domain.models import ACTIVITY_LABELS, MOOD_LABELS
from project_pet.infrastructure.paths import user_data_dir
from project_pet.infrastructure.repositories import SQLiteStateStore

GOAL_STATUS_LABELS = {
    GoalStatus.ACTIVE: "进行中",
    GoalStatus.COMPLETED: "已完成",
    GoalStatus.ABANDONED: "已放弃",
}


def main() -> int:
    db_path = user_data_dir() / "pet.db"
    if not db_path.is_file():
        print(f"尚未找到状态数据库：{db_path}")
        print("先启动一次 Project Pet，再重新运行本工具。")
        return 1
    with SQLiteStateStore(db_path) as store:
        state = store.load_state()
        if state is None:
            print("数据库尚未保存内部状态；先启动一次 Project Pet。")
            return 1
        position = store.load_window_position()
        events = store.recent_events(limit=30)
        active_goal = store.load_active_goal()
        goals = store.list_goals(limit=6)
        stats = store.load_behavior_stats()
        active = store.load_active_behavior()
    print(f"数据库：{db_path}")
    print(f"活动：{ACTIVITY_LABELS[state.activity.value]}（{state.activity.value}）")
    print(f"精力：{state.energy:.2f}/100   好奇心：{state.curiosity:.2f}/100")
    print(f"情绪表达：{MOOD_LABELS[state.mood.value]}（由活动、精力和好奇心推导）")
    print("兴趣：" + "，".join(f"{name} {value:.1%}" for name, value in state.interests))
    print(f"当前目标：{state.current_goal or '（暂无，下一拍由自主引擎决定）'}")
    print(f"剩余计划：{' → '.join(state.plan) if state.plan else '（无）'}")
    if active_goal is not None:
        print(f"目标进度：{active_goal.progress:.0%}（目标 #{active_goal.id}，由自己创建）")
    print(f"窗口位置：{position if position is not None else '（尚未保存）'}")
    print(
        f"状态版本：revision={state.revision}；"
        f"更新时间：{state.updated_at.astimezone().isoformat(timespec='seconds')}"
    )
    if active is None:
        print("正在执行的自主行为：（此刻没有；可能暂停/手动预览，或等待下一拍）")
    else:
        elapsed = active.duration_seconds - active.remaining_seconds
        print(
            f"正在执行的自主行为：{active.label}（{active.behavior.value}）"
            f"  已进行 {elapsed:.1f}/{active.duration_seconds:.1f} 秒"
        )
        print(f"  原因：{active.reason}")
        if active.target_x is not None:
            print(f"  移动目标：{active.target_zone} ({active.target_x}, {active.target_y})")

    print("最近的目标（最新在前）：")
    if not goals:
        print("  （尚未创建）")
    for goal in goals:
        mark = GOAL_STATUS_LABELS[goal.status]
        print(f"  #{goal.id} [{mark} {goal.progress:.0%}] {goal.title}")
        for step in goal.plan:
            print(f"      {'✓' if step.completed else '○'} {step.title}（{step.behavior.value}）")

    print("行为偏好（由历史结果学习，修正有界）：")
    if not stats:
        print("  （还没有完成或被打断的行为）")
    for stat in sorted(stats.values(), key=lambda item: (-item.attempts, item.behavior.value)):
        label = BEHAVIORS[stat.behavior].label if stat.behavior in BEHAVIORS else stat.behavior.value
        print(
            f"  {label}：尝试 {stat.attempts} 次，完成 {stat.successes} 次，"
            f"平均回报 {stat.avg_reward:+.3f}，偏好修正 {stat.bias:+.3f}"
        )

    decision = next((entry for entry in events if entry.kind == "behavior_started"), None)
    print("最近一次自主决策（最新）：")
    if decision is None:
        print("  （尚无自主行为记录）")
    else:
        data = decision.metadata
        local_time = decision.occurred_at.astimezone().strftime("%m-%d %H:%M:%S")
        print(f"  [{local_time}] {decision.message}")
        if "score" in data:
            print(f"  得分：{float(data['score']):+.3f}")
            parts = data.get("components", {})
            if isinstance(parts, dict):
                print(
                    "  分数构成：基础 {base:+.3f} · 目标 {goal:+.3f} · 历史偏好 {learned:+.3f}"
                    " · 重复抑制 {repeat:+.3f} · 微弱扰动 {jitter:+.3f}".format(
                        **{
                            key: float(parts.get(key, 0.0))
                            for key in ("base", "goal", "learned", "repeat", "jitter")
                        }
                    )
                )
            alternatives = data.get("alternatives", [])
            if isinstance(alternatives, list) and alternatives:
                print("  其他候选：" + "，".join(
                    f"{item.get('behavior')} {float(item.get('score', 0)):+.3f}"
                    for item in alternatives
                    if isinstance(item, dict)
                ))
    print("最近的自主结果（最新在前）：")
    outcomes = [
        entry
        for entry in events
        if entry.kind in {"behavior_completed", "behavior_interrupted"}
    ][:5]
    if not outcomes:
        print("  （尚无）")
    for entry in outcomes:
        local_time = entry.occurred_at.astimezone().strftime("%m-%d %H:%M:%S")
        reward = entry.metadata.get("reward")
        result = "完成" if entry.kind == "behavior_completed" else "被打断"
        print(f"  [{local_time}] {result} · {entry.message}" + (f" · 回报 {float(reward):+.3f}" if isinstance(reward, (int, float)) else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
