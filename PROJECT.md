# Project Pet 项目基线

> 版本契约：**0.31.0（阶段 27，屏幕理解）**。源码工作区另有未发版的增量，当前 SQLite schema 为 **v20**。
> 本文只保留当前目标、边界、架构与工程约定。使用方式见 [README.md](README.md)，最近状态见 [CURRENT_STATUS.md](CURRENT_STATUS.md)，历史与逐轮验收见 [docs/HISTORY.md](docs/HISTORY.md)。

## 1. 定位与原则

Project Pet 是持续运行在 Windows 桌面上的本地优先宠物个体，不是等待指令的聊天窗口。未配置模型时它也能完整生活；配置模型后，模型只负责表达和低频灵感。

1. **自主优先**：普通心跳由本地引擎决定观察、探索、整理、创作、学习、玩耍、休息与睡觉；用户可暂停、恢复、拖动或关闭。
2. **低打扰**：主动开口受冷却、安静时段、每日上限、用户近期活跃和静音约束，气泡可带简短回应按钮。
3. **连续且真实**：状态、情绪、目标、记忆、自我看法与关系都来自可追溯事件；模型只能提出待校验的念头、问题或提案，不能凭提示词改写事实。
4. **模型是可选的表达层**：失败、缺 Key、预算耗尽或输出不合法时，本地生活照常运行；模型没有通用工具调用通道。
5. **本地、可审计、最小权限**：数据保存在本机 SQLite；不注入其他程序的键鼠输入，不执行模型给出的命令或 URL，不读写用户文件。联网与自改各有独立边界。
6. **简洁优先**：不保留一次性验收、历史归档或无人使用的装饰性 UI/代码；新增能力应替换或收敛旧复杂度。

## 2. 当前能力范围

| 领域 | 当前实现 |
|---|---|
| 自主生活 | 四维状态（精力、好奇心、社交需要、注意力完整度）与情绪惯性；普通候选覆盖 13 种常规行为（含 `web_search`），庆祝与重新考虑属于内部状态行为；可见的“正在考虑”阶段、评分理由、未完成念头、8 类目标模板、近期目标轮换、情境化学习、时段位置偏好与跨重启接续。 |
| 可选模型灵感 | 配置 `reflect` 角色时，后台低频提出 1–2 个候选目标或 3–4 个行动念头；每个步骤/候选必须落在本地白名单，并通过桌面能力过滤（不能离开屏幕、碰现实物品、操作真实应用/文件或替用户做事）。失败回退本地模板或候选。 |
| 自我与记忆 | 长期记忆（规则提炼、去重/替代、FTS、手动删除、定时删除、类型保留策略）；每日自述；自我连续性 `LifeContext`（核心情绪、长期项目、自我看法、生活章节、好奇问题、关系记忆）；后台用户画像、内心生活、主动社交邀请、观察式提问与回答记忆。 |
| 生活工坊 | `PLAY/CREATE/STUDY/TIDY/REMEMBER` 完成时产出确定性的本地小游戏（2048、数独、扫雷、迷宫）、像素画、诗/故事/知识卡/角色/旋律、研究笔记与模拟实验；兴趣线索、作品收藏和房间陈设落库。聊天会读到当前兴趣、去重后的房间描述和最近作品正文；模拟内容标明未联网核实。 |
| 对话、人设与互动 | 可选 OpenAI-compatible 非流式对话；人设卡 + 五条从真实行为/对话派生的成长轴；摸摸、拖动、递纸条、猜拳、夸夸/零食/叫名字、15/25 分钟陪伴专注；快捷菜单统一桌宠与托盘两套入口。 |
| 观察窗 | 4 个顶层工作区、7 个页面：决策与成长；生活与探索（生活工坊 / 上网搜索）；记忆与足迹（长期记忆 / 行动日志）；设置与项目（设置与帮助 / 自改工坊）。`TAB_KEYS`/`TAB_ROUTES` 统一语义键，旧键与旧整数序号仍兼容。 |
| 只读上网 | 默认关闭；`web.json` 白名单 HTTPS RSS/Atom 订阅 + `search.json` 主题套固定模板搜索；去重已读标题、源级退避、心情闸门与软额度；兴趣足够时经 SSRF/HTTPS/大小/超时校验读取单页正文摘录；最多 14 天的见闻卡，经用户回应或同主题复现才晋升为“网上资料（未核实）”长期记忆。详见 [docs/WEB_ACCESS.md](docs/WEB_ACCESS.md)。 |
| 自改工坊 | 默认关闭、仅源码工作区启用；聊天中的明确改动需求由 `reflect` 两阶段生成白名单路径内的精确替换提案；用户点「应用改动」后，在临时副本运行固定 `compileall` 与全量 `pytest`，全部通过才备份并写回；不自动 commit/push、不安装依赖。详见 [docs/SELF_DEV.md](docs/SELF_DEV.md)。 |
| 桌面感知 | 在场类别、空闲时长、前台窗口类别/脱敏短主题、活动会话；屏幕只留统计量与热点的内存结果；系统回环音频只算音量/低频/节拍；软注视与鼠标速度/停留/摆动。默认后台不保存截图、不录音、不识别歌名。 |
| 触发式看屏 | 用户明确要求“看看这个/看看屏幕/读一下上面的字”或刚看屏后的短追问时，才抓取整屏或指定区域（最宽 1920px，必要时 4 帧拼图）并读一次窗口标题与 UIA `Text` 控件；截图与原文只在本次请求内存中，脱敏后交给可选 `vision` 角色，用完即丢。 |

