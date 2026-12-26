"""生产入口的装配守卫：``bootstrap.run`` 里构造的窗口/运行时参数必须真实存在。

历史教训（0.21.0）：``bootstrap`` 传了 ``pointer_source=`，而 ``PetRuntime`` 的
参数叫 ``pointer_probe``。450 条测试全绿、进程验收也全绿，因为所有测试与验收
脚手架都绕开了 ``bootstrap.run``；结果用户双击就是 ``TypeError`` 秒退。

这里用 AST 读源码，把"谁被怎么构造"钉死在测试里：不启动 Qt，也不会因为环境
差异飘。真正的端到端仍由 ``tests/process_acceptance.py --scenarios startup`` 覆盖。
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

from project_pet import bootstrap
from project_pet.application.runtime import PetRuntime
from project_pet.presentation.pet_window import PetWindow

SOURCE = Path(bootstrap.__file__)


def _keyword_arguments(call_name: str) -> set[str]:
    """``bootstrap`` 源码里所有 ``call_name(...)`` 的关键字参数名。"""

    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    found: set[str] = set()
    calls = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        name = getattr(target, "id", None) or getattr(target, "attr", None)
        if name != call_name:
            continue
        calls += 1
        found.update(kw.arg for kw in node.keywords if kw.arg)
    assert calls, f"bootstrap 里找不到 {call_name}(...) 的构造调用"
    return found


def _accepted(owner: type) -> set[str]:
    return set(inspect.signature(owner.__init__).parameters)


def test_bootstrap_pet_runtime_keywords_match_constructor() -> None:
    unknown = _keyword_arguments("PetRuntime") - _accepted(PetRuntime)
    assert not unknown, f"bootstrap 给 PetRuntime 传了构造器不认识的参数：{sorted(unknown)}"


def test_bootstrap_pet_window_keywords_match_constructor() -> None:
    unknown = _keyword_arguments("PetWindow") - _accepted(PetWindow)
    assert not unknown, f"bootstrap 给 PetWindow 传了构造器不认识的参数：{sorted(unknown)}"


def test_bootstrap_forwards_pointer_probe_to_runtime() -> None:
    """指针每拍采样是"跟着鼠标看"的前提；漏接只会静默退回旧行为，所以要显式断言。"""

    assert "pointer_probe" in _keyword_arguments("PetRuntime")
