"""用户活动感知：把"前台窗口"这个最可靠的信号，翻译成"你现在在做什么"。

阶段 13 的隐私边界（相对阶段 12 只放宽一处，其余不放宽）：

- **只有**用户显式允许（默认允许）时才读取窗口标题，且原始标题只在内存里参与
  一次性规则分类；原始标题不写库、不写日志、不进任何发给模型的上下文；
- 落盘的只有「活动摘要」：类别 + 应用显示名 + 至多 ``MAX_TOPIC_CHARS`` 个字符的
  主题片段（已去掉应用后缀、网址、邮箱与长数字串）；
- 关闭标题读取后，本模块只按进程名归类，能力退化为阶段 12 的粒度；
- 任何采样失败都静默降级成 ``None``，绝不把异常抛给主循环。

本模块不依赖 Qt，纯规则、纯函数，便于单元测试与跨平台降级。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from project_pet.environment import winapi
from project_pet.environment.presence import PROCESS_KINDS, classify_process

ACTIVITY_KINDS: tuple[str, ...] = (
    "coding",
    "terminal",
    "writing",
    "reading",
    "browsing",
    "video",
    "music",
    "meeting",
    "chat",
    "gaming",
    "design",
    "files",
    "pet",
    "away",
    "unknown",
)

ACTIVITY_LABELS: dict[str, str] = {
    "coding": "写代码",
    "terminal": "在命令行里忙",
    "writing": "写东西",
    "reading": "看资料",
    "browsing": "浏览网页",
    "video": "看视频",
    "music": "听音乐",
    "meeting": "开会",
    "chat": "聊天",
    "gaming": "打游戏",
    "design": "做设计",
    "files": "整理文件",
    "pet": "陪我玩",
    "away": "不在电脑前",
    "unknown": "忙别的",
}

# 主题片段硬上限：落库的内容永远不超过这个长度。
MAX_TOPIC_CHARS = 28

# 在场大类到活动类别的兜底映射：进程名不在 APP_PROFILES 里时使用。
PRESENCE_TO_ACTIVITY: dict[str, str] = {
    "editor": "coding",
    "browser": "browsing",
    "media": "video",
    "chat": "chat",
    "desktop": "files",
    "pet": "pet",
    "other": "unknown",
}

# 进程名 → (应用显示名, 活动类别)；键为小写、去目录、去 .exe。
# 只在"在场大类不够具体"或"想给出更好读的名字"时才需要在这里登记。
APP_PROFILES: dict[str, tuple[str, str]] = {
    # 编辑器与 IDE
    "code": ("VS Code", "coding"),
    "code - insiders": ("VS Code", "coding"),
    "cursor": ("Cursor", "coding"),
    "devenv": ("Visual Studio", "coding"),
    "pycharm": ("PyCharm", "coding"),
    "pycharm64": ("PyCharm", "coding"),
    "idea": ("IntelliJ IDEA", "coding"),
    "idea64": ("IntelliJ IDEA", "coding"),
    "webstorm64": ("WebStorm", "coding"),
    "goland64": ("GoLand", "coding"),
    "clion64": ("CLion", "coding"),
    "rider64": ("Rider", "coding"),
    "studio64": ("Android Studio", "coding"),
    "sublime_text": ("Sublime Text", "coding"),
    "notepad++": ("Notepad++", "coding"),
    "nvim": ("Neovim", "coding"),
    "vim": ("Vim", "coding"),
    "emacs": ("Emacs", "coding"),
    "zed": ("Zed", "coding"),
    "fleet": ("Fleet", "coding"),
    # 终端
    "windowsterminal": ("Windows Terminal", "terminal"),
    "windowsterminalpreview": ("Windows Terminal", "terminal"),
    "wt": ("Windows Terminal", "terminal"),
    "pwsh": ("PowerShell", "terminal"),
    "powershell": ("PowerShell", "terminal"),
    "cmd": ("命令提示符", "terminal"),
    "conhost": ("控制台", "terminal"),
    "mintty": ("Git Bash", "terminal"),
    "wezterm-gui": ("WezTerm", "terminal"),
    "alacritty": ("Alacritty", "terminal"),
    "tabby": ("Tabby", "terminal"),
    "hyper": ("Hyper", "terminal"),
    # 浏览器
    "chrome": ("Chrome", "browsing"),
    "msedge": ("Edge", "browsing"),
    "firefox": ("Firefox", "browsing"),
    "brave": ("Brave", "browsing"),
    "opera": ("Opera", "browsing"),
    "vivaldi": ("Vivaldi", "browsing"),
    "arc": ("Arc", "browsing"),
    "360se": ("360 浏览器", "browsing"),
    "qqbrowser": ("QQ 浏览器", "browsing"),
    "sogouexplorer": ("搜狗浏览器", "browsing"),
    # 影音
    "vlc": ("VLC", "video"),
    "mpv": ("mpv", "video"),
    "potplayer": ("PotPlayer", "video"),
    "potplayermini64": ("PotPlayer", "video"),
    "mpc-hc64": ("MPC-HC", "video"),
    "bilibili": ("哔哩哔哩", "video"),
    "youku": ("优酷", "video"),
    "iqiyi": ("爱奇艺", "video"),
    "qqlive": ("腾讯视频", "video"),
    "spotify": ("Spotify", "music"),
    "music.ui": ("QQ 音乐", "music"),
    "cloudmusic": ("网易云音乐", "music"),
    "foobar2000": ("foobar2000", "music"),
    "aimp": ("AIMP", "music"),
    # 沟通与会议
    "wechat": ("微信", "chat"),
    "weixin": ("微信", "chat"),
    "wecom": ("企业微信", "chat"),
    "wxwork": ("企业微信", "chat"),
    "qq": ("QQ", "chat"),
    "tim": ("TIM", "chat"),
    "telegram": ("Telegram", "chat"),
    "discord": ("Discord", "chat"),
    "feishu": ("飞书", "chat"),
    "lark": ("飞书", "chat"),
    "dingtalk": ("钉钉", "chat"),
    "slack": ("Slack", "chat"),
    "teams": ("Teams", "meeting"),
    "ms-teams": ("Teams", "meeting"),
    "zoom": ("Zoom", "meeting"),
    "wemeetapp": ("腾讯会议", "meeting"),
    "voov": ("腾讯会议", "meeting"),
    "webexmta": ("Webex", "meeting"),
    # 办公文档
    "winword": ("Word", "writing"),
    "excel": ("Excel", "writing"),
    "powerpnt": ("PowerPoint", "writing"),
    "onenote": ("OneNote", "writing"),
    "outlook": ("Outlook", "chat"),
    "wps": ("WPS", "writing"),
    "et": ("WPS 表格", "writing"),
    "wpp": ("WPS 演示", "writing"),
    "acrobat": ("Acrobat", "reading"),
    "acrord32": ("Acrobat Reader", "reading"),
    "sumatrapdf": ("SumatraPDF", "reading"),
    "foxitreader": ("福昕阅读器", "reading"),
    # 设计
    "photoshop": ("Photoshop", "design"),
    "illustrator": ("Illustrator", "design"),
    "figma": ("Figma", "design"),
    "figma_agent": ("Figma", "design"),
    "inkscape": ("Inkscape", "design"),
    "gimp-2.10": ("GIMP", "design"),
    "krita": ("Krita", "design"),
    "blender": ("Blender", "design"),
    # 游戏
    "steam": ("Steam", "gaming"),
    "steamwebhelper": ("Steam", "gaming"),
    "epicgameslauncher": ("Epic", "gaming"),
    "battle.net": ("战网", "gaming"),
    "wegame": ("WeGame", "gaming"),
    # 文件与桌面
    "explorer": ("文件资源管理器", "files"),
    "7zfm": ("7-Zip", "files"),
    "winrar": ("WinRAR", "files"),
    "bandizip": ("Bandizip", "files"),
    # 本项目自己
    "projectpet": ("Project Pet", "pet"),
    "python": ("Project Pet", "pet"),
    "pythonw": ("Project Pet", "pet"),
}

# 标题关键词规则：只有读标题时才生效，用来在"浏览器/媒体播放器"里识别具体用途。
# 值可以是活动类别，也可以是 ``AppProfile`` 之一；按列表顺序首次命中即用。
_TITLE_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("bilibili", "哔哩哔哩", "youtube", "netflix", "youku", "优酷", "iqiyi", "爱奇艺", "抖音", "douyin", "tiktok", "腾讯视频"), "video"),
    (("zoom", "腾讯会议", "google meet", "webex", "teams 会议", "会议", "meeting"), "meeting"),
    (("github", "gitlab", "stack overflow", "stackoverflow", "掘金", "csdn", "知乎", "wikipedia", "维基百科"), "reading"),
    (("qq音乐", "网易云音乐", "spotify", "music", "歌单"), "music"),
    (("steam", "游戏", "原神", "minecraft", "lol", "valorant"), "gaming"),
)

# 窗口标题里常见的应用后缀：主题提取前先去掉，避免把应用名当成主题。
_TITLE_SUFFIXES: tuple[str, ...] = (
    " - Google Chrome",
    " - Microsoft Edge",
    " - Mozilla Firefox",
    " - Brave",
    " - Opera",
    " - Vivaldi",
    " - Visual Studio Code",
    " - Cursor",
    " - Notepad++",
    " - Sublime Text",
    " - Windows Terminal",
    " - 微信",
    " - WeChat",
    " - Microsoft Word",
    " - Word",
    " - Microsoft Excel",
    " - Excel",
    " - Microsoft PowerPoint",
    " - PowerPoint",
    " - 记事本",
    " - Notepad",
    " - 文件资源管理器",
    " - File Explorer",
    " - 项目宠物",
    " - Project Pet",
)

_PAGE_COUNT_RE = re.compile(
    r"(\s*[-–—]\s*)?(和另外\s*\d+\s*个(页面|标签页)|and\s+\d+\s+more\s+(pages?|tabs?))\s*$",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_LONG_DIGITS_RE = re.compile(r"\d{6,}")
# 绝对路径只保留最后一段文件名：主题里不需要"文件在哪台机器的哪个盘"。
_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s<>|\"*?\n]*")
_POSIX_PATH_RE = re.compile(r"(?<![\w.])/(?:[\w.@+-]+/)+([\w.@+-]+)")
_SEPARATORS = " \t-–—|·:：/\\"


def normalize_title(title: str | None) -> str:
    """把标题规整成单行；非字符串或空标题返回空串。"""

    if not isinstance(title, str):
        return ""
    return " ".join(title.split())


def redact_sensitive(text: str) -> str:
    """去掉可识别信息：网址、邮箱、长数字串与绝对路径。

    路径只保留最后一段文件名，既保留"在改哪个文件"的用途，又不落盘目录结构。
    """

    if not text:
        return ""
    cleaned = _URL_RE.sub("…", text)
    cleaned = _EMAIL_RE.sub("…", cleaned)
    cleaned = _WINDOWS_PATH_RE.sub(lambda match: _basename(match.group(0)), cleaned)
    cleaned = _POSIX_PATH_RE.sub(lambda match: match.group(1), cleaned)
    cleaned = _LONG_DIGITS_RE.sub("…", cleaned)
    return " ".join(cleaned.split())


def _basename(path: str) -> str:
    """取路径最后一段；末尾是分隔符时退到上一段。"""

    trimmed = path.strip().rstrip("\\/")
    if not trimmed:
        return "…"
    for separator in ("\\", "/"):
        if separator in trimmed:
            tail = trimmed.rsplit(separator, 1)[-1].strip()
            if tail:
                return tail
    return trimmed


def activity_label(kind: str) -> str:
    """活动类别到中文短语；未知类别原样返回。"""

    return ACTIVITY_LABELS.get(kind, kind)


def activity_for_process(process_stem: str | None) -> tuple[str, str]:
    """进程名 → ``(应用显示名, 活动类别)``；未登记时用在场类别兜底。"""

    stem = winapi.normalize_process_stem(process_stem)
    if not stem:
        return "", "unknown"
    profile = APP_PROFILES.get(stem)
    if profile is not None:
        return profile
    presence_kind = PROCESS_KINDS.get(stem)
    if presence_kind is not None:
        return stem.replace("_", " ").title(), PRESENCE_TO_ACTIVITY.get(
            presence_kind, "unknown"
        )
    return stem.replace("_", " ").title(), "unknown"


def _kind_from_title(title: str) -> str | None:
    lowered = title.lower()
    for keywords, kind in _TITLE_RULES:
        if any(keyword in lowered for keyword in keywords):
            return kind
    return None


def strip_app_suffix(title: str) -> str:
    """去掉标题尾部的应用名后缀与"另外 N 个页面"，返回候选主题。"""

    text = normalize_title(title)
    if not text:
        return ""
    text = _PAGE_COUNT_RE.sub("", text)
    for suffix in _TITLE_SUFFIXES:
        if text.lower().endswith(suffix.lower()):
            text = text[: -len(suffix)]
            break
    return text.strip(_SEPARATORS)


def sanitize_topic(
    title: str | None,
    app_label: str = "",
    *,
    max_chars: int = MAX_TOPIC_CHARS,
) -> str | None:
    """把窗口标题压成可落盘的短主题；压不出有意义的内容时返回 ``None``。

    只保留"用户在做什么"所需的片段：去后缀、去网址/邮箱/长数字、截断到
    ``max_chars``；与应用名重复（只剩应用名）时视为没有主题。
    """

    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 4:
        raise ValueError("max_chars 必须是 >=4 的整数")
    candidate = strip_app_suffix(title or "")
    candidate = redact_sensitive(candidate)
    candidate = candidate.strip(_SEPARATORS)
    if len(candidate) < 2:
        return None
    if app_label and candidate.lower() in {
        app_label.lower(),
        app_label.lower().replace(" ", ""),
    }:
        return None
    if len(candidate) > max_chars:
        candidate = candidate[: max_chars - 1].rstrip(_SEPARATORS) + "…"
    return candidate or None


@dataclass(frozen=True)
class UserActivity:
    """一次"你在做什么"的判定结果；只有类别、应用名与短主题。"""

    kind: str
    app: str
    process: str = ""
    topic: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ACTIVITY_KINDS:
            raise ValueError(f"kind 必须是 {ACTIVITY_KINDS} 之一")
        if not isinstance(self.app, str):
            raise TypeError("app 必须是字符串")
        if self.kind not in ("away", "unknown") and not self.app.strip():
            raise ValueError("除 away/unknown 外，app 不能为空")
        if not isinstance(self.process, str):
            raise TypeError("process 必须是字符串")
        if self.topic is not None:
            if not isinstance(self.topic, str) or not self.topic.strip():
                raise ValueError("topic 必须是非空字符串或 None")
            if len(self.topic) > MAX_TOPIC_CHARS:
                raise ValueError(f"topic 不能超过 {MAX_TOPIC_CHARS} 个字符")

    @property
    def label(self) -> str:
        return activity_label(self.kind)

    @property
    def key(self) -> str:
        """用于会话去重的稳定键：同一应用 + 同一类别视为同一段活动。"""

        return f"{self.kind}:{self.process or self.app}"

    def summary(self) -> str:
        """一行摘要，例如 ``在 VS Code 写代码（test_memory_service.py）``。"""

        if self.app:
            text = f"在 {self.app} {self.label}"
        else:
            text = self.label
        return f"{text}（{self.topic}）" if self.topic else text


def classify_window(
    process_stem: str | None,
    class_name: str = "",
    title: str | None = None,
    *,
    read_titles: bool = True,
    max_topic_chars: int = MAX_TOPIC_CHARS,
) -> UserActivity | None:
    """把一次前台窗口快照归为 ``UserActivity``；完全没有可用信号时返回 ``None``。

    ``read_titles=False`` 时标题完全不参与，连主题都不会产生——这是设置里
    "关闭窗口标题读取"对应的行为。
    """

    if not read_titles:
        title = None
    clean_title = normalize_title(title) if title else ""
    app_label, kind = activity_for_process(process_stem)
    presence_kind = classify_process(process_stem, class_name)
    if not app_label:
        app_label, kind = _fallback_profile(presence_kind)
    if clean_title:
        title_kind = _kind_from_title(clean_title)
        # 浏览器/播放器里靠标题识别真实用途；已经明确的类别不覆盖。
        if title_kind is not None and kind in ("browsing", "video", "music", "unknown"):
            kind = title_kind
    if not process_stem and not class_name and not clean_title:
        return None
    topic = (
        sanitize_topic(clean_title, app_label, max_chars=max_topic_chars)
        if clean_title
        else None
    )
    return UserActivity(kind=kind, app=app_label, process=process_stem or "", topic=topic)


def _fallback_profile(presence_kind: str) -> tuple[str, str]:
    """进程名缺失时，用窗口类名得到的在场类别兜底。"""

    if presence_kind == "desktop":
        return "桌面", "files"
    if presence_kind == "pet":
        return "Project Pet", "pet"
    return "", PRESENCE_TO_ACTIVITY.get(presence_kind, "unknown")


def read_user_activity(
    *,
    read_titles: bool = True,
    max_topic_chars: int = MAX_TOPIC_CHARS,
) -> UserActivity | None:
    """采样一次"你在做什么"；非 Windows 或任何失败都返回 ``None``。

    原始标题只在这里读一次、交给 :func:`classify_window` 分类，随后即丢弃。
    """

    if not winapi.available():
        return None
    try:
        handle = winapi.foreground_window()
        if handle is None:
            return None
        stem = winapi.window_process_stem(handle)
        window_class = winapi.window_class(handle) or ""
        title = winapi.window_title(handle) if read_titles else None
        return classify_window(
            stem,
            window_class,
            title,
            read_titles=read_titles,
            max_topic_chars=max_topic_chars,
        )
    except Exception:  # noqa: BLE001 - 采样失败只允许静默降级
        return None


# ---------------------------------------------------------------- 会话拼装

# 连续同一段活动至少要这么久才值得记一笔，避免点两下就产生一条。
MIN_SESSION_SECONDS = 60.0


@dataclass(frozen=True)
class ActivitySession:
    """一段连续的用户活动；由 :class:`ActivityTracker` 结算产出。"""

    activity: UserActivity
    started_at: datetime
    ended_at: datetime

    def __post_init__(self) -> None:
        for label, value in (("started_at", self.started_at), ("ended_at", self.ended_at)):
            if not isinstance(value, datetime):
                raise TypeError(f"{label} 必须是 datetime")
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError(f"{label} 必须带时区")
        if self.ended_at < self.started_at:
            raise ValueError("ended_at 不能早于 started_at")

    @property
    def duration_seconds(self) -> float:
        return max(0.0, (self.ended_at - self.started_at).total_seconds())


@dataclass
class ActivityTracker:
    """把逐次采样拼成连续会话；只在内存中保存，不做持久化。

    ``observe`` 在"换了一段活动"时返回刚结束的上一段；同一段活动只更新主题与
    最后观察时间。``away_after_seconds`` 之内没有输入视为离开，离开不产生会话。
    """

    away_after_seconds: float = 300.0
    _activity: UserActivity | None = None
    _started_at: datetime | None = None
    _last_seen_at: datetime | None = None
    _sessions: list[ActivitySession] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.away_after_seconds <= 0:
            raise ValueError("away_after_seconds 必须大于 0")

    @property
    def current(self) -> UserActivity | None:
        return self._activity

    @property
    def started_at(self) -> datetime | None:
        return self._started_at

    @property
    def observed_sessions(self) -> tuple[ActivitySession, ...]:
        return tuple(self._sessions)

    def duration_seconds(self, now: datetime) -> float:
        if self._started_at is None:
            return 0.0
        return max(0.0, (now - self._started_at).total_seconds())

    def effective_activity(
        self, activity: UserActivity | None, idle_seconds: float | None
    ) -> UserActivity | None:
        """把"空闲太久"折算成 ``away``，其余原样返回。"""

        if idle_seconds is not None and float(idle_seconds) >= self.away_after_seconds:
            return UserActivity(kind="away", app="", process="")
        return activity

    def observe(
        self,
        activity: UserActivity | None,
        *,
        now: datetime,
        idle_seconds: float | None = None,
    ) -> ActivitySession | None:
        """记录一次采样；返回刚刚结束的上一段活动（没有结束则返回 ``None``）。"""

        if not isinstance(now, datetime):
            raise TypeError("now 必须是 datetime")
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now 必须带时区")
        effective = self.effective_activity(activity, idle_seconds)
        # 同一段活动只更新主题与时间；只有真的换了一段才结算上一段。
        if (
            self._activity is not None
            and effective is not None
            and effective.key == self._activity.key
        ):
            self._last_seen_at = now
            # 主题随窗口标题变化；保持最近一次非空主题。
            if effective.topic:
                self._activity = UserActivity(
                    kind=self._activity.kind,
                    app=self._activity.app,
                    process=self._activity.process,
                    topic=effective.topic,
                )
            return None
        # 换成"离开"时，上一段其实在最后一次看到动静时就结束了。
        if effective is None:
            return self._close(now)
        ends_with_away = effective.kind == "away"
        finished = self._close(
            now, end=(self._last_seen_at or now) if ends_with_away else now
        )
        self._activity = effective
        self._started_at = now
        self._last_seen_at = now
        return finished

    def _close(self, now: datetime, *, end: datetime | None = None) -> ActivitySession | None:
        if self._activity is None or self._started_at is None:
            return None
        session = ActivitySession(
            activity=self._activity,
            started_at=self._started_at,
            ended_at=end or self._last_seen_at or now,
        )
        self._activity = None
        self._started_at = None
        self._last_seen_at = None
        # 离开与过短的片段不进入会话记录，避免噪声与隐私负担。
        if session.activity.kind == "away":
            return None
        if session.duration_seconds < MIN_SESSION_SECONDS:
            return None
        self._sessions.append(session)
        return session