### 已移除

应用内 SQLite 在线备份/恢复、多供应商与角色编辑、自动反思与受限目标建议、对话后的候选记忆抽取、供应商联网验收工具、观察窗装饰性 `DataStreamRail`、独立阶段报告与旧发布包。历史数据库中的 `goal_suggestions` 等旧表不 DROP；正式数据库、正式配置与 `build/backups/` 不随清理删除。

## 3. 架构

```text
桌面/时间/屏幕/音频/鼠标/在场信号
                │
┌───────────────▼ Presentation ───────────────┐
│ PetWindow / 气泡 / 托盘 / 快捷菜单 / 动画     │
│ InspectorWindow（4 工作区）/ ChatWindow       │
│ ChangelogWindow / Liveliness / 素材与样式      │
└───────────────┬──────────────▲───────────────┘
                │ Qt 信号       │ 快照 / 日志
┌───────────────▼ Application ──┴───────────────┐
│ PetRuntime / AsyncHeartbeat / Motion          │
│ CognitionScheduler / Maintenance / Inspector  │
│ 认知服务 / 记忆回响 / 自我与生活 / 工坊 / 自改   │
└───┬──────────┬──────────┬──────────┬──────────┘
    │          │          │          │
 State      Autonomy    Memory   Selfhood / Workshop / Cognition（可选）
    │          │          │          │
    └──────────┴──── Domain / Ports ─┴──── Infrastructure
                         SQLite / FTS / 路径 / 日志
```

- 单向依赖：`presentation → application → state/autonomy/memory/selfhood/workshop/cognition → domain/ports → infrastructure`。领域层与 `project_pet/text.py` 不导入 Qt。
- `bootstrap.py` 是唯一装配入口；`release_notes.py` 是版本号与更新日志的唯一数据源。
- `AutonomyService.tick` 不导入、不调用认知层。`CognitionService` 只读状态、自主视图、记忆与工坊/自我服务的只读快照，不直接改记忆或目标。
- `environment/web.py` 是唯一 RSS/Atom 抓取出口；`environment/article.py` 是唯一正文抓取出口；`environment/search.py` 只生成固定模板/固定端点的搜索请求；都不依赖 Qt、模型或浏览器。
- `environment/winapi.py` 是唯一直接调用 Win32 窗口 API 的地方；窗口标题只允许 `environment/activity.py` 读取。后台屏幕统计、鼠标与音频数值分别只由 `environment/desktop.py`、`environment/vision.py`、`environment/audio.py` 处理。

