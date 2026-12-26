"""最小权限的只读订阅源访问：配置、公网校验、抓取与 RSS/Atom 纯文本解析。

这里不是通用浏览器，也不提供任意 URL 抓取工具：

* 只有用户显式写入 ``web.json`` 的 HTTPS 源会被访问，模型与网页都不能指定新地址；
* 不跟随重定向、不带 Cookie/Authorization、不读取本机文件或浏览器资料；
* 连接前解析并拒绝回环、内网、链路本地等非公网地址；
* 只接受 RSS/Atom XML，限制响应字节数与超时，拒绝 DTD/实体声明；
* 订阅抓取只提取标题、摘要与内存链接；链接交给正文抓取器先校验再打开，
  网页文本始终只作为不可信资料。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import re
import socket
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import httpx

_HARD_CONFIG_BYTES = 64 * 1024
_HARD_SOURCES = 8
_HARD_READS_PER_DAY = 24
_MIN_COOLDOWN_MINUTES = 30
_HARD_COOLDOWN_MINUTES = 1440
_HARD_ITEMS = 10
_HARD_TIMEOUT_SECONDS = 30.0
_MIN_TIMEOUT_SECONDS = 2.0
_MIN_RESPONSE_BYTES = 16 * 1024
_HARD_RESPONSE_BYTES = 1024 * 1024
_HARD_TITLE_CHARS = 120
_HARD_SUMMARY_CHARS = 240
_MAX_URL_CHARS = 2048
_MAX_SOURCE_NAME_CHARS = 30

_ALLOWED_CONTENT_TYPES = frozenset(
    {
        "application/rss+xml",
        "application/atom+xml",
        "application/xml",
        "text/xml",
    }
)
_FORBIDDEN_XML = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")
_USER_AGENT = "ProjectPet/0.31 (read-only feed reader; no redirects; no cookies)"
_ACCEPT = "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9"


class WebConfigError(ValueError):
    """web.json 不合法；调用方应保持联网能力关闭。"""


class WebFetchError(Exception):
    """一次受控抓取失败；消息可安全展示，不含响应正文或凭据。"""

    def __init__(self, message: str, *, code: str = "fetch_failed") -> None:
        super().__init__(message)
        self.code = code


def _bool(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise WebConfigError(f"{label} 必须是布尔值")
    return value


def _bounded_int(
    value: object, label: str, *, minimum: int, maximum: int
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise WebConfigError(f"{label} 必须是 {minimum} 到 {maximum} 的整数")
    return value


def _bounded_number(
    value: object, label: str, *, minimum: float, maximum: float
) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or not minimum <= float(value) <= maximum
    ):
        raise WebConfigError(f"{label} 必须是 {minimum:g} 到 {maximum:g} 的有限数字")
    return float(value)


def _host_is_blocked_name(host: str) -> bool:
    return (
        host == "localhost"
        or host.endswith(_BLOCKED_SUFFIXES)
        or "." not in host
    )


def _public_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    return ip.is_global and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_source_url(url: str) -> str:
    """校验一个源地址并返回规范化主机名；不访问网络。"""

    if not isinstance(url, str) or not url or len(url) > _MAX_URL_CHARS:
        raise WebConfigError("sources.url 必须是长度不超过 2048 的 HTTPS 地址")
    if any(
        character.isspace() or ord(character) < 32 or character == "\\"
        for character in url
    ):
        raise WebConfigError("sources.url 不能包含空白或控制字符")
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise WebConfigError("sources.url 不是合法地址") from exc
    if parsed.scheme.lower() != "https":
        raise WebConfigError("sources.url 只允许 https")
    if parsed.username is not None or parsed.password is not None:
        raise WebConfigError("sources.url 不能包含用户名或密码")
    try:
        port = parsed.port
    except ValueError as exc:
        raise WebConfigError("sources.url 端口不合法") from exc
    if port not in (None, 443):
        raise WebConfigError("sources.url 只允许默认 HTTPS 端口 443")
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host or not host.isascii():
        raise WebConfigError("sources.url 必须包含 ASCII 域名")
    if _host_is_blocked_name(host):
        raise WebConfigError("sources.url 不能指向本机或内网主机名")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not _public_ip(str(ip)):
            raise WebConfigError("sources.url 不能指向非公网 IP")
    if len(host) > 253 or any(not _HOST_LABEL.fullmatch(part) for part in host.split(".")):
        raise WebConfigError("sources.url 域名格式不合法")
    return host


@dataclass(frozen=True)
class FeedSource:
    """用户配置的一个只读订阅源；name 仅用于显示和审计。"""

    name: str
    url: str

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise WebConfigError("sources.name 不能为空")
        if len(self.name) > _MAX_SOURCE_NAME_CHARS or _CONTROL_CHARS.search(self.name):
            raise WebConfigError("sources.name 过长或包含控制字符")
        if self.name != self.name.strip():
            raise WebConfigError("sources.name 首尾不能有空白")
        validate_source_url(self.url)

    @property
    def host(self) -> str:
        return (urlsplit(self.url).hostname or "").lower()


@dataclass(frozen=True)
class WebAccessConfig:
    """联网权限的完整边界；默认关闭，没有源时即使启用也不会发请求。"""

    enabled: bool = False
    sources: tuple[FeedSource, ...] = ()
    cooldown_minutes: int = 30
    max_reads_per_day: int = 16
    max_items: int = 5
    timeout_seconds: float = 20.0
    max_bytes: int = 384 * 1024

    def __post_init__(self) -> None:
        _bool(self.enabled, "enabled")
        if not isinstance(self.sources, tuple) or any(
            not isinstance(source, FeedSource) for source in self.sources
        ):
            raise WebConfigError("sources 必须是 FeedSource 元组")
        if len(self.sources) > _HARD_SOURCES:
            raise WebConfigError(f"sources 最多 {_HARD_SOURCES} 个")
        names = [source.name.casefold() for source in self.sources]
        if len(names) != len(set(names)):
            raise WebConfigError("sources.name 不能重复")
        urls = [source.url for source in self.sources]
        if len(urls) != len(set(urls)):
            raise WebConfigError("sources.url 不能重复")
        if self.enabled and not self.sources:
            raise WebConfigError("enabled=true 时至少要配置一个 sources")
        _bounded_int(
            self.cooldown_minutes,
            "cooldown_minutes",
            minimum=_MIN_COOLDOWN_MINUTES,
            maximum=_HARD_COOLDOWN_MINUTES,
        )
        _bounded_int(
            self.max_reads_per_day,
            "max_reads_per_day",
            minimum=1,
            maximum=_HARD_READS_PER_DAY,
        )
        _bounded_int(self.max_items, "max_items", minimum=1, maximum=_HARD_ITEMS)
        _bounded_number(
            self.timeout_seconds,
            "timeout_seconds",
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_HARD_TIMEOUT_SECONDS,
        )
        _bounded_int(
            self.max_bytes,
            "max_bytes",
            minimum=_MIN_RESPONSE_BYTES,
            maximum=_HARD_RESPONSE_BYTES,
        )

    @property
    def active_sources(self) -> tuple[FeedSource, ...]:
        return self.sources if self.enabled else ()


_TOP_LEVEL_KEYS = frozenset(
    {
        "enabled",
        "sources",
        "cooldown_minutes",
        "max_reads_per_day",
        "max_items",
        "timeout_seconds",
        "max_bytes",
    }
)
_SOURCE_KEYS = frozenset({"name", "url"})


def load_web_config(path: Path | str) -> WebAccessConfig:
    """读取 web.json；文件不存在时返回关闭的默认配置，坏配置抛 WebConfigError。"""

    target = Path(path)
    if not target.exists():
        return WebAccessConfig()
    try:
        if target.stat().st_size > _HARD_CONFIG_BYTES:
            raise WebConfigError("web.json 过大（上限 64 KiB）")
        raw = json.loads(target.read_text(encoding="utf-8"))
    except WebConfigError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WebConfigError(f"无法读取 web.json：{target.name}") from exc
    if not isinstance(raw, dict):
        raise WebConfigError("web.json 顶层必须是对象")
    unknown = sorted(set(raw) - _TOP_LEVEL_KEYS)
    if unknown:
        raise WebConfigError("web.json 包含未知字段：" + ", ".join(unknown))

    defaults = WebAccessConfig()
    raw_sources = raw.get("sources", [])
    if not isinstance(raw_sources, list):
        raise WebConfigError("sources 必须是数组")
    if len(raw_sources) > _HARD_SOURCES:
        raise WebConfigError(f"sources 最多 {_HARD_SOURCES} 个")
    sources: list[FeedSource] = []
    for index, entry in enumerate(raw_sources):
        if not isinstance(entry, Mapping):
            raise WebConfigError(f"sources[{index}] 必须是对象")
        extra = sorted(set(entry) - _SOURCE_KEYS)
        if extra:
            raise WebConfigError(
                f"sources[{index}] 包含未知字段：" + ", ".join(extra)
            )
        if "name" not in entry or "url" not in entry:
            raise WebConfigError(f"sources[{index}] 必须同时提供 name 和 url")
        sources.append(FeedSource(name=entry["name"], url=entry["url"]))

    enabled = _bool(raw.get("enabled", defaults.enabled), "enabled")
    if enabled and not sources:
        raise WebConfigError("enabled=true 时至少要配置一个 sources")
    return WebAccessConfig(
        enabled=enabled,
        sources=tuple(sources),
        cooldown_minutes=_bounded_int(
            raw.get("cooldown_minutes", defaults.cooldown_minutes),
            "cooldown_minutes",
            minimum=_MIN_COOLDOWN_MINUTES,
            maximum=_HARD_COOLDOWN_MINUTES,
        ),
        max_reads_per_day=_bounded_int(
            raw.get("max_reads_per_day", defaults.max_reads_per_day),
            "max_reads_per_day",
            minimum=1,
            maximum=_HARD_READS_PER_DAY,
        ),
        max_items=_bounded_int(
            raw.get("max_items", defaults.max_items),
            "max_items",
            minimum=1,
            maximum=_HARD_ITEMS,
        ),
        timeout_seconds=_bounded_number(
            raw.get("timeout_seconds", defaults.timeout_seconds),
            "timeout_seconds",
            minimum=_MIN_TIMEOUT_SECONDS,
            maximum=_HARD_TIMEOUT_SECONDS,
        ),
        max_bytes=_bounded_int(
            raw.get("max_bytes", defaults.max_bytes),
            "max_bytes",
            minimum=_MIN_RESPONSE_BYTES,
            maximum=_HARD_RESPONSE_BYTES,
        ),
    )


@dataclass(frozen=True)
class FeedItem:
    """一条只读订阅条目；链接只在内存里保留，点开前必须另行校验。"""

    title: str
    summary: str
    link: str = ""


class _TextExtractor(HTMLParser):
    """把摘要里的 HTML 压成纯文本；不保留标签、属性、脚本或样式。"""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._SKIP_TAGS:
            self._skip_depth += 1
        elif tag.lower() in {"br", "p", "div", "li", "h1", "h2", "h3", "h4"}:
            self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag.lower() in {"p", "div", "li", "h1", "h2", "h3", "h4"}:
            self._parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    def text(self) -> str:
        return "".join(self._parts)


def _strip_html(value: str) -> str:
    if not value:
        return ""
    parser = _TextExtractor()
    try:
        parser.feed(value[:_HARD_SUMMARY_CHARS * 16])
        parser.close()
    except Exception:
        # HTMLParser 对畸形输入也可能抛错；退回粗暴去标签，仍不保留任何可执行内容。
        return re.sub(r"<[^>]*>", " ", value)
    return parser.text()


def _clean_text(value: str, limit: int) -> str:
    cleaned = _CONTROL_CHARS.sub(" ", value)
    cleaned = " ".join(cleaned.split())
    return cleaned[:limit].strip()


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _direct_children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if _local_name(child.tag) == name]


def _first_child_text(element: ET.Element, names: Sequence[str]) -> str:
    for child in element:
        if _local_name(child.tag) in names:
            text = "".join(child.itertext())
            if text.strip():
                return text
    return ""


def _first_entry_link(element: ET.Element) -> str:
    """取条目的文章链接；RSS 的 link 在正文里，Atom 的 link 在 href 属性里。"""

    for child in element:
        if _local_name(child.tag) != "link":
            continue
        rel = str(child.attrib.get("rel", "alternate") or "alternate").strip().lower()
        if rel in {"self", "enclosure", "replies"}:
            continue
        href = child.attrib.get("href", "").strip()
        if href:
            return _clean_text(href, _MAX_URL_CHARS)
        text = _clean_text("".join(child.itertext()), _MAX_URL_CHARS)
        if text:
            return text
    return ""


def parse_feed(payload: bytes, *, max_items: int = 5) -> tuple[FeedItem, ...]:
    """解析 RSS 2.0 / RSS 1.0 / Atom，返回清洗后的标题、短摘要与原文链接。"""

    _bounded_int(max_items, "max_items", minimum=1, maximum=_HARD_ITEMS)
    if not isinstance(payload, (bytes, bytearray)) or not payload.strip():
        raise WebFetchError("订阅源响应为空")
    if len(payload) > _HARD_RESPONSE_BYTES:
        raise WebFetchError("订阅源响应超过解析上限")
    if _FORBIDDEN_XML.search(bytes(payload)):
        raise WebFetchError("订阅源包含 DTD 或实体声明，已拒绝")
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise WebFetchError("订阅源不是有效的 XML") from exc
    root_name = _local_name(root.tag)
    if root_name == "feed":
        entries = _direct_children(root, "entry")
    elif root_name == "rss":
        channels = _direct_children(root, "channel")
        entries = _direct_children(channels[0], "item") if channels else []
    elif root_name == "rdf":
        entries = _direct_children(root, "item")
    else:
        raise WebFetchError("只支持 RSS 或 Atom 订阅源")

    items: list[FeedItem] = []
    for entry in entries:
        title = _clean_text(_strip_html(_first_child_text(entry, ("title",))), _HARD_TITLE_CHARS)
        if not title:
            continue
        raw_summary = _first_child_text(
            entry, ("description", "summary", "encoded", "content")
        )
        summary = _clean_text(_strip_html(raw_summary), _HARD_SUMMARY_CHARS)
        items.append(FeedItem(title=title, summary=summary, link=_first_entry_link(entry)))
        if len(items) >= max_items:
            break
    if not items:
        raise WebFetchError("订阅源里没有可读的标题")
    return tuple(items)


Resolver = Callable[[str, int], Awaitable[Sequence[str]]]


async def _system_resolver(host: str, port: int) -> tuple[str, ...]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return tuple(str(info[4][0]) for info in infos)


async def ensure_public_source(
    url: str, *, resolver: Resolver | None = None, timeout_seconds: float = 4.0
) -> str:
    """校验 URL 并确认解析出的全部地址都是公网地址，返回主机名。"""

    try:
        host = validate_source_url(url)
    except WebConfigError as exc:
        raise WebFetchError(str(exc)) from exc
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return host  # 字面量 IP 已在 validate_source_url 里确认是公网地址。
    resolve = resolver or _system_resolver
    try:
        async with asyncio.timeout(timeout_seconds):
            addresses = tuple(await resolve(host, 443))
    except TimeoutError as exc:
        raise WebFetchError("无法解析订阅源域名", code="dns_timeout") from exc
    except OSError as exc:
        raise WebFetchError("无法解析订阅源域名", code="dns_failed") from exc
    if not addresses or any(not _public_ip(address) for address in addresses):
        raise WebFetchError("订阅源解析到了非公网地址，已拒绝连接")
    return host


class FeedFetcher:
    """单次受控 GET；不保存 Cookie，不跟随重定向，不提供任意响应正文给调用者。"""

    def __init__(
        self,
        config: WebAccessConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
    ) -> None:
        self._config = config
        self._transport = transport
        self._resolver = resolver

    async def fetch(self, source: FeedSource) -> tuple[FeedItem, ...]:
        if not isinstance(source, FeedSource):
            raise TypeError("source 必须是 FeedSource")
        total_seconds = float(self._config.timeout_seconds)
        # DNS 与建连分别设短上限，避免一个不可达源把整次自主阅读拖满总超时；
        # 外层 asyncio.timeout 仍限制读完整响应，慢响应不能借分项超时无限续命。
        await ensure_public_source(
            source.url,
            resolver=self._resolver,
            timeout_seconds=min(4.0, total_seconds),
        )
        headers = {
            "User-Agent": _USER_AGENT,
            "Accept": _ACCEPT,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        timeout = httpx.Timeout(
            total_seconds,
            connect=min(5.0, total_seconds),
            pool=min(5.0, total_seconds),
        )
        try:
            async with asyncio.timeout(total_seconds):
                async with httpx.AsyncClient(
                    transport=self._transport,
                    timeout=timeout,
                    follow_redirects=False,
                    trust_env=False,
                    headers=headers,
                ) as client:
                    async with client.stream("GET", source.url) as response:
                        if 300 <= response.status_code < 400:
                            raise WebFetchError("订阅源返回重定向，已拒绝跟随")
                        if response.status_code != 200:
                            raise WebFetchError(f"订阅源返回 HTTP {response.status_code}")
                        content_type = (
                            response.headers.get("content-type", "")
                            .split(";", 1)[0]
                            .strip()
                            .lower()
                        )
                        if content_type not in _ALLOWED_CONTENT_TYPES:
                            raise WebFetchError("订阅源不是 RSS/Atom XML 内容类型")
                        declared = response.headers.get("content-length")
                        if declared is not None:
                            try:
                                if int(declared) > self._config.max_bytes:
                                    raise WebFetchError("订阅源响应超过大小上限")
                            except ValueError:
                                pass
                        buffer = bytearray()
                        async for chunk in response.aiter_bytes():
                            buffer.extend(chunk)
                            if len(buffer) > self._config.max_bytes:
                                raise WebFetchError("订阅源响应超过大小上限")
        except httpx.ConnectTimeout as exc:
            raise WebFetchError("订阅源请求超时", code="connect_timeout") from exc
        except httpx.ReadTimeout as exc:
            raise WebFetchError("订阅源请求超时", code="read_timeout") from exc
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise WebFetchError("订阅源请求超时", code="timeout") from exc
        except httpx.HTTPError as exc:
            raise WebFetchError("订阅源网络请求失败", code="network_error") from exc
        return parse_feed(bytes(buffer), max_items=self._config.max_items)
