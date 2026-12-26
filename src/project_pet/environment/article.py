"""安全、只读的正文抓取器：只打开通过公网校验的 HTTPS 链接，不执行网页内容。

边界与订阅抓取一致：拒绝本机/内网地址、跳转、凭据、非默认端口、非 HTML 正文和
超大响应；不携带 Cookie 或 Authorization，不运行脚本。返回值只有清洗后的纯文本。
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Protocol

import httpx

from project_pet.environment.web import (
    WebConfigError,
    WebFetchError,
    ensure_public_source,
    validate_source_url,
)

DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_BYTES = 512 * 1024
DEFAULT_MAX_CHARS = 4000
MIN_ARTICLE_CHARS = 80

_ALLOWED_MEDIA_TYPES = frozenset({"text/html", "application/xhtml+xml", "text/plain"})
_USER_AGENT = "ProjectPet/0.31 (read-only article reader; no redirects; no cookies; no scripts)"
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_SKIP_TAGS = frozenset(
    {
        "head",
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "canvas",
        "iframe",
        "object",
        "embed",
        "nav",
        "header",
        "footer",
        "aside",
        "form",
        "button",
        "select",
        "option",
        "textarea",
        "dialog",
        "menu",
    }
)
_FOCUS_TAGS = frozenset({"article", "main"})
_BLOCK_TAGS = frozenset(
    {"p", "li", "blockquote", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "figcaption"}
)
_CONTAINER_TAGS = frozenset({"div", "section", "tr"})
_NOISE_HINTS = (
    "sidebar",
    "footer",
    "header",
    "nav",
    "menu",
    "comment",
    "share",
    "social",
    "related",
    "recommend",
    "promo",
    "advert",
    "sponsor",
    "cookie",
    "consent",
    "banner",
    "breadcrumb",
    "pagination",
    "popup",
    "modal",
    "newsletter",
    "subscribe",
    "login",
    "signup",
    "toolbar",
)
_BOILERPLATE_PREFIXES = (
    "广告",
    "赞助",
    "相关阅读",
    "推荐阅读",
    "分享到",
    "分享至",
    "上一篇",
    "下一篇",
    "返回顶部",
    "版权所有",
    "advertisement",
    "sponsored",
    "all rights reserved",
    "subscribe",
    "sign in",
    "log in",
)


class ArticleClient(Protocol):
    async def fetch(self, url: str) -> ArticlePage: ...


@dataclass(frozen=True)
class ArticleFetchConfig:
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_bytes: int = DEFAULT_MAX_BYTES
    max_chars: int = DEFAULT_MAX_CHARS

    def __post_init__(self) -> None:
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not 2.0 <= float(self.timeout_seconds) <= 30.0
        ):
            raise ValueError("正文抓取超时必须在 2 到 30 秒之间")
        if (
            isinstance(self.max_bytes, bool)
            or not isinstance(self.max_bytes, int)
            or not 16 * 1024 <= self.max_bytes <= 1024 * 1024
        ):
            raise ValueError("正文响应上限必须在 16 KiB 到 1 MiB 之间")
        if (
            isinstance(self.max_chars, bool)
            or not isinstance(self.max_chars, int)
            or not 300 <= self.max_chars <= 6000
        ):
            raise ValueError("正文摘录长度必须在 300 到 6000 字之间")


@dataclass(frozen=True)
class ArticlePage:
    """一次正文阅读结果；url 只在内存里用于抓取，不进入日志或界面。"""

    host: str
    text: str
    char_count: int
    truncated: bool = False


def validate_article_link(url: object) -> str:
    """点开前先检查链接；任何不符合安全规则的地址都抛出 unsafe_link。"""

    if not isinstance(url, str) or not url.strip():
        raise WebFetchError("正文链接为空", code="unsafe_link")
    try:
        return validate_source_url(url)
    except WebConfigError as exc:
        raise WebFetchError(f"正文链接未通过安全检查：{exc}", code="unsafe_link") from exc


async def ensure_safe_article_link(
    url: object, *, resolver: object | None = None, timeout_seconds: float = 4.0
) -> str:
    host = validate_article_link(url)
    try:
        await ensure_public_source(
            str(url), resolver=resolver, timeout_seconds=min(4.0, timeout_seconds)  # type: ignore[arg-type]
        )
    except WebFetchError as exc:
        if "非公网" in str(exc):
            raise WebFetchError("正文链接解析到本机或内网地址，已拒绝打开", code="unsafe_link") from exc
        raise WebFetchError(f"正文链接无法安全解析：{exc}", code=exc.code) from exc
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not ipaddress.ip_address(host).is_global:
            raise WebFetchError("正文链接指向非公网地址，已拒绝打开", code="unsafe_link")
    return host


def _clean_line(text: str) -> str:
    return " ".join(_CONTROL_CHARS.sub(" ", text).split())


def _decode_body(payload: bytes, charset: str | None) -> str:
    encodings: list[str] = []
    if charset:
        encodings.append(charset)
    encodings.extend(("utf-8-sig", "gb18030"))
    for encoding in encodings:
        try:
            return payload.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")


class _ArticleTextExtractor(HTMLParser):
    _VOID_TAGS = frozenset(
        {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._hidden_stack: list[str] = []
        self._focus_depth = 0
        self._current: list[str] = []
        self._all_blocks: list[str] = []
        self._focus_blocks: list[str] = []

    def _suppressed(self) -> bool:
        return self._skip_depth > 0 or bool(self._hidden_stack)

    @staticmethod
    def _noise(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        values = {name.lower(): (value or "") for name, value in attrs}
        if "hidden" in values:
            return True
        if values.get("aria-hidden", "").strip().lower() == "true":
            return True
        style = values.get("style", "").replace(" ", "").lower()
        if "display:none" in style or "visibility:hidden" in style:
            return True
        if tag in {"html", "body", "main", "article"}:
            return False
        role = values.get("role", "").strip().lower()
        if role in {"navigation", "banner", "contentinfo", "complementary", "dialog"}:
            return True
        marker = f"{values.get('class', '')} {values.get('id', '')}".lower()
        return any(hint in marker for hint in _NOISE_HINTS)

    def _flush(self) -> None:
        text = _clean_line("".join(self._current))
        self._current = []
        if len(text) < 2 or self._suppressed():
            return
        self._all_blocks.append(text)
        if self._focus_depth > 0:
            self._focus_blocks.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._suppressed():
            return
        if self._noise(name, attrs):
            if name not in self._VOID_TAGS:
                self._hidden_stack.append(name)
            return
        if name in _FOCUS_TAGS:
            self._flush()
            self._focus_depth += 1
            return
        if name == "br":
            self._current.append(" ")
        elif name in _BLOCK_TAGS:
            self._flush()
        elif name in _CONTAINER_TAGS:
            self._flush()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "br" and not self._suppressed():
            self._current.append(" ")

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in _SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if self._hidden_stack:
            if self._hidden_stack and name == self._hidden_stack[-1]:
                self._hidden_stack.pop()
            return
        if name in _FOCUS_TAGS:
            self._flush()
            if self._focus_depth > 0:
                self._focus_depth -= 1
        elif name in _BLOCK_TAGS or name in _CONTAINER_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self._suppressed():
            self._current.append(data)

    def text(self, *, max_chars: int, min_chars: int = MIN_ARTICLE_CHARS) -> tuple[str, bool]:
        self._flush()
        focus_chars = sum(len(block) for block in self._focus_blocks)
        use_focus = focus_chars >= min_chars
        blocks = self._focus_blocks if use_focus else self._all_blocks
        min_line = 2 if use_focus else 10
        lines: list[str] = []
        seen: set[str] = set()
        for raw in blocks:
            line = _clean_line(raw)
            lowered = line.lower()
            if (
                len(line) < min_line
                or line in seen
                or any(lowered.startswith(prefix) for prefix in _BOILERPLATE_PREFIXES)
            ):
                continue
            seen.add(line)
            lines.append(line)
        text = "\n".join(lines)
        if len(text) > max_chars:
            return text[: max_chars - 1].rstrip() + "…", True
        return text, False


def extract_article_text(
    raw: bytes | str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    is_plain_text: bool = False,
) -> tuple[str, bool]:
    """从 HTML 或纯文本响应里抽取可读正文；返回（正文，是否被截断）。"""

    if isinstance(raw, bytes):
        source = _decode_body(raw, None)
    else:
        source = raw
    if is_plain_text:
        lines = [_clean_line(line) for line in source.splitlines()]
        text = "\n".join(line for line in lines if line)
    else:
        parser = _ArticleTextExtractor()
        try:
            parser.feed(source)
            parser.close()
        except Exception:
            # 畸形 HTML 仍只保留文本，不保留任何标签、脚本或属性。
            plain = re.sub(
                r"(?is)<(script|style|noscript|template|svg)\b[^>]*>.*?</\1\s*>",
                "\n",
                source,
            )
            plain = re.sub(r"<[^>]*>", "\n", plain)
            return extract_article_text(plain, max_chars=max_chars, is_plain_text=True)
        return parser.text(max_chars=max_chars)
    if len(text) > max_chars:
        return text[: max_chars - 1].rstrip() + "…", True
    return text, False


class ArticleFetcher:
    """抓取单篇正文；每次请求都先做链接与公网解析检查，重定向一律拒绝。"""

    def __init__(
        self,
        config: ArticleFetchConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: object | None = None,
    ) -> None:
        self._config = config or ArticleFetchConfig()
        self._transport = transport
        self._resolver = resolver

    async def fetch(self, url: str) -> ArticlePage:
        total_seconds = float(self._config.timeout_seconds)
        host = await ensure_safe_article_link(
            url, resolver=self._resolver, timeout_seconds=min(4.0, total_seconds)
        )
        headers = {
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8",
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
                    async with client.stream("GET", url) as response:
                        if 300 <= response.status_code < 400:
                            raise WebFetchError("正文链接发生跳转，已拒绝跟随", code="redirect_blocked")
                        if response.status_code != 200:
                            raise WebFetchError(
                                f"正文页面返回 HTTP {response.status_code}", code="http_error"
                            )
                        content_type = response.headers.get("content-type", "")
                        media_type = content_type.split(";", 1)[0].strip().lower()
                        if media_type not in _ALLOWED_MEDIA_TYPES:
                            raise WebFetchError("正文页面不是 HTML 或纯文本", code="not_html")
                        declared = response.headers.get("content-length")
                        if declared is not None:
                            try:
                                if int(declared) > self._config.max_bytes:
                                    raise WebFetchError("正文页面超过大小上限", code="too_large")
                            except ValueError:
                                pass
                        buffer = bytearray()
                        async for chunk in response.aiter_bytes():
                            buffer.extend(chunk)
                            if len(buffer) > self._config.max_bytes:
                                raise WebFetchError("正文页面超过大小上限", code="too_large")
        except asyncio.CancelledError:
            raise
        except WebFetchError:
            raise
        except httpx.ConnectTimeout as exc:
            raise WebFetchError("打开正文页面超时", code="connect_timeout") from exc
        except httpx.ReadTimeout as exc:
            raise WebFetchError("读取正文页面超时", code="read_timeout") from exc
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise WebFetchError("打开正文页面超时", code="timeout") from exc
        except httpx.HTTPError as exc:
            raise WebFetchError("正文页面网络请求失败", code="network_error") from exc

        charset_match = re.search(r"charset\s*=\s*[\"']?([A-Za-z0-9._-]+)", content_type, re.I)
        text_source = _decode_body(bytes(buffer), charset_match.group(1) if charset_match else None)
        text, truncated = extract_article_text(
            text_source,
            max_chars=self._config.max_chars,
            is_plain_text=media_type == "text/plain",
        )
        if len(text.strip()) < MIN_ARTICLE_CHARS:
            raise WebFetchError("页面里没有足够的可读正文", code="empty_content")
        return ArticlePage(
            host=host,
            text=text,
            char_count=len(text),
            truncated=truncated,
        )
