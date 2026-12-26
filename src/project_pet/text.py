"""文本裁剪的唯一实现。

提示词、观察窗摘要和自我连续性都用同一套规则：折叠空白、超长时加省略号。
以前 ``cognition/service.py`` 与 ``application/self_model.py`` 各写了一份，
两处对空白和省略号的处理容易慢慢漂移，所以统一收在这里。
"""

from __future__ import annotations


def clip_text(text: str, maximum: int) -> str:
    """按字符裁剪并加省略号，用于有界提示词与界面摘要。"""

    if not isinstance(text, str):
        raise TypeError("text 必须是字符串")
    if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum <= 0:
        raise ValueError("maximum 必须是正整数")
    cleaned = " ".join(text.split())
    if len(cleaned) <= maximum:
        return cleaned
    return cleaned[: max(1, maximum - 1)] + "…"
