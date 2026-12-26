"""「设置与帮助」页的下半区块：按使用频率整理的六步上手说明。

原独立的「使用手册」页签已并入「设置与帮助」，这里保留为可复用的区块容器，
由 ``SettingsHelpPage`` 嵌进同一个 QScrollArea；``ManualPage`` 作为历史别名继续可用。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from .common import _label

if TYPE_CHECKING:
    from .window import InspectorWindow


class ManualSection(QWidget):
    """静态的本地使用手册；不依赖快照，也没有可刷新的数据。"""

    def __init__(self, host: InspectorWindow) -> None:
        super().__init__()
        self._host = host
        self.manual_steps: list[QFrame] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(13)
        layout.addWidget(_label("五分钟上手", "kicker"))
        layout.addWidget(_label("使用手册", "h1"))
        layout.addWidget(
            _label(
                "按使用频率整理。看完这一页就能了解日常操作、单套模型配置与低频护栏。",
                "subtitle",
                wrap=True,
            )
        )
        steps = (
            (
                "启动与桌面入口",
                "左键拖动宠物，双击切换待机/走动；右键菜单或托盘可打开聊天、观察窗、模型与对话和更新日志。"
                "点击“创建桌面快捷方式”后，桌面图标会用 pythonw 或打包应用无黑框启动桌宠。"
                "显示器断开、分辨率或 DPI 变化时，宠物会回到可见屏幕内。",
            ),
            (
                "先看它在做什么",
                "观察窗左侧“此刻”显示精力、好奇心、当前目标和正在行动。「决策现场」解释真实评分，也可自定义目标；"
                "「长期记忆」可搜索并连续点两次确认删除，或选择本地时间后为某条记忆排定定时删除（同样两次确认，可改期或取消）；"
                "还可在“全局保留策略”中按四个类型分别设置保留天数并启用自动过期，0 表示永不过期；立即清理到期记忆也需要连续两次确认。"
                "「行动日志」可筛选；「决策与成长」里还能查看目标足迹与回报。",
            ),
            (
                "单套模型配置（完全可选）",
                "把 cognition.json 放在本机数据目录，或通过 PROJECT_PET_COGNITION_CONFIG 指定路径。"
                "配置只使用一个 OpenAI-compatible 供应商和一个 chat 角色；旧版多供应商/多角色 JSON 仍可读取，但只加载 chat 角色实际引用的那一套。"
                "API Key 从配置的环境变量、已有 Windows 凭据或本机 DPAPI 文件只读获取，不写入 JSON、数据库或日志。"
                "界面不再提供供应商增删改、模型发现、角色切换、单价编辑或凭据写入。",
            ),
            (
                "低频与硬性护栏",
                "每日硬上限为 12 次调用、16000 tokens、估算 $0.50，配置只能把上限调低；单次输出最多 400 tokens 且最多重试 1 次。"
                "普通自主 tick 不调用 LLM，对话只在用户发消息时请求一次，不自动提炼记忆或反思；"
                "主动开口由本地时机策略决定，每 300 个心跳才检查一次，每日最多 2 次，受冷却、安静时段与静音约束。"
                "预算触顶后只保留本地生活； “导出今日用量 CSV…”输出账本，不含 API Key 或对话正文。",
            ),
            (
                "聊天、目标与记忆",
                "右键“和宠物聊聊…”发送消息（Enter），每次最多 1200 字。模型只看到当前状态、至多 2 条相关记忆、最近几条活动与最多 6 条近期对话。"
                "可在「决策现场」的自定义目标卡填写标题、描述与优先级并选择固定模板，步骤不能注入任意动作。"
                "长期记忆由本地规则从自主经历中提炼，不依赖对话或 LLM；可在「长期记忆」核对来源、删除或排定定时删除；"
                "应用不提供内置备份/恢复；删除记忆不会追溯清除原始活动日志。",
            ),
            (
                "隐私与能力边界",
                "观察窗只读本地数据，本身不调用模型、不上传遥测。原始活动日志不因记忆压缩或删除而消失。"
                "Project Pet 不截屏、不控制键鼠、不读写用户文件，也不声称具有意识；更完整的说明见 README。",
            ),
        )
        for index, (title, body) in enumerate(steps, start=1):
            step = self._manual_step(index, title, body)
            self.manual_steps.append(step)
            layout.addWidget(step)
        layout.addWidget(
            _label(
                "维护约定：每个阶段都会同步更新本手册、更新日志窗口与 README。",
                "tiny",
                wrap=True,
            )
        )
        layout.addStretch(1)

    def _manual_step(self, number: int, title: str, body: str) -> QFrame:
        frame = QFrame()
        frame.setProperty("role", "manualStep")
        row = QHBoxLayout(frame)
        row.setContentsMargins(15, 12, 17, 13)
        row.setSpacing(13)
        badge = _label(f"{number:02d}", "bigNumber")
        badge.setFixedWidth(48)
        badge.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(4)
        text.addWidget(_label(title, "cardTitle"))
        content = _label(body, "body", wrap=True)
        content.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text.addWidget(content)
        row.addLayout(text, 1)
        return frame


# 历史别名：原「使用手册」页签的导入路径保持不变。
ManualPage = ManualSection
