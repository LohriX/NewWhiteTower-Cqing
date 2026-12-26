"""固定模板只读搜索：端点锁死、主题校验、有限配额与失败审计。"""

from __future__ import annotations

import asyncio
import random
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from _helpers import FakeClock, boot_engine
from project_pet.application.web_search import SearchReading, WebSearchService
from project_pet.environment.search import (
    LOCAL_TEMPLATES,
    SEARCH_ENDPOINT,
    SearchConfig,
    SearchConfigError,
    SearchFetcher,
    SearchQuery,
    build_search_url,
    load_search_config,
    make_search_query,
)
from project_pet.environment.web import FeedItem, WebFetchError


def _public_resolver(addresses: tuple[str, ...] = ("93.184.216.34",)):
    async def resolve(host: str, port: int) -> tuple[str, ...]:
        return addresses

    return resolve


def _config(**overrides: object) -> SearchConfig:
    values: dict[str, object] = {
        "enabled": True,
        "topics": ("人工智能", "太空探索"),
        "cooldown_minutes": 60,
        "max_searches_per_day": 2,
        "max_results": 2,
        "timeout_seconds": 5.0,
    }
    values.update(overrides)
    return SearchConfig(**values)  # type: ignore[arg-type]


def test_search_defaults_off_and_example_is_valid(tmp_path: Path) -> None:
    missing = load_search_config(tmp_path / "missing.json")
    assert missing.enabled is False and missing.topics == ()
    assert missing.cooldown_minutes == 120
    assert missing.max_searches_per_day == 4
    example = load_search_config(
        Path(__file__).resolve().parents[1] / "config" / "search.example.json"
    )
    assert example.enabled is False
    assert example.topics == ("人工智能", "太空探索", "动物")
    assert example.cooldown_minutes == 120
    assert example.max_searches_per_day == 4 and example.max_results == 3


@pytest.mark.parametrize(
    "topic",
    ["", " 人工智能", "人工智能 ", "https://example.com", "a/b", "x" * 25, "AI\nsearch", "猫?狗"],
)
def test_topics_reject_urls_paths_control_chars_and_long_text(topic: str) -> None:
    with pytest.raises(SearchConfigError):
        make_search_query(topic)


def test_search_config_rejects_unknown_fields_duplicates_and_unsafe_limits(tmp_path: Path) -> None:
    with pytest.raises(SearchConfigError, match="未知字段"):
        load_search_config_from(tmp_path, {"enabled": False, "endpoint": "https://evil.example"})
    with pytest.raises(SearchConfigError, match="重复"):
        _config(topics=("AI", "ai"))
    with pytest.raises(SearchConfigError, match="至少要配置"):
        _config(topics=())
    for overrides in (
        {"cooldown_minutes": 59},
        {"max_searches_per_day": 9},
        {"max_results": 6},
        {"timeout_seconds": 4.9},
    ):
        with pytest.raises(SearchConfigError):
            _config(**overrides)


def load_search_config_from(tmp_path: Path, payload: dict[str, object]) -> SearchConfig:
    import json

    path = tmp_path / "search.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return load_search_config(path)


def test_query_only_uses_local_templates_and_fixed_bing_endpoint() -> None:
    query = make_search_query("人工智能", 2)
    assert query.template in LOCAL_TEMPLATES
    assert query.text == "人工智能 最新进展"
    url = build_search_url(query.text)
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == SEARCH_ENDPOINT
    assert parts.hostname == "cn.bing.com" and parts.port is None
    assert parse_qs(parts.query) == {"format": ["rss"], "q": ["人工智能 最新进展"]}
    encoded = build_search_url("A&B #测试")
    assert urlsplit(encoded).hostname == "cn.bing.com"
    assert "A%26B" in encoded and "B #测试" not in encoded
    with pytest.raises(SearchConfigError):
        SearchQuery("AI", "{evil}", "anything")
    with pytest.raises(SearchConfigError):
        SearchQuery("AI", "{topic}", "not matching template")
    with pytest.raises(SearchConfigError):
        build_search_url("多行\n文字")


def test_search_fetcher_reads_only_titles_and_summaries_from_fixed_endpoint() -> None:
    body = (
        b'<?xml version="1.0"?><rss><channel>'
        b"<item><title>A &amp; B</title><link>https://example.com/a</link><description>&lt;p&gt;summary&lt;/p&gt;</description></item>"
        b"<item><title>Second</title><description>short</description></item>"
        b"<item><title>Third should be trimmed</title><description>x</description></item>"
        b"</channel></rss>"
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, headers={"content-type": "text/xml; charset=utf-8"}, content=body
        )

    config = _config()
    query = make_search_query("人工智能", 1)
    items = asyncio.run(
        SearchFetcher(
            config,
            transport=httpx.MockTransport(handler),
            resolver=_public_resolver(),
        ).search(query)
    )
    assert [item.title for item in items] == ["A & B", "Second"]
    assert items[0].summary == "summary"
    assert items[0].link == "https://example.com/a"
    assert len(seen) == 1
    assert seen[0].url.host == "cn.bing.com" and seen[0].url.path == "/search"
    assert seen[0].url.params["format"] == "rss"
    assert seen[0].url.params["q"] == "什么是人工智能"
    assert "cookie" not in seen[0].headers and "authorization" not in seen[0].headers


