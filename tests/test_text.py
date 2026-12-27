"""共享文本规则：折叠、大小写、裁剪与关键词边界。"""

from __future__ import annotations

import pytest

from project_pet.text import clean_text, clip_text, contains_keyword, fold_text, trim_text


def test_clean_and_fold_collapse_whitespace_and_ignore_case() -> None:
    assert clean_text("  今天\n 有一点\t累  ") == "今天 有一点 累"
    assert clean_text(None) == ""
    assert clean_text(42) == ""
    assert fold_text("  AI  模型 ") == "ai 模型"
    assert fold_text(["不是字符串"]) == ""


def test_trim_text_preserves_newlines_and_caps_length() -> None:
    assert trim_text("第一行\n第二行", 20) == "第一行\n第二行"
    assert trim_text("一二三 四五六", 5) == "一二三…"
    assert trim_text("abc", 3) == "abc"


def test_clip_text_collapses_whitespace_and_rejects_bad_input() -> None:
    assert clip_text("  今天\n 有一点\t累  ", 20) == "今天 有一点 累"
    assert clip_text("一二三四五六", 4) == "一二三…"
    with pytest.raises(TypeError):
        clip_text(None, 4)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        clip_text("abc", 0)
    with pytest.raises(ValueError):
        clip_text("abc", True)


def test_contains_keyword_uses_ascii_word_boundaries_and_chinese_substrings() -> None:
    assert contains_keyword("用 python 写代码", "python")
    assert not contains_keyword("pythonist", "python")
    assert contains_keyword("在聊人工智能", "人工智能")
    assert not contains_keyword("普通文本", "人工智能")
    assert not contains_keyword("a+b", "a.b")