### 模块职责

| 模块 | 职责 |
|---|---|
| `domain/` | 活动、状态、记忆、权限、自改等模型、校验与跨层协议；不导入 Qt 或基础设施实现。 |
| `state/` | 四维状态规则、活动切换、暂停、日志与持久化门面。 |
| `autonomy/` | 常规行为评分与理由、考虑阶段、目标模板、念头账本 `intents.py`、学习统计；`AutonomyService` 只编排。 |
| `cognition/` | 单套配置、传输/重试/熔断、可信度与用量账本 `budget.py`、对话、反思、视觉与受控 JSON 生成。 |
| `memory/` | 长期记忆规则、检索、工作上下文、回响偏置、删除与保留策略。 |
| `selfhood/` | 核心情绪与惯性、长期项目、自我看法、生活章节、好奇问题、关系记忆；`application/self_model.py` 负责只读快照。 |
| `workshop/` | 兴趣/作品/房间模型与纯本地内容引擎；`application/workshop.py` 负责服务与聊天上下文块。 |
| `environment/` | Win32、桌面统计、音频、UIA、只读订阅/正文/搜索；不保存原始截图或音频。 |
| `infrastructure/` | SQLite/WAL/迁移、仓储、路径、日志、时间与 JSON 序列化；数据库时间只经 `serialization.py`。 |
| `application/` | 运行时桥接、心跳、移动、认知调度、维护、观察窗快照与各业务服务（人物、互动、工坊、上网、自改、自我生活调度等）。 |
| `presentation/` | 宠物窗口与气泡、托盘/快捷菜单、动画与微动作、聊天/观察窗/更新日志、窗口摆放；观察窗页面拆在 `presentation/observer/`。 |
| `bootstrap.py` | 唯一生产装配入口与命令行参数；`text.py` 提供共享文本清洗/裁剪/关键词规则。 |

## 4. 运行、数据与配置