class _FakeSearchClient:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls: list[SearchQuery] = []
        self.error = error

    async def search(self, query: SearchQuery) -> tuple[FeedItem, ...]:
        self.calls.append(query)
        if self.error is not None:
            raise self.error
        return (
            FeedItem(title="一条标题", summary="一段可以展示的摘要"),
            FeedItem(title="二条标题", summary="第二段摘要"),
        )


def test_autonomous_search_uses_local_templates_counts_attempts_and_recovers(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    fake = _FakeSearchClient()
    service = WebSearchService(
        built.state, _config(), clock=clock, rng=random.Random(7), fetcher=fake
    )
    assert service.enabled and service.due()
    first = asyncio.run(service.maybe_search())
    assert isinstance(first, SearchReading)
    assert first.topic in ("人工智能", "太空探索")
    assert first.template == LOCAL_TEMPLATES[0]
    assert first.query == first.template.format(topic=first.topic)
    assert first.headline == "一条标题" and first.summary == "一段可以展示的摘要"
    assert "一条标题" in first.spoken_line and "一段可以展示的摘要" in first.spoken_line
    assert service.searches_today == 1 and service.last_reading == first

    event = next(
        entry for entry in built.state.recent_history(20) if entry.kind == "web_search"
    )
    assert event.metadata["query"] == first.query
    assert event.metadata["source"] == "必应 RSS 搜索"
    assert event.metadata["result_count"] == 2
    assert event.metadata["results"] == [
        {"title": "一条标题", "summary": "一段可以展示的摘要"},
        {"title": "二条标题", "summary": "第二段摘要"},
    ]

    clock.now += timedelta(minutes=59)
    assert not service.due() and asyncio.run(service.maybe_search()) is None
    clock.now += timedelta(minutes=1)
    second = asyncio.run(service.maybe_search())
    assert second is not None and second.template == LOCAL_TEMPLATES[1]
    assert second.query.startswith("什么是") and len(fake.calls) == 2
    assert service.searches_today == 2 and not service.due()

    restored = WebSearchService(
        built.state, _config(), clock=clock, rng=random.Random(8), fetcher=fake
    )
    assert restored.searches_today == 2 and not restored.due()
    clock.now += timedelta(days=1)
    assert restored.due()


def test_forced_search_skips_cooldown_but_respects_daily_limit(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    fake = _FakeSearchClient()
    service = WebSearchService(
        built.state, _config(), clock=clock, rng=random.Random(7), fetcher=fake
    )
    try:
        first = asyncio.run(service.maybe_search())
        assert first is not None and len(fake.calls) == 1
        clock.now += timedelta(minutes=1)
        assert not service.due()
        assert asyncio.run(service.maybe_search()) is None
        forced = asyncio.run(service.maybe_search(force=True))
        assert forced is not None and len(fake.calls) == 2
        assert not service.can_search_now()
        clock.now += timedelta(minutes=1)
        assert asyncio.run(service.maybe_search(force=True)) is None
        assert len(fake.calls) == 2
    finally:
        built.store.close()


def test_search_failure_counts_attempt_keeps_reason_and_never_leaks_detail(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    timeout_fake = _FakeSearchClient(
        error=WebFetchError("搜索服务请求超时", code="connect_timeout")
    )
    service = WebSearchService(
        built.state, _config(), clock=clock, rng=random.Random(1), fetcher=timeout_fake
    )
    assert asyncio.run(service.maybe_search()) is None
    assert service.searches_today == 1 and not service.due()
    failed = next(
        entry for entry in built.state.recent_history(20) if entry.kind == "web_search_failed"
    )
    assert failed.metadata["reason"] == "搜索服务请求超时"
    assert failed.metadata["reason_code"] == "connect_timeout"

    clock.now += timedelta(minutes=60)
    unexpected = WebSearchService(
        built.state,
        _config(),
        clock=clock,
        fetcher=_FakeSearchClient(error=RuntimeError("secret-search-detail")),
    )
    assert asyncio.run(unexpected.maybe_search()) is None
    assert unexpected.searches_today == 2
    events = [
        entry
        for entry in built.state.recent_history(20)
        if entry.kind == "web_search_failed"
    ]
    assert len(events) == 2
    assert events[0].metadata["reason"] == "unexpected_error"
    assert "secret-search-detail" not in str(events[0].metadata)
    assert "secret-search-detail" not in events[0].message


def test_disabled_search_never_calls_client(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    fake = _FakeSearchClient()
    service = WebSearchService(
        built.state,
        _config(enabled=False),
        clock=clock,
        fetcher=fake,
    )
    assert not service.enabled and not service.due()
    assert asyncio.run(service.maybe_search()) is None and fake.calls == []
