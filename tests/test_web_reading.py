"""只读自主上网的边界测试：默认关闭、拒绝内网、受控解析、配额和运行时接线。"""

from __future__ import annotations

import asyncio
import json
import random
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from _helpers import FakeClock, boot_engine
from project_pet.application.web_autonomy import WebAutonomyScheduler
from project_pet.application.web_reading import WebReading, WebReadingService
from project_pet.application.web_search import SearchReading
from project_pet.environment.web import (
    FeedItem,
    FeedFetcher,
    FeedSource,
    WebAccessConfig,
    WebConfigError,
    WebFetchError,
    ensure_public_source,
    load_web_config,
    parse_feed,
    validate_source_url,
)


def _public_resolver(addresses: tuple[str, ...]):
    async def resolve(host: str, port: int) -> tuple[str, ...]:
        return addresses

    return resolve


def _config(*sources: FeedSource, **overrides: object) -> WebAccessConfig:
    values: dict[str, object] = {
        "enabled": True,
        "sources": sources,
        "cooldown_minutes": 30,
        "max_reads_per_day": 2,
        "max_items": 5,
        "timeout_seconds": 2.0,
        "max_bytes": 32 * 1024,
    }
    values.update(overrides)
    return WebAccessConfig(**values)  # type: ignore[arg-type]


def _source(name: str = "测试源", host: str = "feeds.example.com") -> FeedSource:
    return FeedSource(name=name, url=f"https://{host}/rss.xml")


def test_web_config_defaults_off_and_example_is_valid(tmp_path: Path) -> None:
    missing = load_web_config(tmp_path / "missing.json")
    assert missing.enabled is False
    assert missing.sources == ()
    assert missing.active_sources == ()
    assert missing.cooldown_minutes == 30
    assert missing.max_reads_per_day == 16

    example = Path(__file__).resolve().parents[1] / "config" / "web.example.json"
    config = load_web_config(example)
    assert config.enabled is True
    assert [source.host for source in config.sources] == [
        "sspai.com",
        "pansci.asia",
        "www.douban.com",
        "www.ifanr.com",
        "www.solidot.org",
        "www.gcores.com",
        "www.artforum.com.cn",
        "www.chinanews.com.cn",
    ]
    assert config.timeout_seconds == 20.0
    assert config.cooldown_minutes == 30
    assert config.max_reads_per_day == 24

    disabled = tmp_path / "web.json"
    disabled.write_text(
        json.dumps({"enabled": False, "sources": [{"name": "A", "url": "https://a.example/rss"}]}),
        encoding="utf-8",
    )
    loaded = load_web_config(disabled)
    assert loaded.enabled is False
    assert loaded.active_sources == ()


@pytest.mark.parametrize(
    "url",
    [
        "http://feeds.example.com/rss",
        "https://user:pass@feeds.example.com/rss",
        "https://feeds.example.com:8443/rss",
        "https://localhost/rss",
        "https://127.0.0.1/rss",
        "https://10.0.0.8/rss",
        "https://[::1]/rss",
        "https://intranet.local/rss",
        "https://singlelabel/rss",
        "https://feeds.example.com\\@evil.example/rss",
        "https://fea%64s.example.com/rss",
        "ftp://feeds.example.com/rss",
    ],
)
def test_source_urls_reject_non_public_or_parser_ambiguous_targets(url: str) -> None:
    with pytest.raises(WebConfigError):
        validate_source_url(url)


def test_web_config_rejects_unknown_fields_and_excessive_limits(tmp_path: Path) -> None:
    cases = [
        {"enabled": True, "sources": []},
        {"enabled": "yes", "sources": [{"name": "A", "url": "https://a.example/rss"}]},
        {"enabled": True, "sources": [{"name": "A", "url": "https://a.example/rss", "extra": 1}]},
        {"enabled": True, "sources": [{"name": "A", "url": "https://a.example/rss"}], "max_reads_per_day": 25},
        {"enabled": True, "sources": [{"name": "A", "url": "https://a.example/rss"}], "cooldown_minutes": 29},
        {"enabled": True, "sources": [{"name": "A", "url": "https://a.example/rss"}], "timeout_seconds": 31},
        {"enabled": True, "sources": [{"name": "A", "url": "https://a.example/rss"}], "typo": 1},
    ]
    for index, payload in enumerate(cases):
        path = tmp_path / f"bad-{index}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(WebConfigError):
            load_web_config(path)