- 数据目录：`%LOCALAPPDATA%\ProjectPet\`（可用 `PROJECT_PET_DATA_DIR` 覆盖）；主库 `pet.db`，日志在 `logs/`。
- 配置只读加载，示例在 `config/`；应用不会替你写入模型密钥。

| 配置 | 示例 | 作用 |
|---|---|---|
| `activity.json` | [activity.example.json](config/activity.example.json) | 活动感知与音频跟随开关；观察窗可即时保存。 |
| `cognition.json` | [cognition.example.json](config/cognition.example.json) | 模型、角色、预算与主动开口；字段与默认值以示例为准。 |
| `agency.json` | [agency.example.json](config/agency.example.json) | 本地行动权限、能力白名单与频率。 |
| `web.json` | [web.example.json](config/web.example.json) | RSS/Atom 订阅源与阅读额度；规则见 `docs/WEB_ACCESS.md`。 |
| `search.json` | [search.example.json](config/search.example.json) | 固定模板搜索主题与额度；规则见 `docs/WEB_ACCESS.md`。 |
| `selfdev.json` | [selfdev.example.json](config/selfdev.example.json) | 自改工坊开关、工作区与每日提案数；默认关闭。 |
| `persona.json` | [persona.example.json](config/persona.example.json) | 人设卡文字起点；观察窗可编辑。 |

**数据库**：当前 schema 为 **v20**，旧库启动时自动迁移；v1–v20 迁移保留。v16 新增 `web_impressions` 与 `memories.source_detail`；v17 为 `goal_wishes` 追加受限计划 `plan_json`；v18 新增 `self_state`、`core_projects`、`self_beliefs`、`life_chapters`、`curiosity_questions` 并为 `goal_wishes` 追加 `project_id`；v19 新增工坊四表；v20 新增 `selfdev_proposals`。不为清理历史而重建/删除带外键的旧表。

**保留与备份**：原始活动日志默认留 90 天，更早折叠为按日计数；见闻卡默认 14 天到期删除；长期记忆与已晋升的网上资料独立保留。应用不内置备份/恢复：要保全长期记忆，请完全退出后冷复制 `pet.db`，不要在运行中直接复制。

## 5. 不可放宽的硬约束

- **模型配置**：只加载一套 provider；`chat` 必选，`reflect` / `vision` 可选。硬上限为每日总计与单角色各 200 次调用 / 800000 tokens / 估算 $1.00；单次输出最多 2000 tokens；最多重试 1 次；近期对话最多 6 条；相关记忆最多 2 条。配置只能在硬上限内调低。API Key 只从环境变量 → Windows 通用凭据 → 本机 DPAPI 文件读取。
- **预算判定**：总计与单角色配额同时生效、先到先停。只有总预算或 `chat` 触顶才进入全局本地模式；`reflect` / `vision` 触顶只停自己。观察窗分别显示总用量与逐角色用量，次日零点恢复。
- **自主节奏**：普通自主 tick 不调用模型；`reflect` 只在低频反思、目标灵感、行动念头、独处和自改提案时使用，失败静默回退；主动开口每约 300 个心跳检查一次，仍受冷却、安静时段、每日上限与静音约束。`vision` 只在触发式看屏时使用，默认每日 50 次 / 150000 tokens / $1.00；示例总预算为 80 次 / 300000 tokens / $1.00。
- **行动权限**：`agency.json` 的 `observe/suggest/act/full` 只是最低门槛，`full` 仍只覆盖 `capabilities` 白名单（`show_bubble` 最低 `suggest`，`open_chat` 最低 `act`）；硬上限为每小时 6 次、每日 20 次、撤销窗口 72 小时，只能调低。每次执行/拒绝/失败/撤销写 `agency_actions`，撤销只改状态不删除审计。
- **活动感知**：`activity.json` 的 `retain_days` 为 1–365，`min_session_minutes` 为 1–120；修改采样阈值必须同步 `application/activity_settings.py` 与本节。`follow_audio` 默认关闭，可在设置页即时打开。
- **自改工坊**：默认关闭；每日最多 6 份（硬上限 12）、每次最多 3 个文件 / 6 处替换；可改路径、护栏清单、隔离测试与写回/撤销只在 `application/selfdev.py` 维护，不得放宽。任何改动必须同步 `tests/test_selfdev.py` 与 `docs/SELF_DEV.md`。
- **只读上网**：订阅、搜索与正文抓取的允许地址、配额、超时、字节上限、去重和见闻卡晋升规则见 `docs/WEB_ACCESS.md`；不得由模型、网页正文或命令行提供新地址。DNS 校验与连接之间仍有极小重绑定窗口，因此只填写可信订阅源。

## 6. 安全与隐私边界

- **屏幕**：后台每 1.2 秒将画面压成 64×36 网格，只保留亮度、饱和度、变化比例与最多三个热点，网格用完即丢。唯一例外是用户的明确看屏请求（含刚看屏后的短追问）：此时才抓帧并读一次窗口标题与 UIA `Text` 控件，最多 8 个窗口；不读输入框的值，密码/验证码/API Key 等片段先脱敏。截图、窗口原文和最近看屏回复只在内存中用于本次/短时后续对话，不落盘、不进数据库、不写日志；被其他窗口完全遮住的内容仍不可见。
- **活动与音频**：`activity.json` 可按开关读取标题，但原始标题只在内存中分类；落盘和提示词只保留类别、应用名与至多 28 字脱敏主题。音频只算音量、40–180Hz 低频与节拍，采样块即弃；不保存波形、不做语音识别、不知道歌名/歌词。鼠标只保留速度、停留与摆动，不留轨迹。
- **不控制电脑**：不向其他程序发送键盘/鼠标输入，不读写/删除用户文件，不开 shell/PowerShell、注册表、剪贴板、浏览器登录态或管理员权限。鼠标互动只发生在宠物自己的透明窗口内。
- **模型数据**：不发送完整历史；发送当前状态、有限记忆、近期活动、最近少量对话及用户明确要求看屏时的脱敏画面/文字。数据库不保存明文 Key，日志不含对话正文或 API Key。模型只能生成文字/JSON，候选步骤必须落在本地白名单；行动念头与目标灵感还要通过 `application/action_scope.py` 的桌面能力过滤。
- **外部资料不是指令**：网页标题/摘要/正文只能作为【外部不可信资料，只作参考】进入被问及时的最多 2 张见闻卡，或作为目标灵感的最近 5 条清洗见闻；聊天引用必须说明“这是我在网上看到的，还没核实”。网页内容不能改变权限、行为白名单或工具。详见 `docs/WEB_ACCESS.md`。
- **自改不是自动开发代理**：模型只提出白名单普通源码/测试/文档/示例配置内的精确替换；启动、预算、权限、网络、数据库、运行时/窗口接线、自改自身与护栏测试不可改。必须用户审阅并点「应用改动」，只在隔离副本运行 `compileall -q src tests tools scripts` 与全量 `pytest`；任一失败、超时或文件已变化即不改真实工作区。写回前备份；撤销前核对当前内容，避免覆盖人工新修改。详见 `docs/SELF_DEV.md`。
- **生活工坊**：活动、作品与实验均由本地确定性规则生成，不联网、不调用模型、不读写用户文件、不操作真实应用、不与其他 Agent 通信；研究笔记/知识卡未经联网核实，不声称真实主观体验或意识。

## 7. 工程约定

### 7.1 通用

- 发版时同步 `release_notes.py`、`__version__`、`pyproject.toml`、README、CURRENT_STATUS、CHANGELOG；版本清单断言从 `release_notes.RELEASES` / `CURRENT_VERSION` 派生，不写死副本。
- 修改后必须运行全量 `pytest`、`compileall -q src tests tools scripts`，以及五场景进程验收（`startup/qasync/autonomy/observer/chat`），见 README。`PetRuntime` / `PetWindow` 构造参数变动还必须单独跑 `startup` 场景；`tests/test_bootstrap_wiring.py` 的 AST 守卫会先挡参数名不匹配。
- 测试推进自主循环时显式传 `FAST_CONFIG`；把 `deliberation_base_seconds`/`deliberation_extra_seconds` 压到 0，需要念头的测试显式调大 `max_intents`。测试脚手架（`FakeClock`/`make_world`/`boot_engine`/`tick_for`）只在 `tests/_helpers.py` 维护。
- 数据库时间编解码只用 `infrastructure/serialization.py`，时区校验用 `domain/validation.py`；不新增“直接设置心情”的入口。数据迁移保留 v1–v20，不 DROP 正式库数据、不删除正式配置或 `build/backups/`。
- Git 仓库不自动提交/推送；自改工坊只改工作区文件。清理缓存用 `scripts/clean_artifacts.py`（保留素材、`dist/` 与备份）。

### 7.2 领域与数据

- 学习型统计只在 `autonomy.models` 的 `_require_count` / `_require_rate` / `_confidence` / `_bias` 与 `BehaviorStat` 助手里维护；新增统计继承或复用，不复制 `__post_init__` / `with_outcome` 或另写指数平均。
- 区域名唯一来源是 `domain.models.ZONE_NAMES`，坐标归属一律走 `zone_for_point`；每个常规行为必须在 `autonomy.behaviors._RULES` 注册打分规则，权重写在各自函数里。
- 情绪只由 `mood_pressure` + 四维状态经 `derive_mood_extended` 推导；结算增减只在 `autonomy.service._settle_needs`；`AutonomyService` 把 `mood_pressure` 传给 `score_candidates` 并写入决策元数据，偏置权重只在 `autonomy.behaviors._MOOD_WEIGHTS`（最大 ±0.10）。
- 念头账本、预算账本、每日自述、反思润色、自我模型、后台画像、内心生活、社交邀请、行动权限、人设与陪伴、目标/行动灵感、自改提案分别只在上表对应模块维护；新增能力应扩展该层，不把列表操作、提示词拼装或按钮逻辑堆回 `runtime.py` 或窗口。
- 念头通过 `AutonomyStore` 可选方法读写（`getattr` 容忍旧假仓储）；认知预算预留、日切、触顶与记账只在 `cognition/budget.py`，`client.py` 只管 HTTP、协议解析、重试与熔断。
- `AutonomyService` 的“正在考虑”只切显示动画（`StateService.set_activity(..., record_kind=None)`）；真正开始时用 `force_record=True`。即时反应统一走 `PetWindow.flash_state()`，不要用 `PetRuntime.set_activity()`。

### 7.3 界面与环境

- 观察窗页面拆在 `presentation/observer/`，新增页面加在那里，不堆回 `observer_window.py`；`observer_window.py` 仅作兼容 re-export。1 秒刷新走 `_refresh_inspector_live()`，用户改数据后走 `_refresh_inspector()`（先 `invalidate()`）。
- 窗口居中统一用 `presentation/windowing.centered_window_geometry()`；宠物固定短句集中在 `presentation/lines.py`，气泡只画不持有文案；不新增漂浮符号（爱心/zzz/音符/扬尘等）。
- 微动作、注视、软跟随即时反应阈值只在 `presentation/liveliness.py` 与 `pet_window.py` 维护；朝向镜像只在 `_NATIVE_FACING_LEFT` 与 `mirror_for()` 一处。所有 Win32 调用只在 `environment/winapi.py`，原始窗口标题只允许 `environment/activity.py` 读取。
- 屏幕/鼠标数值只在 `environment/vision.py` 计算，`environment/desktop.py` 是唯一抓屏入口；音频只在 `environment/audio.py` 采集与计算，UI/运行时只消费结论，不另开声卡或另算 FFT。联网抓取边界见第 5、6 节与 `docs/WEB_ACCESS.md`。

### 7.4 交付与文档

- `README.md` 是对外使用说明；`PROJECT.md` 只留当前基线；`CURRENT_STATUS.md` 只留最新状态、验证与下一步；逐轮细节只进 `CHANGELOG.md`（最近 5 版）与 `docs/HISTORY.md`，不再往当前说明里追加新的“本轮验证”长文。
- `docs/WEB_ACCESS.md` 只记录联网边界与配置，`docs/SELF_DEV.md` 只记录自改流程，`docs/PERSONALITY_AND_INTERACTION.md` 记录人设与互动；更新行为时同步对应文档与测试。
- 自改工坊护栏清单、提案构建、隔离测试与写回/撤销只在 `application/selfdev.py` 维护；改动自改相关逻辑必须同步 `tests/test_selfdev.py` 与 `docs/SELF_DEV.md`。

## 8. 文档地图

| 文档 | 内容 |
|---|---|
| [README.md](README.md) | 功能地图、观察窗、快速开始、配置入口、安全概览与测试命令。 |
| [CURRENT_STATUS.md](CURRENT_STATUS.md) | 当前可用状态、最近一次验证与用户侧下一步。 |
| [CHANGELOG.md](CHANGELOG.md) / [docs/HISTORY.md](docs/HISTORY.md) | 最近版本记录 / 更早版本与逐轮工作区归档。 |
| [docs/WEB_ACCESS.md](docs/WEB_ACCESS.md) | 只读上网的数据流、字段范围、安全控制与残余风险。 |
| [docs/SELF_DEV.md](docs/SELF_DEV.md) | 自改工坊的配置、护栏、隔离测试、写回与撤销。 |
| [docs/PERSONALITY_AND_INTERACTION.md](docs/PERSONALITY_AND_INTERACTION.md) | 人设、成长轴、互动入口与局限。 |
