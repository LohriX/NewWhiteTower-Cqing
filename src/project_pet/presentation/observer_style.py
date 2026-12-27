"""Project Pet 浅色桌面主题：低饱和、少装饰，优先可读性与层级。"""

from __future__ import annotations

from project_pet.presentation.ui_kit import ELECTRON_BLUE, ELECTRON_GREEN, ELECTRON_RED

_TEXT = "#1F2937"
_TEXT_SOFT = "#4B5563"
_TEXT_MUTED = "#6B7785"
_TEXT_FAINT = "#8A94A3"
_SURFACE = "#FFFFFF"
_BG = "#F3F5F8"
_BORDER = "#E3E8EF"
_BORDER_STRONG = "#D3DCE7"
_BLUE_TINT = "#EEF4FF"
_RED_TINT = "#FDF1F1"

OBSERVER_STYLESHEET = f"""
QWidget#observerRoot, QDialog#providerDialog {{
    background: {_BG};
    color: {_TEXT};
    font-family: "Microsoft YaHei UI", "Segoe UI";
    font-size: 13px;
}}
QWidget {{ color: {_TEXT}; }}
QLabel {{ background: transparent; border: none; }}
QLabel[role="kicker"] {{
    font-size: 12px;
    font-weight: 500;
    color: {_TEXT_FAINT};
}}
QLabel[role="h1"] {{
    font-size: 26px;
    font-weight: 600;
    color: #111827;
}}
QLabel[role="subtitle"] {{ font-size: 13px; color: {_TEXT_MUTED}; }}
QLabel[role="section"] {{
    font-size: 14px;
    font-weight: 600;
    color: #111827;
}}
QLabel[role="cardTitle"] {{
    font-size: 15px;
    font-weight: 600;
    color: #111827;
}}
QLabel[role="hero"] {{
    font-size: 23px;
    font-weight: 600;
    color: #111827;
}}
QLabel[role="bigNumber"] {{
    font-size: 24px;
    font-weight: 600;
    color: {ELECTRON_BLUE};
}}
QLabel[role="body"] {{ font-size: 13px; color: {_TEXT_SOFT}; }}
QLabel[role="strong"] {{ font-size: 13px; font-weight: 600; color: #111827; }}
QLabel[role="muted"] {{ font-size: 12px; color: {_TEXT_MUTED}; }}
QLabel[role="tiny"] {{ font-size: 11px; color: {_TEXT_FAINT}; }}
QLabel[role="accent"] {{ font-size: 13px; font-weight: 600; color: #1D4ED8; }}
QLabel[role="green"] {{ font-size: 13px; font-weight: 600; color: {ELECTRON_GREEN}; }}
QLabel[role="reason"] {{
    font-size: 13px;
    color: {_TEXT_SOFT};
    background-color: #F7F9FC;
    border-left: 3px solid {ELECTRON_BLUE};
    border-radius: 4px;
    padding: 11px 14px;
}}
QLabel[role="pill"] {{
    font-size: 12px;
    font-weight: 500;
    border-radius: 9px;
    padding: 3px 9px;
    color: #3E4C5C;
    background-color: {_BLUE_TINT};
    border: 1px solid #D8E2F0;
}}
QLabel[role="tableHead"] {{
    font-size: 11px;
    font-weight: 600;
    color: {_TEXT_FAINT};
    padding: 2px 0px 5px 0px;
}}
QFrame[role="card"] {{
    background-color: {_SURFACE};
    border: 1px solid {_BORDER};
    border-radius: 10px;
}}
QFrame[role="softCard"] {{
    background-color: #F8FAFC;
    border: 1px solid #E7ECF3;
    border-radius: 8px;
}}
QFrame[role="manualStep"] {{
    background-color: {_SURFACE};
    border: 1px solid {_BORDER};
    border-left: 3px solid #B9CFF5;
    border-radius: 8px;
}}
QFrame[role="divider"] {{ background-color: #E8EDF3; border: none; max-height: 1px; }}
QFrame#sidebarPanel {{ background-color: transparent; border: none; }}
QScrollArea {{ background: transparent; border: none; }}
QWidget#scrollContent {{ background: transparent; }}
/* 原生滚动条隐藏，滚轮与键盘仍可滚动。 */
QScrollBar:vertical {{ background: transparent; width: 0px; margin: 0px; }}
QScrollBar:horizontal {{ background: transparent; height: 0px; margin: 0px; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: transparent; border-radius: 0px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0px; height: 0px; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QTabWidget::pane {{
    border: 1px solid {_BORDER};
    border-radius: 10px;
    background-color: {_SURFACE};
    top: -1px;
}}
QTabWidget::tab-bar {{ left: 2px; }}
QTabBar::tab {{
    background: transparent;
    color: {_TEXT_MUTED};
    padding: 8px 9px;
    margin-right: 2px;
    border: 1px solid transparent;
    border-bottom: 2px solid transparent;
    font-size: 12px;
    font-weight: 500;
}}
QTabBar::tab:hover {{ color: #1D4ED8; background-color: #F3F6FB; }}
QTabBar::tab:selected {{
    color: #1D4ED8;
    background: transparent;
    border-bottom: 2px solid {ELECTRON_BLUE};
    font-weight: 600;
}}
QFrame#workspaceNav {{
    background-color: #F5F8FC;
    border: none;
    border-bottom: 1px solid {_BORDER};
}}
QPushButton#workspaceSegment {{
    background: transparent;
    color: {_TEXT_MUTED};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 6px 14px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#workspaceSegment:hover {{
    background-color: #EAF1FB;
    color: #1D4ED8;
    border-color: transparent;
}}
QPushButton#workspaceSegment:checked {{
    background-color: #FFFFFF;
    color: #1D4ED8;
    border: 1px solid #D2E0F5;
    font-weight: 600;
}}
QDialog#providerDialog QTabWidget::pane {{
    border: 1px solid {_BORDER_STRONG};
    border-radius: 0px 10px 10px 10px;
    background-color: #F7F9FC;
}}
QDialog#providerDialog QTabBar::tab {{
    background-color: #E7EDF5;
    color: {_TEXT_MUTED};
    border: 1px solid #DCE4EE;
    border-bottom: none;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    padding: 9px 18px;
    margin-right: 3px;
    font-weight: 500;
}}
QDialog#providerDialog QTabBar::tab:selected {{
    background-color: #F7F9FC;
    color: #1D4ED8;
    border: 1px solid #DCE4EE;
    border-bottom: 1px solid #F7F9FC;
    font-weight: 600;
}}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background-color: #FFFFFF;
    color: {_TEXT};
    border: 1px solid {_BORDER_STRONG};
    border-radius: 7px;
    padding: 7px 10px;
    selection-background-color: #CFE0FF;
    selection-color: #111827;
    font-size: 13px;
    min-height: 20px;
}}
QSpinBox, QDoubleSpinBox {{ padding-right: 24px; }}
QComboBox {{ padding: 5px 26px 5px 10px; min-width: 108px; }}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: #B9C6D6; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {ELECTRON_BLUE}; background-color: #FFFFFF; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color: #9AA5B1; background-color: #F7F8FA; border-color: #E5E9EF; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background-color: #FFFFFF;
    color: {_TEXT};
    border: 1px solid {_BORDER_STRONG};
    selection-background-color: {_BLUE_TINT};
    selection-color: #1D4ED8;
    outline: none;
    padding: 4px;
}}
QPushButton {{
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid {_BORDER_STRONG};
    border-radius: 7px;
    padding: 7px 14px;
    font-size: 13px;
    font-weight: 500;
}}
QPushButton:hover {{ background-color: #F5F8FC; border-color: #B9C6D6; color: #111827; }}
QPushButton:pressed {{ background-color: #EDF1F6; }}
QPushButton:disabled {{ color: #A5AFBA; background-color: #F7F8FA; border-color: #E5E9EF; }}
QPushButton#dangerButton {{
    color: {ELECTRON_RED};
    background-color: #FFFFFF;
    border: 1px solid #F0D1D1;
    padding: 5px 12px;
    font-size: 12px;
}}
QPushButton#dangerButton:hover {{ background-color: {_RED_TINT}; border-color: #E3B4B4; }}
QPushButton#primaryButton {{
    color: #FFFFFF;
    background-color: #2563EB;
    border: 1px solid #2563EB;
    font-weight: 600;
}}
QPushButton#primaryButton:hover {{ background-color: #1D4ED8; border-color: #1D4ED8; color: #FFFFFF; }}
QPushButton#primaryButton:disabled {{ color: #B9C6D6; background-color: #EDF1F6; border-color: #E1E7EF; }}
QPushButton#linkButton {{
    background: transparent;
    border: 1px solid transparent;
    color: #2563EB;
    padding: 4px 6px;
    font-weight: 500;
}}
QPushButton#linkButton:hover {{ background-color: {_BLUE_TINT}; border-color: #D8E2F0; color: #1D4ED8; }}
QPushButton#toggleButton {{
    background-color: #F7F8FA;
    color: {_TEXT_MUTED};
    border: 1px solid {_BORDER_STRONG};
    padding: 6px 12px;
    font-size: 12px;
}}
QPushButton#toggleButton:checked {{
    background-color: {_BLUE_TINT};
    color: #1D4ED8;
    border: 1px solid #BFD4F5;
}}
QToolTip {{
    background-color: #FFFFFF;
    color: {_TEXT};
    border: 1px solid {_BORDER_STRONG};
    padding: 6px 8px;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
}}
QMessageBox {{ background-color: {_BG}; }}
"""
