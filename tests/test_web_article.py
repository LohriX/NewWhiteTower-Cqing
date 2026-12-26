"""安全正文深读：链接校验、无跳转抓取、正文抽取、兴趣闸门与服务集成。"""

from __future__ import annotations

import asyncio
import json
import random
from datetime import timedelta

import httpx
import pytest

from _helpers import FakeClock, boot_engine

from project_pet.application.web_interest import (
    assess_interest,
    compose_web_summary,
    maybe_read_article,
)
from project_pet.application.web_reading import WebReadingService
from project_pet.application.web_search import WebSearchService
from project_pet.domain.models import InternalState
from project_pet.environment.article import (
    ArticleFetcher,
    ArticleFetchConfig,
    ArticlePage,
    extract_article_text,
)
from project_pet.environment.search import SearchConfig
from project_pet.environment.web import (
    FeedItem,
    FeedSource,
    WebAccessConfig,
    WebFetchError,
)

_ARTICLE_HTML = (
    "<html><head><title>标题：猫与纸箱</title><script>track()</script></head>"
    "<body><nav>首页 登录 注册</nav>"
    "<article><h1>猫为什么喜欢纸箱</h1>"
    "<p>春日的午后，一只猫钻进纸箱，只露出尾巴。纸箱挡住了四面来的视线，"
    "让它在陌生的屋子里也能找到一个只属于自己的小角落。</p>"
    "<script>alert('bad')</script>"
    "<p>动物行为观察发现，狭小、温暖又有一点遮挡的空间，常常会让猫更快放松下来。"
    "它们并不需要很大的地方，只需要一个可以安心观察外面的位置。</p>"
    "<aside>相关推荐：十个猫窝</aside></article>"
    "<footer>版权所有 联系我们</footer></body></html>"
)


def _public_resolver(addresses: tuple[str, ...] = ("93.184.216.34",)):
    async def resolve(host: str, port: int) -> tuple[str, ...]:
        return addresses

    return resolve


def _config(**overrides: object) -> ArticleFetchConfig:
    values: dict[str, object] = {
        "timeout_seconds": 2.0,
        "max_bytes": 16 * 1024,
        "max_chars": 4000,
    }
    values.update(overrides)
    return ArticleFetchConfig(**values)  # type: ignore[arg-type]


def _eager_state(clock: FakeClock) -> InternalState:
    return InternalState(
        energy=85.0,
        curiosity=95.0,
        focus=40.0,
        social=70.0,
        mood_pressure=0.6,
        updated_at=clock.now,
    )


def _tired_state(clock: FakeClock) -> InternalState:
    return InternalState(
        energy=18.0,
        curiosity=5.0,
        focus=70.0,
        social=20.0,
        mood_pressure=-0.5,
        updated_at=clock.now,
    )


@pytest.mark.parametrize(
    "url",
    [
        "",
        "file:///C:/Windows/win.ini",
        "javascript:alert(1)",
        "http://example.com/article",
        "https://127.0.0.1/article",
        "https://10.0.0.8/article",
        "https://localhost/article",
        "https://user:pass@example.com/article",
        "https://example.com:8443/article",
    ],
)
def test_unsafe_article_links_are_rejected_before_any_request(url: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text=_ARTICLE_HTML)

    fetcher = ArticleFetcher(
        _config(),
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver(),
    )
    with pytest.raises(WebFetchError) as caught:
        asyncio.run(fetcher.fetch(url))
    assert caught.value.code == "unsafe_link"
    assert calls == []


def test_article_link_resolving_to_private_address_is_rejected_without_request() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text=_ARTICLE_HTML)

    fetcher = ArticleFetcher(
        _config(),
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver(("93.184.216.34", "192.168.1.9")),
    )
    with pytest.raises(WebFetchError) as caught:
        asyncio.run(fetcher.fetch("https://example.com/article"))
    assert caught.value.code == "unsafe_link"
    assert calls == []