def test_resolver_requires_every_answer_to_be_public() -> None:
    url = "https://feeds.example.com/rss"
    assert asyncio.run(
        ensure_public_source(url, resolver=_public_resolver(("93.184.216.34",)))
    ) == "feeds.example.com"
    for addresses in (("127.0.0.1",), ("10.0.0.1",), ("93.184.216.34", "192.168.1.9")):
        with pytest.raises(WebFetchError):
            asyncio.run(ensure_public_source(url, resolver=_public_resolver(addresses)))


def test_parse_rss_and_atom_to_clean_bounded_plain_text() -> None:
    rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>测试</title>
      <item><title> &lt;b&gt;第一篇&lt;/b&gt; &amp; 标题 </title>
        <link>https://example.com/first</link>
        <description><![CDATA[<p>摘要 <script>alert(1)</script><a href="x">链接</a></p>]]></description>
      </item>
      <item><title>第二篇</title><description>普通摘要</description></item>
    </channel></rss>""".encode()
    items = parse_feed(rss, max_items=1)
    assert len(items) == 1
    assert items[0].title == "第一篇 & 标题"
    assert items[0].summary == "摘要 链接"
    assert items[0].link == "https://example.com/first"
    assert "<" not in items[0].summary and "alert" not in items[0].summary

    atom = """<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom"><title>Atom</title>
      <entry><title>命名空间条目</title>
        <link rel="alternate" href="https://example.com/atom-entry"/>
        <summary type="html">&lt;p&gt;来自 Atom 的摘要&lt;/p&gt;</summary></entry>
      <entry><title>没有摘要也可以</title></entry>
    </feed>""".encode()
    entries = parse_feed(atom, max_items=5)
    assert [item.title for item in entries] == ["命名空间条目", "没有摘要也可以"]
    assert entries[0].summary == "来自 Atom 的摘要"
    assert entries[0].link == "https://example.com/atom-entry"
    assert entries[1].summary == ""


def test_parse_feed_rejects_entities_empty_and_non_feed_xml() -> None:
    bad_inputs = [
        b"",
        b"<html><body>not a feed</body></html>",
        b"<?xml version='1.0'?><!DOCTYPE rss [<!ENTITY x 'x'>]><rss/>",
        b"<feed><entry><title>  </title></entry></feed>",
    ]
    for payload in bad_inputs:
        with pytest.raises(WebFetchError):
            parse_feed(payload)


def test_fetcher_reads_allowed_xml_without_cookies_or_redirects() -> None:
    source = _source()
    body = b"<rss><channel><item><title>hello</title><description>world</description></item></channel></rss>"
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, headers={"content-type": "application/rss+xml; charset=utf-8"}, content=body)

    config = _config(source)
    items = asyncio.run(
        FeedFetcher(
            config,
            transport=httpx.MockTransport(handler),
            resolver=_public_resolver(("93.184.216.34",)),
        ).fetch(source)
    )
    assert len(seen) == 1 and len(items) == 1
    assert items[0].title == "hello" and items[0].summary == "world"
    assert "cookie" not in seen[0].headers and "authorization" not in seen[0].headers
    assert seen[0].headers["user-agent"].startswith("ProjectPet/")

    def redirect(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"location": "https://evil.example/rss"})

    seen.clear()
    with pytest.raises(WebFetchError, match="重定向"):
        asyncio.run(
            FeedFetcher(
                config,
                transport=httpx.MockTransport(redirect),
                resolver=_public_resolver(("93.184.216.34",)),
            ).fetch(source)
        )
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("headers", "body", "match"),
    [
        ({"content-type": "text/html"}, b"<html />", "内容类型"),
        ({"content-type": "application/xml"}, b"x" * (16 * 1024 + 1), "大小上限"),
        ({"content-type": "application/xml"}, b"<rss/>", "没有可读"),
    ],
)
def test_fetcher_rejects_wrong_type_oversize_and_empty_feed(
    headers: dict[str, str], body: bytes, match: str
) -> None:
    source = _source()
    config = _config(source, max_bytes=16 * 1024)
    with pytest.raises(WebFetchError, match=match):
        asyncio.run(
            FeedFetcher(
                config,
                transport=httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, content=body)),
                resolver=_public_resolver(("93.184.216.34",)),
            ).fetch(source)
        )


def test_fetcher_enforces_one_total_deadline_for_a_slow_source() -> None:
    source = _source()
    config = _config(source, timeout_seconds=2.0)

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(
            200,
            headers={"content-type": "application/xml"},
            content=b"<rss><channel><item><title>too late</title></item></channel></rss>",
        )

    with pytest.raises(WebFetchError, match="超时"):
        asyncio.run(
            FeedFetcher(
                config,
                transport=httpx.MockTransport(slow_handler),
                resolver=_public_resolver(("93.184.216.34",)),
            ).fetch(source)
        )


def test_fetcher_classifies_connect_timeout_and_dns_deadline() -> None:
    source = _source()
    config = _config(source)

    def connect_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("connect timed out", request=request)

    with pytest.raises(WebFetchError) as caught:
        asyncio.run(
            FeedFetcher(
                config,
                transport=httpx.MockTransport(connect_timeout),
                resolver=_public_resolver(("93.184.216.34",)),
            ).fetch(source)
        )
    assert str(caught.value) == "订阅源请求超时"
    assert caught.value.code == "connect_timeout"

    async def slow_resolver(host: str, port: int) -> tuple[str, ...]:
        await asyncio.sleep(1)
        return ("93.184.216.34",)

    with pytest.raises(WebFetchError) as dns:
        asyncio.run(
            ensure_public_source(
                source.url, resolver=slow_resolver, timeout_seconds=0.05
            )
        )
    assert str(dns.value) == "无法解析订阅源域名"
    assert dns.value.code == "dns_timeout"


class _FakeFeedClient:
    def __init__(self, *, fail_first: bool = False, unexpected: bool = False) -> None:
        self.calls: list[FeedSource] = []
        self.fail_first = fail_first
        self.unexpected = unexpected

    async def fetch(self, source: FeedSource):
        from project_pet.environment.web import FeedItem

        self.calls.append(source)
        if self.unexpected:
            raise RuntimeError("secret-client-detail")
        if self.fail_first and len(self.calls) == 1:
            raise WebFetchError("订阅源请求超时")
        return (FeedItem(title=f"来自{source.name}的标题", summary="一段可以展示的摘要"),)


def test_autonomous_reading_respects_cooldown_daily_limit_and_audit(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    first, second = _source("甲源", "a.example.com"), _source("乙源", "b.example.com")
    config = _config(first, second, cooldown_minutes=30, max_reads_per_day=2)
    fake = _FakeFeedClient()
    service = WebReadingService(built.state, config, clock=clock, rng=random.Random(3), fetcher=fake)
    assert service.enabled and service.due()

    reading = asyncio.run(service.maybe_browse())
    assert isinstance(reading, WebReading) and reading.title.endswith("的标题")
    assert len(fake.calls) == 1 and fake.calls[0] in (first, second)
    assert service.reads_today == 1 and not service.due()
    assert service.last_reading == reading
    events = built.state.recent_history(10)
    web_event = next(entry for entry in events if entry.kind == "web_read")
    assert "自己上网翻了翻" in web_event.message
    assert web_event.metadata["source"] == reading.source
    assert web_event.metadata["summary"] == "一段可以展示的摘要"
    assert web_event.metadata["summary_chars"] == len("一段可以展示的摘要")

    clock.now += timedelta(minutes=29)
    assert not service.due() and asyncio.run(service.maybe_browse()) is None
    clock.now += timedelta(minutes=1)
    second_reading = asyncio.run(service.maybe_browse())
    assert second_reading is not None and len(fake.calls) == 2
    assert fake.calls[0] is not fake.calls[1]
    assert service.reads_today == 2
    clock.now += timedelta(hours=4)
    assert not service.due() and asyncio.run(service.maybe_browse()) is None
    assert len(fake.calls) == 2

    # 重启不能刷新当日额度：从既有活动日志恢复次数，也恢复冷却锚点。
    restored_fake = _FakeFeedClient()
    restored = WebReadingService(
        built.state, config, clock=clock, rng=random.Random(4), fetcher=restored_fake
    )
    assert restored.reads_today == 2 and not restored.due()
    clock.now += timedelta(days=1)
    assert restored.due()


def test_failure_counts_as_attempt_and_bad_exception_does_not_leak_detail(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    source = _source()
    config = _config(source, cooldown_minutes=30, max_reads_per_day=2)
    fake = _FakeFeedClient(unexpected=True)
    service = WebReadingService(built.state, config, clock=clock, fetcher=fake)
    assert asyncio.run(service.maybe_browse()) is None
    assert service.reads_today == 1 and not service.due()
    failed = next(entry for entry in built.state.recent_history(10) if entry.kind == "web_read_failed")
    assert failed.metadata["reason"] == "unexpected_error"
    assert "secret-client-detail" not in failed.message and "secret-client-detail" not in str(failed.metadata)
    clock.now += timedelta(minutes=30)
    assert service.due() and len(fake.calls) == 1

    restored = WebReadingService(
        built.state, config, clock=clock, fetcher=_FakeFeedClient(fail_first=True)
    )
    assert restored.reads_today == 1 and restored.due()
    assert asyncio.run(restored.maybe_browse()) is None
    assert restored.reads_today == 2 and not restored.due()
    reasons = [
        entry.metadata["reason"]
        for entry in built.state.recent_history(10)
        if entry.kind == "web_read_failed"
    ]
    assert "订阅源请求超时" in reasons


def test_disabled_service_never_calls_fetcher(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    fake = _FakeFeedClient()
    config = WebAccessConfig(enabled=False, sources=(_source(),))
    service = WebReadingService(built.state, config, clock=clock, fetcher=fake)
    assert not service.enabled and not service.due()
    assert asyncio.run(service.maybe_browse()) is None and fake.calls == []


class _ZeroCursor(random.Random):
    def randrange(self, start: int, stop: int | None = None, step: int = 1) -> int:
        return int(start)

    def choice(self, seq):
        return seq[0]


class _FlakyBySourceFeedClient:
    def __init__(self, failing: set[str]) -> None:
        self.calls: list[str] = []
        self.failing = set(failing)
        self._rounds: dict[str, int] = {}

    async def fetch(self, source: FeedSource) -> tuple[FeedItem, ...]:
        self.calls.append(source.name)
        if source.name in self.failing:
            raise WebFetchError("订阅源请求超时", code="connect_timeout")
        rounds = self._rounds.get(source.name, 0) + 1
        self._rounds[source.name] = rounds
        return (
            FeedItem(title=f"来自{source.name}的第 {rounds} 条标题", summary="摘要"),
            FeedItem(title=f"来自{source.name}的第 {rounds} 条备用标题", summary="备用摘要"),
        )


def test_failed_source_fails_over_once_then_backs_off(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    bad, good = _source("坏源", "bad.example.com"), _source("好源", "good.example.com")
    config = _config(bad, good, cooldown_minutes=30, max_reads_per_day=3)
    fake = _FlakyBySourceFeedClient({"坏源"})
    service = WebReadingService(
        built.state, config, clock=clock, rng=_ZeroCursor(1), fetcher=fake
    )

    first = asyncio.run(service.maybe_browse())
    assert first is not None and first.source == "好源"
    assert fake.calls == ["坏源", "好源"]
    assert service.reads_today == 1
    assert not any(
        entry.kind == "web_read_failed" for entry in built.state.recent_history(20)
    )
    event = next(
        entry for entry in built.state.recent_history(20) if entry.kind == "web_read"
    )
    assert event.metadata["failed_sources"] == ["坏源"]

    # 失败源至少退避一个自己的冷却窗口；下一次正常轮转先读健康源。
    clock.now += timedelta(minutes=30)
    second = asyncio.run(service.maybe_browse())
    assert second is not None and second.source == "好源"
    assert fake.calls == ["坏源", "好源", "坏源", "好源"]

    # 再轮转到坏源时仍然先试一次，连续第三次失败后自己的退避窗口翻倍。
    clock.now += timedelta(minutes=30)
    third = asyncio.run(service.maybe_browse())
    assert third is not None and third.source == "好源"
    assert fake.calls == ["坏源", "好源", "坏源", "好源", "坏源", "好源"]
    assert service._source_skip_until[bad.url] == clock.now + timedelta(minutes=60)
    assert service.reads_today == 3


def test_reading_skips_seen_titles_and_never_repeats_when_all_are_seen(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    source = _source("书源", "books.example.com")

    class _TwoItems:
        async def fetch(self, source: FeedSource) -> tuple[FeedItem, ...]:
            return (
                FeedItem(title="同一篇旧闻", summary="摘要一"),
                FeedItem(title="第二篇新文章", summary="摘要二"),
            )

    config = _config(source, cooldown_minutes=30, max_reads_per_day=3)
    service = WebReadingService(
        built.state,
        config,
        clock=clock,
        rng=_ZeroCursor(0),
        fetcher=_TwoItems(),
    )
    first = asyncio.run(service.maybe_browse())
    assert first is not None and first.title == "同一篇旧闻"

    clock.now += timedelta(minutes=30)
    second = asyncio.run(service.maybe_browse())
    assert second is not None and second.title == "第二篇新文章"

    clock.now += timedelta(minutes=30)
    assert asyncio.run(service.maybe_browse()) is None
    assert service.reads_today == 3
    web_reads = [
        entry.metadata["title"]
        for entry in built.state.recent_history(20)
        if entry.kind == "web_read"
    ]
    assert web_reads == ["第二篇新文章", "同一篇旧闻"]
    failed = next(
        entry for entry in built.state.recent_history(20) if entry.kind == "web_read_failed"
    )
    assert failed.metadata["reason"] == "no_unseen_items"
    assert failed.metadata["attempted_sources"] == ["书源"]


def test_seen_source_fails_over_to_fresh_source_after_restart(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    stale, fresh = _source("旧源", "old.example.com"), _source("新源", "new.example.com")

    class _BySource:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def fetch(self, source: FeedSource) -> tuple[FeedItem, ...]:
            self.calls.append(source.name)
            if source.name == "旧源":
                return (FeedItem(title="已经看过的文章", summary="旧摘要"),)
            return (
                FeedItem(title="全新文章", summary="新摘要"),
                FeedItem(title="另一篇新文章", summary="另一段摘要"),
            )

    fetcher = _BySource()
    first_service = WebReadingService(
        built.state,
        _config(stale, cooldown_minutes=30, max_reads_per_day=2),
        clock=clock,
        rng=_ZeroCursor(0),
        fetcher=fetcher,
    )
    first = asyncio.run(first_service.maybe_browse())
    assert first is not None and first.title == "已经看过的文章"

    clock.now += timedelta(minutes=30)
    restarted = WebReadingService(
        built.state,
        _config(stale, fresh, cooldown_minutes=30, max_reads_per_day=3),
        clock=clock,
        rng=_ZeroCursor(0),
        fetcher=fetcher,
    )
    second = asyncio.run(restarted.maybe_browse())
    assert second is not None and second.source == "新源"
    assert second.title in {"全新文章", "另一篇新文章"}
    assert fetcher.calls == ["旧源", "旧源", "新源"]
    event = next(entry for entry in built.state.recent_history(20) if entry.kind == "web_read")
    assert event.metadata["fresh_item_count"] == 2
    assert event.metadata["stale_sources"] == ["旧源"]


def test_reading_tries_up_to_four_sources_before_giving_up(tmp_path: Path) -> None:
    clock = FakeClock()
    built = boot_engine(tmp_path, clock, with_autonomy=False)
    bad1, bad2, bad3 = (
        _source("坏一", "bad1.example.com"),
        _source("坏二", "bad2.example.com"),
        _source("坏三", "bad3.example.com"),
    )
    good = _source("好源", "good.example.com")
    config = _config(bad1, bad2, bad3, good, cooldown_minutes=30, max_reads_per_day=1)
    fake = _FlakyBySourceFeedClient({"坏一", "坏二", "坏三"})
    service = WebReadingService(
        built.state, config, clock=clock, rng=_ZeroCursor(0), fetcher=fake
    )
    reading = asyncio.run(service.maybe_browse())
    assert reading is not None and reading.source == "好源"
    assert fake.calls == ["坏一", "坏二", "坏三", "好源"]
    event = next(entry for entry in built.state.recent_history(20) if entry.kind == "web_read")
    assert event.metadata["failed_sources"] == ["坏一", "坏二", "坏三"]


def test_scheduler_runs_reading_and_search_without_forcing_or_overlap() -> None:
    class _FakeWeb:
        enabled = True

        def __init__(self) -> None:
            self.calls = 0

        def due(self) -> bool:
            return self.calls == 0

        async def maybe_browse(self) -> WebReading:
            self.calls += 1
            await asyncio.sleep(0)
            return WebReading("测试源", "一条标题", "摘要", 1, FakeClock()())

    class _FakeSearch:
        enabled = True

        def __init__(self) -> None:
            self.calls = 0

        def due(self) -> bool:
            return self.calls == 0

        async def maybe_search(self) -> SearchReading:
            self.calls += 1
            await asyncio.sleep(0)
            return SearchReading(
                "人工智能",
                "人工智能",
                "{topic}",
                (FeedItem("一条搜索结果", "一段摘要"),),
                FakeClock()(),
            )

    async def scenario() -> None:
        reading = _FakeWeb()
        search = _FakeSearch()
        spoken: list[tuple[str, bool]] = []
        refreshes: list[int] = []

        def speak(text: str, *, force: bool = False, seconds: float = 4.6) -> bool:
            spoken.append((text, force))
            return True

        scheduler = WebAutonomyScheduler(
            reading=reading,
            search=search,
            is_active=lambda: True,
            speak=speak,
            refresh=lambda: refreshes.append(1),
        )
        scheduler.tick()
        assert len(scheduler.reading_tasks) == 1
        assert len(scheduler.search_tasks) == 1
        scheduler.tick()  # 同一类任务在跑时不重复安排。
        assert len(scheduler.reading_tasks) == 1 and len(scheduler.search_tasks) == 1
        await asyncio.sleep(0.01)
        for _ in range(3):
            await asyncio.sleep(0)
        assert scheduler.reading_tasks == frozenset()
        assert scheduler.search_tasks == frozenset()
        assert reading.calls == 1 and search.calls == 1
        assert spoken[0] == ("刚刚自己上网看到：一条标题", False)
        assert "刚刚自己查了「人工智能」" in spoken[1][0]
        assert all(force is False for _text, force in spoken)
        assert refreshes == [1, 1]
        scheduler.tick()
        assert scheduler.reading_tasks == frozenset()
        await scheduler.shutdown()

    asyncio.run(scenario())
