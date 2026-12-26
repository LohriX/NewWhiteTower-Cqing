"""固定模板的只读搜索：唯一内置端点是必应中文 RSS 搜索。

边界与订阅源一致：只发 HTTPS GET，不跟随重定向，不带 Cookie/凭据，只解析 RSS
标题、摘要与内存链接。模型不能提供网址或查询；查询只能由用户配置的主题套用本地固定模板得到。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlencode

from project_pet.environment.web import (
    FeedFetcher,
    FeedItem,
    FeedSource,
    WebAccessConfig,
    WebFetchError,
)

SEARCH_ENDPOINT = "https://cn.bing.com/search"
SEARCH_SOURCE_NAME = "必应 RSS 搜索"
LOCAL_TEMPLATES: tuple[str, ...] = (
    "{topic}",
    "什么是{topic}",
    "{topic} 最新进展",
    "{topic} 常见问题",
)
CURIOSITY_TEMPLATE = "curiosity"

_HARD_CONFIG_BYTES = 32 * 1024
_HARD_TOPICS = 12
_HARD_TOPIC_CHARS = 24
_HARD_QUERY_CHARS = 60
_MIN_COOLDOWN_MINUTES = 60
_HARD_COOLDOWN_MINUTES = 1440
_HARD_SEARCHES_PER_DAY = 8
_HARD_RESULTS = 5
_MIN_TIMEOUT_SECONDS = 5.0
_HARD_TIMEOUT_SECONDS = 20.0
_MAX_RESPONSE_BYTES = 256 * 1024
_TOPIC_PATTERN = re.compile(r"^[\w +#&.'\-]+$", re.UNICODE)
_TOP_LEVEL_KEYS = frozenset(
    {
        "enabled",
        "topics",
        "cooldown_minutes",
        "max_searches_per_day",
        "max_results",
        "timeout_seconds",
    }
)


class SearchConfigError(ValueError):
    """search.json 不合法；调用方应保持自主搜索关闭。"""


def _bool(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise SearchConfigError(f"{label} 必须是布尔值")
    return value


def _integer(value: object, label: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise SearchConfigError(f"{label} 必须是 {minimum} 到 {maximum} 的整数")
    return value


def _number(value: object, label: str, *, minimum: float, maximum: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or not minimum <= float(value) <= maximum
    ):
        raise SearchConfigError(f"{label} 必须是 {minimum:g} 到 {maximum:g} 的数字")
    return float(value)


def validate_topic(topic: object) -> str:
    """主题只允许短文字，不允许网址、路径、控制字符或首尾空白。"""

    if not isinstance(topic, str) or not 1 <= len(topic) <= _HARD_TOPIC_CHARS:
        raise SearchConfigError(f"搜索主题必须是 1 到 {_HARD_TOPIC_CHARS} 个字符的文字")
    if topic != topic.strip() or not _TOPIC_PATTERN.fullmatch(topic):
        raise SearchConfigError("搜索主题只能是纯文字，不能包含网址、路径或首尾空白")
    return topic


@dataclass(frozen=True)
class SearchConfig:
    """自主搜索的全部边界；默认关闭，没有主题时即使启用也不会请求。"""

    enabled: bool = False
    topics: tuple[str, ...] = ()
    cooldown_minutes: int = 120
    max_searches_per_day: int = 4
    max_results: int = 3
    timeout_seconds: float = 15.0

    def __post_init__(self) -> None:
        _bool(self.enabled, "enabled")
        if not isinstance(self.topics, tuple):
            raise SearchConfigError("topics 必须是文字元组")
        if len(self.topics) > _HARD_TOPICS:
            raise SearchConfigError(f"topics 最多 {_HARD_TOPICS} 个")
        for topic in self.topics:
            validate_topic(topic)
        if len({topic.casefold() for topic in self.topics}) != len(self.topics):
            raise SearchConfigError("topics 不能重复")
        if self.enabled and not self.topics:
            raise SearchConfigError("enabled=true 时至少要配置一个 topics")
        _integer(
            self.cooldown_minutes,
            "cooldown_minutes",
            minimum=_MIN_COOLDOWN_MINUTES,
            maximum=_HARD_COOLDOWN_MINUTES,
        )
        _integer(
            self.max_searches_per_day,
            "max_searches_per_day",
            minimum=1,
            maximum=_HARD_SEARCHES_PER_DAY,
        )
        _integer(self.max_results, "max_results", minimum=1, maximum=_HARD_RESULTS)
        _number(
            self.timeout_seconds,
            "timeout_seconds",
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_HARD_TIMEOUT_SECONDS,
        )


def load_search_config(path: Path | str) -> SearchConfig:
    """读取 search.json；不存在返回关闭默认值，坏配置抛 SearchConfigError。"""

    target = Path(path)
    if not target.exists():
        return SearchConfig()
    try:
        if target.stat().st_size > _HARD_CONFIG_BYTES:
            raise SearchConfigError("search.json 过大（上限 32 KiB）")
        raw = json.loads(target.read_text(encoding="utf-8"))
    except SearchConfigError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SearchConfigError(f"无法读取 search.json：{target.name}") from exc
    if not isinstance(raw, dict):
        raise SearchConfigError("search.json 顶层必须是对象")
    unknown = sorted(set(raw) - _TOP_LEVEL_KEYS)
    if unknown:
        raise SearchConfigError("search.json 包含未知字段：" + ", ".join(unknown))
    defaults = SearchConfig()
    raw_topics = raw.get("topics", [])
    if not isinstance(raw_topics, list):
        raise SearchConfigError("topics 必须是数组")
    if len(raw_topics) > _HARD_TOPICS:
        raise SearchConfigError(f"topics 最多 {_HARD_TOPICS} 个")
    topics: list[str] = []
    for index, item in enumerate(raw_topics):
        if not isinstance(item, str):
            raise SearchConfigError(f"topics[{index}] 必须是文字")
        topics.append(validate_topic(item.strip()))
    enabled = _bool(raw.get("enabled", defaults.enabled), "enabled")
    if enabled and not topics:
        raise SearchConfigError("enabled=true 时至少要配置一个 topics")
    return SearchConfig(
        enabled=enabled,
        topics=tuple(topics),
        cooldown_minutes=_integer(
            raw.get("cooldown_minutes", defaults.cooldown_minutes),
            "cooldown_minutes",
            minimum=_MIN_COOLDOWN_MINUTES,
            maximum=_HARD_COOLDOWN_MINUTES,
        ),
        max_searches_per_day=_integer(
            raw.get("max_searches_per_day", defaults.max_searches_per_day),
            "max_searches_per_day",
            minimum=1,
            maximum=_HARD_SEARCHES_PER_DAY,
        ),
        max_results=_integer(
            raw.get("max_results", defaults.max_results),
            "max_results",
            minimum=1,
            maximum=_HARD_RESULTS,
        ),
        timeout_seconds=_number(
            raw.get("timeout_seconds", defaults.timeout_seconds),
            "timeout_seconds",
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_HARD_TIMEOUT_SECONDS,
        ),
    )


@dataclass(frozen=True)
class SearchQuery:
    """一个由本地模板生成的搜索词；不代表可以自由访问任意网址。"""

    topic: str
    template: str
    text: str

    def __post_init__(self) -> None:
        validate_topic(self.topic)
        if self.template == CURIOSITY_TEMPLATE:
            _validate_curiosity_text(self.text)
            return
        if self.template not in LOCAL_TEMPLATES:
            raise SearchConfigError("搜索模板必须是内置本地模板")
        if not isinstance(self.text, str) or self.text != self.template.format(topic=self.topic):
            raise SearchConfigError("搜索词必须由主题套用本地模板得到")
        if not 1 <= len(self.text) <= _HARD_QUERY_CHARS:
            raise SearchConfigError(f"搜索词不能超过 {_HARD_QUERY_CHARS} 个字符")


def make_search_query(topic: str, template_index: int = 0) -> SearchQuery:
    checked = validate_topic(topic)
    template = LOCAL_TEMPLATES[template_index % len(LOCAL_TEMPLATES)]
    return SearchQuery(topic=checked, template=template, text=template.format(topic=checked))


def _validate_curiosity_text(text: object) -> str:
    """自己的问题只能作为纯文字查询，不能夹带网址、路径或控制字符。"""

    if (
        not isinstance(text, str)
        or not 4 <= len(text) <= _HARD_QUERY_CHARS
        or text != text.strip()
        or any(ord(character) < 32 for character in text)
    ):
        raise SearchConfigError("好奇问题必须是 4 到 60 个字符的单行文字")
    lowered = text.casefold()
    if any(token in lowered for token in ("http://", "https://", "www.", "<", ">")):
        raise SearchConfigError("好奇问题不能包含网址或标记")
    return text


def make_curiosity_query(question: str, topic: str) -> SearchQuery:
    """把宠物自己的问题变成固定必应 RSS 端点的安全查询。"""

    checked_topic = validate_topic(topic)
    checked_question = _validate_curiosity_text(question)
    return SearchQuery(
        topic=checked_topic,
        template=CURIOSITY_TEMPLATE,
        text=checked_question,
    )


def build_search_url(query: str) -> str:
    """只生成必应中文 RSS 搜索地址，不接收主机名、端口或路径。"""

    if (
        not isinstance(query, str)
        or not query.strip()
        or query != query.strip()
        or len(query) > _HARD_QUERY_CHARS
        or any(ord(character) < 32 for character in query)
    ):
        raise SearchConfigError("搜索词必须是 1 到 60 个字符的单行文字")
    query_string = urlencode({"format": "rss", "q": query}, quote_via=quote)
    return f"{SEARCH_ENDPOINT}?{query_string}"


class SearchFetcher:
    """固定端点抓取器；只返回清洗后的 RSS 条目，不返回原始 HTML/XML。"""

    def __init__(
        self,
        config: SearchConfig,
        *,
        transport=None,
        resolver=None,
    ) -> None:
        if not isinstance(config, SearchConfig):
            raise TypeError("config 必须是 SearchConfig")
        self._config = config
        self._transport = transport
        self._resolver = resolver

    async def search(self, query: SearchQuery) -> tuple[FeedItem, ...]:
        if not isinstance(query, SearchQuery):
            raise TypeError("query 必须是本地生成的 SearchQuery")
        url = build_search_url(query.text)
        source = FeedSource(SEARCH_SOURCE_NAME, url)
        web_config = WebAccessConfig(
            enabled=True,
            sources=(source,),
            cooldown_minutes=60,
            max_reads_per_day=1,
            max_items=self._config.max_results,
            timeout_seconds=self._config.timeout_seconds,
            max_bytes=_MAX_RESPONSE_BYTES,
        )
        try:
            return await FeedFetcher(
                web_config,
                transport=self._transport,
                resolver=self._resolver,
            ).fetch(source)
        except WebFetchError as exc:
            raise WebFetchError(str(exc).replace("订阅源", "搜索服务"), code=exc.code) from exc
