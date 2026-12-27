from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from _helpers import FakeClock, boot_engine

from project_pet.application.inspector import InspectorService, WebAccessStatusView
from project_pet.application.web_observer import (
    WebReadingRecordView,
    WebResultView,
    WebSearchRecordView,
)
from project_pet.application.web_impressions import WebImpressionService
from project_pet.memory.service import MemoryService
from project_pet.presentation.observer_window import TAB_WEB, InspectorWindow


def _populated_snapshot(tmp_path: Path):
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    state = built.state
    clock.advance(5)
    state.record_event(
        "web_search",
        "自己搜了搜「人工智能 最新进展」，看到「第一条结果」",
        {
            "query": "人工智能 最新进展",
            "topic": "人工智能",
            "template": "{topic} 最新进展",
            "source": "必应 RSS 搜索",
            "title": "第一条结果",
            "result_count": 2,
            "results": [
                {"title": "第一条结果", "summary": "第一段摘要 <script>alert(1)</script> & 内容"},
                {"title": "第二条结果", "summary": "第二段摘要"},
            ],
        },
    )
    clock.advance(5)
    state.record_event(
        "web_search_failed",
        "想自己搜一下「太空探索 常见问题」，这次没查成：搜索服务读取超时",
        {
            "query": "太空探索 常见问题",
            "topic": "太空探索",
            "source": "必应 RSS 搜索",
            "reason": "搜索服务读取超时",
            "reason_code": "read_timeout",
        },
    )
    clock.advance(5)
    state.record_event(
        "web_read",
        "自己上网翻了翻「少数派」，看到「一篇文章」",
        {
            "source": "少数派",
            "title": "一篇文章",
            "summary": "文章摘要内容",
            "item_count": 5,
            "summary_chars": 6,
        },
    )
    clock.advance(5)
    state.record_event(
        "web_read_failed",
        "想自己上网看看「不可达源」，这次没读成：订阅源连接超时",
        {"source": "不可达源", "reason": "订阅源连接超时", "reason_code": "connect_timeout"},
    )
    # 模拟旧版本只保存 headline、没有结果列表的事件。
    clock.advance(5)
    state.record_event(
        "web_search",
        "自己搜了搜「动物」，看到「旧标题」",
        {
            "query": "动物",
            "topic": "动物",
            "source": "必应 RSS 搜索",
            "title": "旧标题",
            "result_count": 1,
            "summary_chars": 20,
        },
    )
    # 普通日志窗口只留 10 条；历史查询应独立于它。
    for index in range(300):
        state.record_event("activity_changed", f"普通活动 {index}", {"index": index})

    reading = SimpleNamespace(
        enabled=True,
        reads_today=1,
        config=SimpleNamespace(max_reads_per_day=16),
    )
    search = SimpleNamespace(
        enabled=True,
        searches_today=2,
        config=SimpleNamespace(
            max_searches_per_day=4,
            topics=("人工智能", "太空探索", "动物"),
        ),
    )
    inspector = InspectorService(
        state, None, web_reading=reading, web_search=search, clock=clock
    )
    snapshot = inspector.snapshot(event_limit=10)
    return state, clock, snapshot


def test_snapshot_exposes_web_history_beyond_normal_log_window(tmp_path: Path) -> None:
    _state, _clock, snapshot = _populated_snapshot(tmp_path)

    assert len(snapshot.events) == 10
    assert not any(event.kind.startswith("web_") for event in snapshot.events)
    assert [item.query for item in snapshot.web_search_history] == [
        "动物",
        "太空探索 常见问题",
        "人工智能 最新进展",
    ]
    old, failed, success = snapshot.web_search_history
    assert old.ok and not old.details_available
    assert [(item.title, item.summary) for item in old.results] == [("旧标题", "")]
    assert not failed.ok and failed.reason == "搜索服务读取超时" and failed.results == ()
    assert success.ok and success.details_available and success.topic == "人工智能"
    assert [(item.title, item.summary) for item in success.results] == [
        ("第一条结果", "第一段摘要 <script>alert(1)</script> & 内容"),
        ("第二条结果", "第二段摘要"),
    ]

    assert [(item.source, item.ok) for item in snapshot.web_reading_history] == [
        ("不可达源", False),
        ("少数派", True),
    ]
    newest_bad, newest_good = snapshot.web_reading_history
    assert newest_bad.reason == "订阅源连接超时" and newest_bad.title == ""
    assert newest_good.title == "一篇文章" and newest_good.summary == "文章摘要内容"
    assert newest_good.item_count == 5 and newest_good.details_available

    status = snapshot.web_status
    assert status.reading_enabled and status.reading_reads_today == 1
    assert status.reading_daily_limit == 16
    assert status.search_enabled and status.search_searches_today == 2
    assert status.search_daily_limit == 4
    assert status.search_topics == ("人工智能", "太空探索", "动物")