def test_article_fetcher_rejects_redirect_wrong_type_oversize_and_empty_pages() -> None:
    cases = [
        (302, {"location": "http://127.0.0.1/secret", "content-type": "text/html"}, b"", "redirect_blocked"),
        (200, {"content-type": "image/png"}, b"not html", "not_html"),
        (200, {"content-type": "text/html; charset=utf-8"}, b"<p>" + b"a" * 17000 + b"</p>", "too_large"),
        (200, {"content-type": "text/html; charset=utf-8"}, b"<html><body><p>too short</p></body></html>", "empty_content"),
    ]
    for status, headers, body, expected in cases:
        fetcher = ArticleFetcher(
            _config(),
            transport=httpx.MockTransport(
                lambda request, status=status, headers=headers, body=body: httpx.Response(
                    status, headers=headers, content=body
                )
            ),
            resolver=_public_resolver(),
        )
        with pytest.raises(WebFetchError) as caught:
            asyncio.run(fetcher.fetch("https://example.com/article"))
        assert caught.value.code == expected


def test_article_fetcher_extracts_readable_text_without_scripts_nav_or_cookies() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=_ARTICLE_HTML.encode("utf-8"),
        )

    page = asyncio.run(
        ArticleFetcher(
            _config(),
            transport=httpx.MockTransport(handler),
            resolver=_public_resolver(),
        ).fetch("https://example.com/article")
    )
    assert isinstance(page, ArticlePage)
    assert page.host == "example.com"
    assert "猫为什么喜欢纸箱" in page.text
    assert "只属于自己的小角落" in page.text
    assert "狭小、温暖" in page.text
    assert "track(" not in page.text and "alert(" not in page.text
    assert "首页" not in page.text and "相关推荐" not in page.text and "版权所有" not in page.text
    assert page.char_count == len(page.text) and page.truncated is False
    assert len(seen) == 1
    assert "cookie" not in seen[0].headers and "authorization" not in seen[0].headers
    assert seen[0].url.host == "example.com"


def test_article_text_truncates_to_the_requested_limit() -> None:
    html = "<article>" + "".join(
        f"<p>第 {index} 段讲的是猫在纸箱里如何获得安全感，以及它们为什么偏爱狭小又温暖的空间。</p>"
        for index in range(30)
    ) + "</article>"
    text, truncated = extract_article_text(html, max_chars=300)
    assert truncated is True
    assert len(text) <= 300 and text.endswith("…")
    assert "第 0 段" in text


def test_interest_gate_prefers_matching_topics_and_blocks_when_tired() -> None:
    clock = FakeClock()
    eager = assess_interest(
        _eager_state(clock),
        title="人工智能与猫：它们为什么喜欢纸箱",
        summary="动物行为观察发现，猫喜欢狭小空间带来的安全感，也会回应人的声音。",
        topic="人工智能",
        rng=random.Random(2),
    )
    assert eager.interested is True
    assert eager.score >= 0.55
    assert "科技" in eager.matches and "动物" in eager.matches

    tired = assess_interest(
        InternalState(
            energy=18.0, curiosity=5.0, focus=70.0, social=20.0, updated_at=clock.now
        ),
        title="人工智能与猫",
        summary="一段摘要",
        topic="人工智能",
        rng=random.Random(2),
    )
    assert tired.score == 0.0 and tired.interested is False
    assert compose_web_summary("原始摘要", "正文内容", limit=40).startswith("原始摘要 正文摘录：")


class _RecordingArticleClient:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls: list[str] = []
        self.error = error
        self.text = (
            "纸箱挡住了四面来的视线，让猫在陌生的屋子里找到一个只属于自己的角落。"
            "动物行为观察发现，狭小、温暖又有一点遮挡的空间会让猫更快放松下来。"
        )

    async def fetch(self, url: str) -> ArticlePage:
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        return ArticlePage(host="example.com", text=self.text, char_count=len(self.text))


