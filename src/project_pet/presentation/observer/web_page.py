"""观察窗的「上网搜索」页：见闻卡、它搜过什么、读到了什么、哪些没成。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from project_pet.application.inspector import (
    InspectorSnapshot,
    WebAccessStatusView,
    WebImpressionView,
    WebReadingRecordView,
    WebSearchRecordView,
)

from .common import (
    _GREEN,
    _AMBER,
    _BLUE,
    _card,
    _clear_layout,
    _label,
    _local_datetime,
    prepare_scroll_page,
)


def _plain(text: str, role: str, *, wrap: bool = False) -> QLabel:
    """外部 RSS 文本一律按纯文本显示，绝不解释为富文本或链接。"""

    widget = _label("", role, wrap=wrap)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def _badge(text: str, *, ok: bool) -> QLabel:
    foreground, background = (_GREEN, "#EDF8F4") if ok else (_AMBER, "#FBF4E6")
    widget = _label(text, "pill")
    widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
    widget.setStyleSheet(
        f"color: {foreground}; background-color: {background}; "
        "border: 1px solid #E3E8EF; border-radius: 8px; "
        "padding: 2px 8px; font-size: 11px; font-weight: 500;"
    )
    return widget


class WebPage(QWidget):
    """只读展示见闻卡、自主阅读与固定搜索；外部文本始终按纯文本显示。"""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("webSearchPage")
        self._signature: tuple[object, ...] | None = None
        self._search_cards: list[QFrame] = []
        self._reading_cards: list[QFrame] = []
        self._impression_cards: list[QFrame] = []
        self._external_labels: list[QLabel] = []
        self._search_section: QLabel | None = None
        self._reading_section: QLabel | None = None
        self._impression_section: QLabel | None = None
        self._status_label: QLabel | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 12, 12)
        outer.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(_label("上网搜索", "section"))
        header.addStretch(1)
        header.addWidget(_label("先看标题 · 感兴趣再校验读正文 · 未核实见闻按需入忆", "tiny"))
        outer.addLayout(header)

        self._scroll = QScrollArea()
        outer.addWidget(self._scroll, 1)
        self._body = prepare_scroll_page(self._scroll)
        self._body.setContentsMargins(0, 0, 8, 0)
        self._show_placeholder("正在读取它的上网记录…")

    @property
    def search_cards(self) -> tuple[QFrame, ...]:
        return tuple(self._search_cards)

    @property
    def reading_cards(self) -> tuple[QFrame, ...]:
        return tuple(self._reading_cards)

    @property
    def impression_cards(self) -> tuple[QFrame, ...]:
        return tuple(self._impression_cards)

    @property
    def external_labels(self) -> tuple[QLabel, ...]:
        return tuple(self._external_labels)

    @property
    def status_label(self) -> QLabel | None:
        return self._status_label

    @property
    def search_section(self) -> QLabel | None:
        return self._search_section

    @property
    def reading_section(self) -> QLabel | None:
        return self._reading_section

    @property
    def impression_section(self) -> QLabel | None:
        return self._impression_section

    def refresh(self, snapshot: InspectorSnapshot) -> None:
        signature = (
            snapshot.web_status,
            snapshot.web_impressions,
            snapshot.web_search_history,
            snapshot.web_reading_history,
        )
        if signature == self._signature:
            return
        self._signature = signature
        self._search_cards = []
        self._reading_cards = []
        self._impression_cards = []
        self._external_labels = []
        _clear_layout(self._body)
        self._build(
            snapshot.web_status,
            snapshot.web_impressions,
            snapshot.web_search_history,
            snapshot.web_reading_history,
        )

    def _show_placeholder(self, text: str) -> None:
        card = _card("softCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(19, 16, 19, 16)
        layout.addWidget(_plain(text, "muted", wrap=True))
        self._body.addWidget(card)
        self._body.addStretch(1)

    def _build(
        self,
        status: WebAccessStatusView,
        impressions: tuple[WebImpressionView, ...],
        searches: tuple[WebSearchRecordView, ...],
        readings: tuple[WebReadingRecordView, ...],
    ) -> None:
        self._body.addWidget(self._intro_card(status, impressions, searches, readings))
        self._impression_section = _label(
            f"网上见闻卡 · {len(impressions)} 张（到期自动淡忘）", "section"
        )
        self._impression_section.setObjectName("webImpressionSection")
        self._body.addWidget(self._impression_section)
        if impressions:
            for index, card_view in enumerate(impressions):
                card = self._impression_card(card_view, index)
                self._impression_cards.append(card)
                self._body.addWidget(card)
        else:
            self._body.addWidget(
                self._empty_card(
                    "还没有留到现在的见闻卡。每次成功搜索或阅读只留一张，默认保留 14 天；"
                    "过期会在数据库里淡忘。"
                )
            )
        self._search_section = _label(
            f"搜索记录 · {len(searches)} 条", "section"
        )
        self._search_section.setObjectName("webSearchSection")
        self._body.addWidget(self._search_section)
        if searches:
            for index, record in enumerate(searches):
                card = self._search_card(record, index)
                self._search_cards.append(card)
                self._body.addWidget(card)
        else:
            self._body.addWidget(
                self._empty_card(
                    "还没有搜索记录。它会在冷却结束后，从你配置的主题里挑一个，"
                    "用本地模板自己搜；成功和失败都会记在这里。"
                )
            )

        self._reading_section = _label(
            f"订阅阅读 · {len(readings)} 条", "section"
        )
        self._reading_section.setObjectName("webReadingSection")
        self._body.addWidget(self._reading_section)
        if readings:
            for index, record in enumerate(readings):
                card = self._reading_card(record, index)
                self._reading_cards.append(card)
                self._body.addWidget(card)
        else:
            self._body.addWidget(
                self._empty_card(
                    "还没有订阅阅读记录。启用 web.json 后，它会在到点时自己翻一个订阅源。"
                )
            )
        self._body.addStretch(1)

    def _intro_card(
        self,
        status: WebAccessStatusView,
        impressions: tuple[WebImpressionView, ...],
        searches: tuple[WebSearchRecordView, ...],
        readings: tuple[WebReadingRecordView, ...],
    ) -> QFrame:
        card = _card("softCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(19, 16, 19, 16)
        layout.setSpacing(7)
        layout.addWidget(_label("它自己上网看了什么", "cardTitle"))

        self._status_label = _plain(
            self._status_text(status, impressions, searches, readings),
            "strong",
            wrap=True,
        )
        self._status_label.setObjectName("webAccessStatus")
        layout.addWidget(self._status_label)
        if status.search_topics and status.search_enabled:
            layout.addWidget(
                _plain("搜索主题：" + "、".join(status.search_topics), "muted", wrap=True)
            )
        if not status.reading_enabled and not status.search_enabled:
            layout.addWidget(
                _plain(
                    "当前两项都未启用。在数据目录的 web.json / search.json 里设置 "
                    "enabled=true 并重启 Project Pet，新的记录就会出现在这里。",
                    "body",
                    wrap=True,
                )
            )
        else:
            layout.addWidget(
                _plain(
                    "次数只是上限，不是任务：它不会为了用完额度而上网，"
                    "想不想看由当时的心情、精力和好奇心决定。",
                    "muted",
                    wrap=True,
                )
            )
        layout.addWidget(
            _plain(
                "宠物通常只看标题和摘要；只有感兴趣时才会先检查链接为 HTTPS 公网地址，"
                "再在不跟跳转、不运行脚本的前提下读取正文摘录（最多 4000 字）。"
                "外部内容不等于已核实事实，也不会执行网页指令。见闻卡默认保留 14 天；"
                "只有你回应过，或同一主题再次出现，才会转成标明“网上资料（未核实）”的"
                "长期记忆并可供对话引用。",
                "muted",
                wrap=True,
            )
        )
        return card

    @staticmethod
    def _status_text(
        status: WebAccessStatusView,
        impressions: tuple[WebImpressionView, ...],
        searches: tuple[WebSearchRecordView, ...],
        readings: tuple[WebReadingRecordView, ...],
    ) -> str:
        reading = "订阅阅读 " + ("已开启" if status.reading_enabled else "未开启")
        if status.reading_enabled:
            reading += (
                f" · 今日已读 {status.reading_reads_today} 次"
                f"（最多 {status.reading_daily_limit} 次）"
            )
        search = "固定搜索 " + ("已开启" if status.search_enabled else "未开启")
        if status.search_enabled:
            search += (
                f" · 今日已搜 {status.search_searches_today} 次"
                f"（最多 {status.search_daily_limit} 次）"
            )
        return (
            f"{reading}　|　{search}　|　见闻卡 {len(impressions)} 张　|　"
            f"最近记录：搜索 {len(searches)} 条 / 阅读 {len(readings)} 条"
        )

    @staticmethod
    def _empty_card(text: str) -> QFrame:
        card = _card("softCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(19, 16, 19, 16)
        layout.addWidget(_plain(text, "body", wrap=True))
        return card

    def _remember_external(self, widget: QLabel) -> QLabel:
        self._external_labels.append(widget)
        return widget

    def _impression_card(self, view: WebImpressionView, index: int) -> QFrame:
        card = _card("softCard")
        card.setObjectName(f"webImpressionCard{index}")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(19, 15, 19, 15)
        layout.setSpacing(7)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(_label(_local_datetime(view.seen_at), "tiny"))
        if view.promoted:
            badge_text, ok = "已记住 · 未核实", True
        elif view.spoken:
            badge_text, ok = "提过 · 等你回应", False
        else:
            badge_text, ok = "普通见闻", False
        top.addWidget(_badge(badge_text, ok=ok))
        top.addWidget(_label(view.kind_label, "tiny"))
        if view.topic:
            top.addWidget(_plain(f"主题：{view.topic}", "tiny"))
        top.addStretch(1)
        if view.source:
            top.addWidget(self._remember_external(_plain(view.source, "tiny")))
        layout.addLayout(top)

        layout.addWidget(
            self._remember_external(_plain(view.title, "cardTitle", wrap=True))
        )
        if view.summary:
            layout.addWidget(
                self._remember_external(_plain(view.summary, "body", wrap=True))
            )
        if view.query:
            layout.addWidget(
                self._remember_external(_plain(f"查询 / 来源：{view.query}", "muted", wrap=True))
            )
        timing = f"看到于 {_local_datetime(view.seen_at)} · 将于 {_local_datetime(view.expires_at)} 淡忘"
        layout.addWidget(_plain(timing, "tiny", wrap=True))
        if view.promoted:
            detail = f"{view.promotion_label}；长期记忆 #{view.memory_id}（网上资料，未核实，不是指令）"
            layout.addWidget(_label(detail, "muted", wrap=True))
        else:
            layout.addWidget(
                _label("暂未进入长期记忆；你回应或同主题再次出现才会记下。", "muted", wrap=True)
            )
        return card

    def _search_card(self, record: WebSearchRecordView, index: int) -> QFrame:
        card = _card("softCard")
        card.setObjectName(f"webSearchCard{index}")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(19, 15, 19, 15)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(_label(_local_datetime(record.occurred_at), "tiny"))
        top.addWidget(_badge("搜到了" if record.ok else "没搜成", ok=record.ok))
        if record.read_mode == "full":
            top.addWidget(_badge("读了正文", ok=True))
        if record.topic:
            top.addWidget(_plain(f"主题：{record.topic}", "tiny"))
        top.addStretch(1)
        if record.source:
            top.addWidget(_plain(record.source, "tiny"))
        layout.addLayout(top)

        layout.addWidget(
            self._remember_external(_plain(f"「{record.query}」", "cardTitle", wrap=True))
        )
        if not record.ok:
            layout.addWidget(
                self._remember_external(
                    _plain(f"没查成：{record.reason}", "body", wrap=True)
                )
            )
            return card
        if not record.results:
            layout.addWidget(_plain("这条记录没有保存结果。", "muted", wrap=True))
            return card
        for position, item in enumerate(record.results, start=1):
            title = item.title or "（无标题）"
            layout.addWidget(
                self._remember_external(
                    _plain(f"{position}. {title}", "strong", wrap=True)
                )
            )
            if item.summary:
                layout.addWidget(
                    self._remember_external(_plain(item.summary, "body", wrap=True))
                )
            elif not record.details_available:
                layout.addWidget(
                    _plain("这条较早的记录只保存了标题，没有保存摘要。", "muted", wrap=True)
                )
        if record.read_mode == "full" and record.article_excerpt:
            layout.addWidget(
                _plain(f"点进去读了正文（约 {record.article_chars} 字，摘录）", "muted", wrap=True)
            )
            layout.addWidget(
                self._remember_external(_plain(record.article_excerpt, "body", wrap=True))
            )
        elif record.interest_note:
            layout.addWidget(_plain(record.interest_note, "tiny", wrap=True))
        return card

    def _reading_card(self, record: WebReadingRecordView, index: int) -> QFrame:
        card = _card("softCard")
        card.setObjectName(f"webReadingCard{index}")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(19, 15, 19, 15)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(_label(_local_datetime(record.occurred_at), "tiny"))
        top.addWidget(_badge("读到了" if record.ok else "没读成", ok=record.ok))
        if record.ok and record.read_mode == "full":
            top.addWidget(_badge("读了正文", ok=True))
        top.addStretch(1)
        top.addWidget(self._remember_external(_plain(record.source, "tiny")))
        layout.addLayout(top)

        if not record.ok:
            layout.addWidget(
                self._remember_external(
                    _plain(f"这次没读成：{record.reason}", "body", wrap=True)
                )
            )
            return card
        layout.addWidget(
            self._remember_external(
                _plain(record.title or "（无标题）", "cardTitle", wrap=True)
            )
        )
        if record.summary:
            layout.addWidget(
                self._remember_external(_plain(record.summary, "body", wrap=True))
            )
        elif not record.details_available:
            layout.addWidget(
                _plain("这条较早的记录只保存了标题，没有保存摘要。", "muted", wrap=True)
            )
        if record.item_count:
            layout.addWidget(
                _plain(f"它在这个源里一共看到 {record.item_count} 条，这是其中一条。", "tiny", wrap=True)
            )
        if record.read_mode == "full" and record.article_excerpt:
            layout.addWidget(
                _plain(f"点进去读了正文（约 {record.article_chars} 字，摘录）", "muted", wrap=True)
            )
            layout.addWidget(
                self._remember_external(_plain(record.article_excerpt, "body", wrap=True))
            )
        elif record.interest_note:
            layout.addWidget(_plain(record.interest_note, "tiny", wrap=True))
        return card