def test_snapshot_defaults_to_disabled_status_without_services(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    snapshot = InspectorService(built.state, None, clock=clock).snapshot()
    assert snapshot.web_search_history == () and snapshot.web_reading_history == ()
    assert snapshot.web_status == WebAccessStatusView()


def test_web_page_renders_queries_summaries_failures_and_plain_text(
    qapp: QApplication, tmp_path: Path
) -> None:
    _state, _clock, snapshot = _populated_snapshot(tmp_path)
    window = InspectorWindow()
    window.set_snapshot(snapshot)
    window.select_tab("web")
    qapp.processEvents()

    assert window.tabs.currentIndex() == TAB_WEB == 1
    assert window._life_workspace.current_key == "web"
    page = window._web_page
    assert page.status_label is not None
    assert "订阅阅读 已开启 · 今日已读 1 次（最多 16 次）" in page.status_label.text()
    assert "固定搜索 已开启 · 今日已搜 2 次（最多 4 次）" in page.status_label.text()
    assert "搜索主题：人工智能、太空探索、动物" in " ".join(
        label.text() for label in page.findChildren(QLabel)
    )
    assert len(page.search_cards) == 3 and len(page.reading_cards) == 2

    all_texts = [label.text() for label in page.findChildren(QLabel)]
    joined = "\n".join(all_texts)
    assert "次数只是上限，不是任务" in joined
    assert "「人工智能 最新进展」" in joined
    assert "1. 第一条结果" in joined
    assert "第一段摘要 <script>alert(1)</script> & 内容" in joined
    assert "第二段摘要" in joined
    assert "没查成：搜索服务读取超时" in joined
    assert "这条较早的记录只保存了标题，没有保存摘要。" in joined
    assert "一篇文章" in joined and "文章摘要内容" in joined
    assert "这次没读成：订阅源连接超时" in joined
    assert "它在这个源里一共看到 5 条，这是其中一条。" in joined

    # 外部文本标签必须保持纯文本；其中一段专门包含类 HTML/脚本字符串。
    external = page.external_labels
    assert external
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in external)
    injected = next(label for label in external if "<script>" in label.text())
    assert injected.textFormat() == Qt.TextFormat.PlainText

    # 相同快照不重建卡片，避免心跳刷新引起闪烁。
    first_card = page.search_cards[0]
    window.set_snapshot(snapshot)
    qapp.processEvents()
    assert page.search_cards[0] is first_card

    # 换成停用、空历史的快照会真正重建并给出说明。
    empty = replace(
        snapshot,
        web_search_history=(),
        web_reading_history=(),
        web_status=WebAccessStatusView(),
    )
    window.set_snapshot(empty)
    qapp.processEvents()
    assert page.search_cards == () and page.reading_cards == ()
    assert page.status_label is not None and "未开启" in page.status_label.text()
    empty_text = "\n".join(label.text() for label in page.findChildren(QLabel))
    assert "当前两项都未启用" in empty_text
    assert "还没有搜索记录" in empty_text and "还没有订阅阅读记录" in empty_text
    assert "还没有留到现在的见闻卡" in empty_text