def test_maybe_read_article_only_fetches_when_interested_and_link_is_safe() -> None:
    clock = FakeClock()
    eager = _eager_state(clock)
    title = "人工智能与猫：它们为什么喜欢纸箱"
    summary = "动物行为观察发现，猫喜欢狭小空间带来的安全感，也会回应人的声音，这是很有趣的新研究。"
    fake = _RecordingArticleClient()

    no_link = asyncio.run(
        maybe_read_article(
            eager, FeedItem(title, summary), fetcher=fake, rng=random.Random(2), topic="人工智能"
        )
    )
    assert no_link.full_read is False and no_link.attempted is False
    assert "没有可以打开的链接" in no_link.read_note
    assert fake.calls == []

    unsafe = asyncio.run(
        maybe_read_article(
            eager,
            FeedItem(title, summary, link="https://127.0.0.1/private"),
            fetcher=fake,
            rng=random.Random(2),
            topic="人工智能",
        )
    )
    assert unsafe.full_read is False and unsafe.failure_code == "unsafe_link"
    assert fake.calls == []

    read = asyncio.run(
        maybe_read_article(
            eager,
            FeedItem(title, summary, link="https://example.com/cat-box"),
            fetcher=fake,
            rng=random.Random(2),
            topic="人工智能",
        )
    )
    assert read.full_read is True and read.article is not None
    assert fake.calls == ["https://example.com/cat-box"]

    tired = asyncio.run(
        maybe_read_article(
            _tired_state(clock),
            FeedItem(title, summary, link="https://example.com/cat-box"),
            fetcher=fake,
            rng=random.Random(2),
            topic="人工智能",
        )
    )
    assert tired.full_read is False and tired.attempted is False and fake.calls == ["https://example.com/cat-box"]


class _FakeSearchClient:
    def __init__(self, item: FeedItem) -> None:
        self.item = item
        self.calls = 0

    async def search(self, query):
        self.calls += 1
        return (self.item, FeedItem("第二条结果", "第二段摘要", link="https://example.com/second"))


def test_search_service_reads_body_when_interested_and_never_stores_link(tmp_path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False, initial=_eager_state(clock))
    try:
        item = FeedItem(
            "人工智能与猫：它们为什么喜欢纸箱",
            "动物行为观察发现，猫喜欢狭小空间带来的安全感，也会回应人的声音，这是很有趣的新研究。",
            link="https://example.com/cat-box",
        )
        article = _RecordingArticleClient()
        service = WebSearchService(
            built.state,
            SearchConfig(
                enabled=True,
                topics=("人工智能",),
                cooldown_minutes=60,
                max_searches_per_day=1,
                max_results=2,
                timeout_seconds=5.0,
            ),
            clock=clock,
            rng=random.Random(2),
            fetcher=_FakeSearchClient(item),
            article_fetcher=article,
        )
        reading = asyncio.run(service.maybe_search())
        assert reading is not None and reading.full_read is True
        assert reading.full_text == article.text
        assert "正文摘录：" in reading.summary
        assert article.calls == ["https://example.com/cat-box"]
        event = next(
            entry for entry in built.state.recent_history(20) if entry.kind == "web_search"
        )
        metadata = event.metadata
        assert metadata["read_mode"] == "full"
        assert metadata["article_chars"] == len(article.text)
        assert "纸箱挡住了四面来的视线" in metadata["article_excerpt"]
        assert metadata["results"] == [
            {"title": item.title, "summary": item.summary},
            {"title": "第二条结果", "summary": "第二段摘要"},
        ]
        assert "https://example.com" not in json.dumps(metadata, ensure_ascii=False)
    finally:
        built.store.close()


