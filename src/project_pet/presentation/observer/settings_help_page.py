"""「设置与帮助」页签：把只读模型设置与六步使用手册合进同一个 QScrollArea。

上半是原「模型与对话」的只读设置卡（含用量导出与桌面快捷方式入口），
中间一条分隔线，下半是原「使用手册」的六步说明。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QFrame, QScrollArea

from project_pet.application.settings import CognitionSettingsView

from .common import _label, prepare_scroll_page
from .manual_page import ManualSection
from .settings_page import SettingsSection

if TYPE_CHECKING:
    from .window import InspectorWindow


class SettingsHelpPage(QScrollArea):
    """一个 QScrollArea：设置区块 → 分隔线 → 手册区块；刷新只转发给设置区块。"""

    def __init__(self, host: InspectorWindow) -> None:
        super().__init__()
        self._host = host
        layout = prepare_scroll_page(self)
        layout.addWidget(_label("设置与帮助", "kicker"))
        layout.addWidget(_label("模型配置、低频护栏与五分钟手册", "h1"))
        layout.addWidget(
            _label(
                "上半是只读的模型与用量设置，下半是日常上手步骤；这一页不写入任何配置。",
                "subtitle",
                wrap=True,
            )
        )
        self.settings = SettingsSection(host)
        layout.addWidget(self.settings)
        divider = QFrame()
        divider.setObjectName("settingsHelpDivider")
        divider.setProperty("role", "divider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        self.manual = ManualSection(host)
        layout.addWidget(self.manual)
        layout.addStretch(1)

    @property
    def manual_steps(self) -> list[QFrame]:
        return self.manual.manual_steps

    def refresh(self, view: CognitionSettingsView) -> None:
        """刷新上半的只读设置；手册是静态内容，无需刷新。"""

        self.settings.refresh(view)

    def refresh_activity(self, activity) -> None:
        """刷新用户活动感知区块；数据来自观察快照，不在这里采样。"""

        self.settings.refresh_activity(activity)

    def refresh_agency(self, agency) -> None:
        """刷新能力与权限卡片；数据同样来自观察快照。"""

        self.settings.refresh_agency(agency)

    def refresh_persona(self, persona) -> None:
        """刷新人设卡与成长倾向；不触碰正在编辑的文本。"""

        self.settings.refresh_persona(persona)

    def refresh_companion(self, companion) -> None:
        """刷新纸条、陪伴专注与快捷互动状态。"""

        self.settings.refresh_companion(companion)