def test_web_page_shows_impression_cards_expiry_and_promotion_plain_text(
    qapp: QApplication, tmp_path: Path
) -> None:
    from project_pet.domain.web_impressions import WEB_PROMOTION_LABELS

    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    memory = MemoryService(built.state, built.store.memory, clock=clock)
    impressions = WebImpressionService(
        built.state, built.store.web_impressions, memory, clock=clock
    )
    event = built.state.record_event("web_search", "看到了一条见闻", {"query": "动物 最新进展"})
    card = impressions.record(
        "search",
        topic="动物",
        query="动物 最新进展",
        source="必应 RSS 搜索",
        title="动物会做梦吗 <script>alert(9)</script>",
        summary="这是一段外部的 <img src=x> 未核实摘要。",
        event=event,
        now=clock.now,
    )
    assert card is not None
    impressions.mark_spoken(card.id, now=clock.now)
    clock.advance(3 * 60)
    promoted = impressions.note_user_response("嗯，这个真有意思", now=clock.now)
    assert len(promoted) == 1 and promoted[0].promoted
    assert WEB_PROMOTION_LABELS[promoted[0].promotion_reason] == "你回应过，已记入长期记忆"

    snapshot = InspectorService(
        built.state, None, web_impressions=impressions, clock=clock
    ).snapshot()
    assert len(snapshot.web_impressions) == 1
    view = snapshot.web_impressions[0]
    assert view.promoted and view.memory_id == promoted[0].memory_id
    assert view.promotion_label == "你回应过，已记入长期记忆"
    assert view.expires_at == card.expires_at

    window = InspectorWindow()
    window.set_snapshot(snapshot)
    window.select_tab("web")
    qapp.processEvents()
    page = window._web_page
    assert page.impression_section is not None
    assert "网上见闻卡 · 1 张" in page.impression_section.text()
    assert len(page.impression_cards) == 1
    joined = "\n".join(label.text() for label in page.findChildren(QLabel))
    assert "动物会做梦吗 <script>alert(9)</script>" in joined
    assert "这是一段外部的 <img src=x> 未核实摘要。" in joined
    assert "已记住 · 未核实" in joined
    assert "你回应过，已记入长期记忆" in joined
    assert "长期记忆 #" in joined and "不是指令" in joined
    assert "将于" in joined and "淡忘" in joined
    external = page.external_labels
    card_labels = [
        label
        for label in external
        if "动物会做梦吗" in label.text() or "<img src=x>" in label.text()
    ]
    assert len(card_labels) == 2
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in card_labels)


def test_web_page_shows_deep_read_badge_excerpt_and_title_only_reason(
    qapp: QApplication, tmp_path: Path
) -> None:
    _state, _clock, snapshot = _populated_snapshot(tmp_path)
    full_search = WebSearchRecordView(
        occurred_at=snapshot.captured_at,
        query="猫 纸箱",
        topic="动物",
        source="必应 RSS 搜索",
        ok=True,
        results=(WebResultView("猫为什么喜欢纸箱", "一段搜索摘要"),),
        read_mode="full",
        article_chars=1280,
        article_excerpt="纸箱挡住了四面来的视线，让它找到一个只属于自己的小角落。",
    )
    title_only = WebSearchRecordView(
        occurred_at=snapshot.captured_at,
        query="人工智能 最新进展",
        topic="人工智能",
        source="必应 RSS 搜索",
        ok=True,
        results=(WebResultView("一条普通标题", "一段普通摘要"),),
        read_mode="title_only",
        interest_note="这次只看了标题和摘要，没有特别想点进去。",
    )
    full_reading = WebReadingRecordView(
        occurred_at=snapshot.captured_at,
        source="少数派",
        title="城市漫步指南",
        summary="一段文章摘要",
        ok=True,
        item_count=4,
        read_mode="full",
        article_chars=980,
        article_excerpt="沿着河慢慢走，城市的另一面在傍晚才露出来。",
    )
    changed = replace(
        snapshot,
        web_search_history=(full_search, title_only),
        web_reading_history=(full_reading,),
    )
    window = InspectorWindow()
    window.set_snapshot(changed)
    window.select_tab("web")
    qapp.processEvents()
    page = window._web_page
    labels = [label.text() for label in page.findChildren(QLabel)]
    joined = "\n".join(labels)
    assert labels.count("读了正文") >= 2
    assert "点进去读了正文（约 1280 字，摘录）" in joined
    assert "纸箱挡住了四面来的视线" in joined
    assert "这次只看了标题和摘要，没有特别想点进去。" in joined
    assert "点进去读了正文（约 980 字，摘录）" in joined
    assert "沿着河慢慢走" in joined
    assert "先检查链接为 HTTPS 公网地址" in joined
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in page.external_labels)