def test_search_service_leaves_body_unopened_when_not_interested(tmp_path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False, initial=_tired_state(clock))
    try:
        item = FeedItem(
            "人工智能与猫",
            "一段摘要",
            link="https://example.com/cat-box",
        )
        article = _RecordingArticleClient()
        service = WebSearchService(
            built.state,
            SearchConfig(
                enabled=True,
                topics=("人工智能",),
                cooldown_minutes=60,
                max_searches_per_day=1,
                max_results=2,
                timeout_seconds=5.0,
            ),
            clock=clock,
            rng=random.Random(2),
            fetcher=_FakeSearchClient(item),
            article_fetcher=article,
        )
        reading = asyncio.run(service.maybe_search())
        assert reading is not None and reading.full_read is False
        assert reading.full_text == ""
        assert article.calls == []
        event = next(
            entry for entry in built.state.recent_history(20) if entry.kind == "web_search"
        )
        assert event.metadata["read_mode"] == "title_only"
        assert event.metadata["interest_score"] == 0.0
        assert "点进去读正文" not in event.message
    finally:
        built.store.close()


class _FakeFeedClient:
    def __init__(self, item: FeedItem) -> None:
        self.item = item

    async def fetch(self, source: FeedSource) -> tuple[FeedItem, ...]:
        return (self.item,)


def test_rss_reading_service_reads_article_body_only_when_interested(tmp_path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False, initial=_eager_state(clock))
    try:
        item = FeedItem(
            "猫为什么喜欢纸箱",
            "动物行为观察发现，猫喜欢狭小空间带来的安全感，纸箱能挡住视线，让它们觉得安全又暖和。",
            link="https://example.com/cats",
        )
        config = WebAccessConfig(
            enabled=True,
            sources=(FeedSource("测试源", "https://feeds.example.com/rss.xml"),),
            cooldown_minutes=30,
            max_reads_per_day=2,
            max_items=5,
            timeout_seconds=2.0,
            max_bytes=32 * 1024,
        )
        article = _RecordingArticleClient()
        service = WebReadingService(
            built.state,
            config,
            clock=clock,
            rng=random.Random(2),
            fetcher=_FakeFeedClient(item),
            article_fetcher=article,
        )
        reading = asyncio.run(service.maybe_browse())
        assert reading is not None and reading.full_read is True
        assert reading.full_text == article.text
        assert article.calls == ["https://example.com/cats"]
        event = next(
            entry for entry in built.state.recent_history(20) if entry.kind == "web_read"
        )
        assert event.metadata["read_mode"] == "full"
        assert "只属于自己的角落" in event.metadata["article_excerpt"]
        assert "https://example.com" not in json.dumps(event.metadata, ensure_ascii=False)
    finally:
        built.store.close()


def test_article_fetch_failure_is_recorded_as_title_only_without_losing_the_search(tmp_path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False, initial=_eager_state(clock))
    try:
        item = FeedItem(
            "人工智能与猫：它们为什么喜欢纸箱",
            "动物行为观察发现，猫喜欢狭小空间带来的安全感，也会回应人的声音，这是很有趣的新研究。",
            link="https://example.com/cat-box",
        )
        article = _RecordingArticleClient(error=WebFetchError("正文页面发生跳转，已拒绝跟随", code="redirect_blocked"))
        service = WebSearchService(
            built.state,
            SearchConfig(
                enabled=True,
                topics=("人工智能",),
                cooldown_minutes=60,
                max_searches_per_day=1,
                max_results=2,
                timeout_seconds=5.0,
            ),
            clock=clock,
            rng=random.Random(2),
            fetcher=_FakeSearchClient(item),
            article_fetcher=article,
        )
        reading = asyncio.run(service.maybe_search())
        assert reading is not None and reading.full_read is False
        assert reading.summary == item.summary
        event = next(
            entry for entry in built.state.recent_history(20) if entry.kind == "web_search"
        )
        assert event.metadata["read_mode"] == "title_only"
        assert event.metadata["full_read_failed"] == "redirect_blocked"
        assert "没有特别" not in event.metadata.get("interest_note", "")
        assert "点进去读正文" in event.metadata["interest_note"]
    finally:
        built.store.close()
