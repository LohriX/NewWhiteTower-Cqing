"""共享文本规则：清洗、折叠、裁剪与关键词匹配的唯一实现。

提示词、观察窗摘要、自我连续性、模型 JSON 解析与本地兴趣判断都使用同一套规则，
避免各模块对空白、省略号和 ASCII 词边界的处理慢慢漂移。
"""

from __future__ import annotations

import re


def clean_text(value: object) -> str:
    """折叠连续空白；非字符串返回空串。用于清洗模型 JSON 或界面文本。"""

    return " ".join(value.split()) if isinstance(value, str) else ""


def fold_text(value: object) -> str:
    """清洗后忽略大小写，用于去重与比较。"""

    return clean_text(value).casefold()


def trim_text(text: str, maximum: int) -> str:
    """按字符裁剪并加省略号，保留原有换行；供已经清洗过的提示词上下文使用。"""

    if len(text) <= maximum:
        return text
    return text[: max(0, maximum - 1)].rstrip() + "…"


def clip_text(text: str, maximum: int) -> str:
    """折叠空白后按字符裁剪，用于有界提示词与界面摘要。"""

    if not isinstance(text, str):
        raise TypeError("text 必须是字符串")
    if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum <= 0:
        raise ValueError("maximum 必须是正整数")
    cleaned = clean_text(text)
    if len(cleaned) <= maximum:
        return cleaned
    return cleaned[: max(1, maximum - 1)] + "…"


def contains_keyword(text: str, keyword: str) -> bool:
    """中文关键词按子串匹配；ASCII 关键词按字母数字词边界匹配。

    调用方负责预先统一文本与关键词的大小写。
    """

    if keyword.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", text) is not None
    return keyword in text
