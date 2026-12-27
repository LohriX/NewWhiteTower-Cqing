# Project Pet 项目基线

> 当前版本：**0.31.0（阶段 27，屏幕理解）**
> 本文只描述当前真实目标、边界与架构。日常进度见 `CURRENT_STATUS.md`，最近版本见 `CHANGELOG.md`，更早历史见 `docs/HISTORY.md`，应用内更新日志数据源为 `src/project_pet/release_notes.py`。

## 1. 项目目标

Project Pet 是一只持续运行在 Windows 桌面上的本地优先宠物个体，而不是必须等待指令的聊天窗口。

它应具备：

- 自己的活动节奏、精力与好奇心；
- 自己创建并推进的小目标；
- 对行为结果的学习与行为连续性；
- 从经历中提炼、检索并长期保存的记忆；
- 有惯性的核心情绪、长期核心项目、可被经历修正的自我看法、带引用的生活章节、自主好奇与关系记忆；
- 偶尔主动与用户互动，但保持安静、有分寸；
- 可选的低频 LLM 表达与简短对话，普通自主循环完全不需要 LLM。

## 2. 核心原则

1. **自主性优先于操控性**：普通心跳由本地引擎决定观察、探索、工作、休息、计划、庆祝、反思、睡眠等行为；用户可暂停、恢复、拖动或关闭。
2. **宠物有自己的生活**：不会因为用户不发指令就停住；用户聊天是可选交互，不是驱动循环的前提。
3. **低打扰**：主动开口受本地冷却、安静时段、每日上限与静音约束。
4. **经历会留下痕迹**：活动日志、目标经历、长期记忆、行为统计与回报修正共同维持连续性。
5. **LLM 是可选表达层**：只用于用户主动发起的简短对话和低频主动开口；失败、缺 Key、预算耗尽时自动保持本地生活。
6. **低 Token**：硬性每日调用/Token/费用上限，配置只能调低；单次回复和上下文都有硬上限。
7. **本地与可审计**：数据保存在本机 SQLite；后台不保存截图、不控制键鼠、不读写用户文件，不执行模型给出的任意指令。只有用户明确要求看屏时，才在内存里生成截图与窗口文字并直接交给可选视觉模型，用完即丢。宠物自己的白名单动作走 `AgencyPolicy`，每次执行/拒绝/撤销都落库并可撤销。自改工坊只生成受限文本替换提案，必须由用户确认，且由本地执行器在隔离副本编译与全量测试通过后才写回白名单内的源码/文档。
8. **简洁优先**：不为一次性验收、历史归档或控制欲保留复杂 UI 与代码。
9. **自我连续性来自真实事件**：情绪、项目、信念、章节与关系记忆都由本地状态和可追溯事件驱动；模型只能提出待校验的念头/问题/项目，不能凭提示词宣称拥有意识或改写事实。

## 3. 当前交付范围

### 保留

- 透明置顶宠物窗口、七状态动画、托盘、右键菜单、拖动与位置恢复；
- 桌面气泡：宠物在自己身边说出行为开始、失败、完成目标与"你回来了"；
- 四维内部状态：精力、好奇心、社交需要、注意力完整度；
- 活动日志归档：默认保留 90 天原文，更早的折叠为按日计数；
- 运行时按职责拆分为移动控制、认知调度、维护任务三个协作对象；
- 本地自主循环：状态演化、候选评分、十二类行为、分钟级时间尺度与行为内阶段、失败与迟疑、八类目标模板与近期轮换、后台模型目标灵感与行动念头、模型愿望与受限步骤消费、步骤推进、放弃目标、情境化学习、记忆回响、时段位置偏好、重启接续；
- 用户在场感知：只读取系统空闲时长与前台窗口类别，驱动作息与观察倾向；
- 屏幕与窗口感知：64×36 亮度网格算出的亮度、饱和度、变化比例与动静态热点（网格用完即弃）+ 前台窗口矩形，驱动"陪你工作/该睡了/去围观"的取舍；
- 系统音频感知：WASAPI 回环只算音量、40–180Hz 低频与节拍，采样块用完即弃；视频/音乐场景下驱动轻微身体律动，不录音、不识别歌名、不上传；
- 触发式屏幕理解：只有用户明确说“看看这个/看看屏幕/读一下上面的字”时，才抓取截图并读一次窗口标题与可访问文本，交给可选 vision 角色；不后台截屏、不落盘、不写日志，用完即丢；
- 鼠标感知：软注视跟随（520px 内、最多 3 像素位移 + 5° 倾斜；赶路/拖动时暂停，朝向迟滞 0.18），并按同一节拍采样速度、停留与来回摆动程度；
- 可见的思考过程：候选算完后先进「正在考虑」（1.6–5 秒，分差越小停越久），难分时按概率改选第二名；考虑期间只切显示动画、不创建行为，因此不污染决策历史；
- 理由由评分组件推导：桌面上那句话来自 base/user/goal/learned/context/echo/intent 与精力、时段、好奇心的真实取值，说法与数字同源；
- 念头：被打断的行为记成 `intents`（最多 3 件、存活 45 分钟、跨重启保留），做成即划掉、过期即放下，重新去做时说明"还没弄完"；
- 关切行为 `check_user`：你在同一件事上连续超过 45 分钟且有活动信号时，形成"想过去看看你"的念头并走过来（90 分钟冷却，受活动感知开关约束）；
- 微动作层：6–15 秒级张望/伸懒腰/瞄一眼/打哈欠，只切不到 2 秒的显示动画，拖动或赶路时不插嘴；心情只改呼吸快慢/幅度、眨眼间隔与走路步频（`liveliness.BodyTempo`），不新增动作；
- 实时互动：靠近转头看、悬停偶尔说话、短按算被摸、连摸分三档、被拖动先愣后抗议；只影响它自己的显示与状态，不向其他程序发送输入；
- 气泡快捷互动：宠物说话时气泡最多 3 个按钮（摸摸 / 好呀 / 等会儿），不用打开聊天窗就能回应；
- 自我连续性：`SelfModelService` 只读当前行为、最近完成/失败收据（含原因）、未完成念头、每日自述、今日互动与未回应的主动消息，生成有界 `SelfSnapshot`；聊天与主动开口都引用它，观察窗有“它现在怎么想”；
- 自主生活工坊：`PLAY/CREATE/STUDY/TIDY/REMEMBER` 完成时产出本地小游戏、创作、研究笔记、实验报告或房间整理；兴趣线索带问题、笔记、阶段、好奇/熟悉/无聊度与重访时间；作品自动进入收藏与房间，观察窗「生活工坊」展示兴趣轨迹、活动、作品、像素画与房间画布；
- 后台用户画像：`UserPortraitService` 不靠用户回答，从既有活动会话与当前会话派生“最近七天常在哪、深夜天数、反复出现的主题”；默认 5 分钟最多重算一次、会话结束时立即重算，不抓屏、不新增采集、不调用模型、不新增表；
- 内心生活：`InnerLifeService` 由精力、今日重复行为、未完成念头、目标进度、用户活动、后台画像、离开时长、用户刚说过的话与已学得的偏好触发 19 类念头，偶尔说出口；4–10 分钟一次、每小时 3 条、每日 8 条，同规则 90 分钟冷却，跨重启由 `inner_thought` 事件续上；0 token，不调用模型；
- 观察式提问与回答记忆：注意到“常在哪/深夜/反复看什么”后自然问一句（同类最多两次、间隔 3–4 小时，不追问）；问句落 `inner_question`，用户 90 分钟内的聊天消息落 `inner_answer`，自我连续性可引用“你上次回答我…”，但不会在用户没回答时假装知道；
- 主动社交邀请：社交需要、在场、静音与持久化冷却共同决定；气泡带「聊两句 / 有点忙 / 等会儿」，本地 0 token；点「聊两句」才打开聊天窗；
- 气泡回应闭环：点任一气泡按钮都会清除“等回复”与忽略计数，避免把已经回应算成冷落；
- 行动权限：`agency.json` + `AgencyPolicy` + `AgencyService`；四级 observe/suggest/act/full、能力白名单、每小时/每日上限、可撤销审计；`full` 也只覆盖白名单，不含键鼠/任意文件/shell；
- 最小权限只读上网（可选、默认关闭）：`web.json` 白名单内最多 8 个 HTTPS RSS/Atom 源；连接前拒绝非公网地址、不跟随重定向、不带 Cookie/凭据、限制超时与响应字节、拒绝 DTD/实体；先抽标题/摘要，感兴趣时校验 HTTPS 公网链接并读取单篇正文摘录（不跟随跳转、不执行脚本，链接不落库）；所选清洗标题/摘要存入本地活动日志供「上网搜索」页展示，随日志保留期清理；
- 网上见闻卡（v16，默认 14 天）：每次成功搜索或订阅阅读只把最靠前的一条标题/摘要写入 `web_impressions`（查询/来源、主题、时间、到期、来源事件号）；过期在本机删除。聊天只在问到最近上网或提到相关话题时，最多取 2 张作为【网上见闻｜外部不可信资料，只作参考】注入；气泡或上下文展示后 30 分钟内的回应/认可，或同主题第二次出现，才晋升一条标有 `source_detail="网上资料（未核实）"` 的长期记忆，并合并来源事件号；网页内容永不作为指令、不可改变权限；模型无工具通道，正文深读仅由本地兴趣与安全校验触发；
- 固定模板只读搜索（可选、默认关闭）：`search.json` 只配置兴趣主题，本地四个句式生成查询，唯一端点是必应中文 RSS 搜索；先读结果标题/摘要，兴趣足够时只对第一条结果按受控规则读取正文摘录；结果标题/摘要存入本地活动日志供页面展示，并仅以最靠前的一条生成有时效见闻卡（其余结果不进入记忆或提示词）；独立次数/冷却/审计，结果与外网源同样按不可信资料处理；
- 订阅去重与多样源（2026-12-26 第八轮）：`WebReadingService` 从最近 240 条 `web_read` 元数据与进程内记录汇总已读标题，按空白/标点/大小写归一化后跳过；同源内重复标题只保留一条，只在未见过的条目里随机选择。源可连接但全是已读时不算故障，继续下个未退避源；一轮最多尝试 4 个源，全部已读记 `web_read_failed`（`no_unseen_items`）且不重复展示；成功后游标移到该源之后。阅读见闻卡的 `topic_key` 改为基于文章标题（超长时加 SHA-1 短摘要并限制在 160 字符内），同源不同文章不再误晋升；`WebImpressionService.list_active` 对历史同标题重复卡按最新一张去重展示，不删除旧卡，仍随 14 天到期清理。示例与本机 `web.json` 配置 8 个实测可读混合源、每日最多 24 次阅读；
- 自改工坊（v20，2026-12-27）：聊天识别改代码/改功能/改界面/改文档意图后，用 `reflect` 角色两阶段生成受限 JSON 精确替换提案；默认每日最多 6 份（硬上限 12）、每次最多 3 个文件与 6 处编辑。本地校验路径白名单、护栏清单、唯一匹配后保存为待确认提案；只有用户点「应用改动」才在临时隔离副本运行 `compileall` 与全量 `pytest`，全部通过才备份原文件并写回，失败/超时/文件已变化则不改真实工作区；应用后可核对撤销。观察窗在「设置与项目」工作区中提供「自改工坊」子页；不自动 commit/push，不安装依赖，不给模型 shell 或通用文件写权限；
- **目标灵感与心情上网（2026-12-26 增量，第四轮调整）**：`application/goal_ideas.py` 在配置 `reflect` 角色时结合状态、性格、生命上下文、近期目标与最多 5 条成功上网的清洗见闻，后台生成 1–2 个不重复候选目标（步骤必须属于本地 `Behavior` 白名单）；合法候选写入 `goal_wishes.plan_json` 与 `project_id`，自主引擎逐条消费，模型失败/超预算/格式不合法回退本地模板；默认冷却 35 分钟、待用达 2 个暂停，不要求用完预算。上网默认软上限 16 次阅读 + 4 次搜索，冷却到点后由 `web_mood.WebMoodGate` 按心情/精力与核心情绪决定是否出发，不强制用完。
- **模型行动念头（2026-12-26 第五轮）**：`application/action_ideas.py` 复用 `reflect` 角色，结合状态、性格、生命上下文、当前目标、最近经历/对话与已做候选，生成 3–4 个具体行动候选（映射到 13 种常规 `Behavior` 白名单，含新增 `web_search`；标签/理由/信心严格校验）。`application/action_scope.py` 为行动念头与目标灵感提供同一份桌面能力边界：它只是屏幕里的桌宠，不能离开屏幕、碰现实物品、操作真实应用/文件或替用户做事；现实动作候选会被本地过滤。`AutonomyService` 将其合并进本地评分：同一行为只保留一个，加 `idea = 0.06 + 0.10 × confidence` 有界分项（最大 0.16），选中后消费；观察窗显示具体候选名与“自己刚想到的行动念头”。选中 `web_search` 时，运行时触发一次内置固定搜索与正文阅读：只跳过普通冷却，仍受启用开关、每日上限与固定端点约束，不打开真实浏览器、不访问任意网址。失败/无模型/预算不足回退本地候选；不新增数据库迁移。
- 拖动手感：窗口位移 12ms 节流，拖动期间冻结呼吸/眨眼/逐帧动画，松开后恢复；
- 用户活动感知：把前台窗口归为写代码/命令行/看视频/开会等类别，输出类别 + 应用名 + 至多 28 字主题；
- 媒体上下文：视频/音乐窗口的脱敏主题以「正在看视频「…」/正在听音乐「…」」进入聊天和活动评论；仍不读取视频画面或音频内容；
- 活动会话与回忆：`user_activity_sessions` 保存会话，按天按类汇总成长期记忆（阶段纪要），观察窗有「你在做什么」卡片；
- 观察窗（4 个顶层工作区 / 7 个页面）：顶层只保留「决策与成长」「生活与探索」「记忆与足迹」「设置与项目」；`presentation/observer/workspace_page.py` 的分段工作区在同一顶层页内切换子页，不重建或删改原页面。生活与探索 = 生活工坊（兴趣轨迹、作品收藏与房间）+ 上网搜索（最近 80 条搜索/阅读的查询、标题摘要、成功失败与软额度，兼容只有标题的旧记录）；记忆与足迹 = 长期记忆 + 行动日志（真实聊天消息与活动事件按时间合并，含“对话消息”筛选）；设置与项目 = 设置与帮助（只读模型配置、角色用量、人设与互动、六步手册）+ 自改工坊（待确认提案、diff 与隔离测试结果）。`select_tab` 保留全部旧语义键并新增 `life` / `records` / `settings_project`，旧整数序号 4/5/6 也兼容到上网 / 生活工坊 / 自改工坊；
- 聊天窗口：用户发起的简短对话、主动消息、未读提示、主动沟通静音；
- 长期记忆：规则提炼、去重/替代、FTS 检索、工作上下文、手动删除、按条定时删除、按类型全局保留策略；
- 更新日志窗口与版本契约；
- Windows 桌面快捷方式；
- 单套可选 OpenAI-compatible 认知配置与低频主动开口；
- PyInstaller Windows x64 便携包脚本。

### 已移除

- 应用内 SQLite 在线备份、备份校验、排定恢复与观察窗备份卡；
- 多供应商增删改、模型发现/刷新/显式替换、角色/单价编辑与凭据写入界面；
- 自动反思与受控目标建议、对话后的候选记忆抽取；
- 真实供应商联网验收工具 `live_provider_check.py`；
- 观察窗遗留的装饰性 `ui_kit.DataStreamRail` 轨道（已无界面使用）；
- 历史阶段报告与旧构建/截图/旧发布包。

正式数据库、正式 `cognition.json` 和 `build/backups/` 中的外部历史安全副本均未删除。

## 4. 架构

```text
桌面/时间/屏幕/鼠标坐标/在场信号
        │
┌───────▼──────── Presentation ────────┐
│ PetWindow / SpeechBubble / PetTray   │
│ QuickMenu（桌宠与托盘共享快捷菜单）   │
│ Animation / InspectorWindow          │
│ ChatWindow                           │
│ ChangelogWindow / observer_style     │
└───────┬──────────────────────▲───────┘
        │ Qt 信号               │ 快照/日志
┌───────▼──────── Application ─────────┐
│ PetRuntime / AsyncHeartbeat          │
│ PetMotionController                  │
│ CognitionScheduler / Maintenance     │
│ InspectorService / ChatSnapshot      │
│ CognitionSettingsView                │
└───┬──────────┬──────────┬───────┬────┘
    │          │          │       │
 State      Autonomy    Memory   Cognition（可选）
    │          │          │       │
    └──────────┴──── Domain/Ports ─┴──── Infrastructure
                        SQLite / FTS / paths / logging
```

- 单向依赖：`presentation → application → state/autonomy/memory/cognition → domain/ports → infrastructure`。
- `bootstrap.py` 是唯一组装入口。
- `AutonomyService.tick` 不导入、不调用认知层。
- `CognitionService` 只读取状态、自主视图、记忆与生活工坊的只读快照（`WorkshopService.prompt_block`），不直接改写记忆或自主目标。
- `AgencyService` 只执行白名单本地动作；模型没有工具调用通道，不能借它执行任意指令。自改工坊也只在用户确认后，由本地执行器应用受限精确替换，不执行模型给出的命令或 URL。
- `environment/web.py` 是唯一的只读联网抓取实现；它只接受显式的 `FeedSource`，自身不读取用户目录。`environment/search.py` 只负责固定模板、固定必应端点与查询校验；`application/web_search.py` 负责 `search.json`、主题选择、独立配额/审计/退避。`web_reading.py` 与 `web_search.py` 都不依赖 Qt、模型或浏览器；`application/web_autonomy.py` 由运行时注入任务调度器，统一管理两个后台任务、非强制气泡与退出取消。
- `selfhood/` 是自我连续性的领域层：`models.py` 定义 `CoreAffect`、`CoreProject`、`SelfBelief`、`LifeChapter`、`CuriosityQuestion`、`SelfOperational` 与统一只读 `LifeContext`；`appraisal.py` 负责情绪目标、惯性混合与事件余波；`service.py` 负责项目推进、信念修正、章节生成、关系记忆提取、独处结果落库与好奇查询。`infrastructure/selfhood_repository.py` 只做 SQLite 映射，`SQLiteStateStore.selfhood` 暴露仓储。`application/solitude.py` 与 `application/self_life.py` 分别承载低频独处模型调用与后台任务调度；`runtime.py` 只保留编排。
- `environment/winapi.py` 是唯一直接调用 user32/kernel32 的地方；`presence`/`screen`/`activity` 都只消费它。
- 窗口标题只允许 `environment/activity.py` 读取；原始标题只在内存中参与一次性分类，落盘与提示词里只出现脱敏后的短主题（≤28 字，去掉网址、邮箱、绝对路径与长数字串）。

### 4.1 模块职责

| 模块 | 职责 |
|---|---|
| `domain/` | 活动、情绪、内部状态、行动权限等级/能力/审计模型、自改提案/改动/状态模型、接口协议 |
| `state/` | 精力/好奇心规则、活动切换、暂停、日志与持久化 |
| `autonomy/` | 十二类行为评分（含情境偏置、记忆回响、念头加成、情绪惯性与用户信号）、考虑阶段与改主意、理由推导、八类目标模板与近期轮换、模型目标灵感与受限步骤消费、步骤推进、两套学习、时段位置偏好、跨重启接续；`intents.py` 独立持有念头生命期、关切冷却与兼容存取，`AutonomyService` 只编排决策 |
| `memory/` | 长期记忆规则、检索、工作上下文、行为回响（只读小幅偏置）、删除/定时删除/保留策略 |
| `selfhood/` | 自我连续性领域层：核心情绪与惯性、长期核心项目、可修正自我看法、带引用的生活章节、自主好奇问题、关系记忆提取与统一 `LifeContext`；不调用模型、不执行动作 |
| `workshop/` | 自主生活工坊领域层：兴趣线索、活动、作品与房间物品模型；纯本地引擎生成 2048/数独/扫雷/迷宫、像素画/小诗/故事/知识卡/角色/旋律、迷宫与纸飞机模拟实验、房间装饰；不联网、不调用模型 |
| `environment/` | 屏幕矩形、探索区域与时段位置偏好输入、窗口位置归一化、只读桌面线索、在场感知分类、屏幕视觉结论与鼠标轨迹；`web.py` 为受控 RSS/Atom 只读抓取与清洗，`search.py` 为固定模板/固定端点的只读搜索 |
| `environment/vision.py` | 屏幕统计与鼠标轨迹的唯一实现：亮度/饱和度/变化/热点、场景归类、鼠标速度与摆动度；零 Qt 依赖，纯函数可直接测试 |
| `environment/audio.py` | 系统回环音频的唯一入口：后台线程采集、音量/低频/节拍计算；不保存波形、不做语音识别、失败静默降级 |
| `environment/winapi.py` | Windows 只读窗口 API 的唯一封装：空闲时长、前台句柄、类名、进程名、标题、窗口矩形；失败一律 `None` |
| `environment/activity.py` | 用户活动分类（类别表、应用表、标题规则、主题脱敏）+ 内存态会话拼装 `ActivityTracker` |
| `cognition/` | 单套配置、OpenAI-compatible 客户端（只做传输/重试/熔断）、`budget.py` 的 `UsageLedger`（每日预算预留、自动本地模式与用量记账）、简短对话、主动开口、可选的 `reflect` 低频反思角色与触发式 `vision` 看屏角色 |
| `application/` | 运行时桥接、心跳、移动控制、认知调度、维护任务（记忆维护/日志归档/用户活动汇总/资源采样）、观察窗快照 `inspector.py` 与上网视图 `web_observer.py`、聊天快照、只读设置摘要、实时互动控制器、自我连续性 `self_model.py`、后台用户画像 `user_portrait.py`、内心生活 `inner_life.py`、本地社交邀请 `social_bids.py`、行动权限 `agency.py`、只读上网 `web_reading.py`/`web_search.py`/`web_observer.py`/`web_autonomy.py`/`web_interest.py`、对话成长 `conversation_growth.py`、目标灵感 `goal_ideas.py`、独处思考 `solitude.py`、自我生活调度 `self_life.py`、心情闸门 `web_mood.py`、自主生活工坊 `workshop.py`、自改工坊 `selfdev.py`（意图识别、两阶段提案、路径/片段校验、隔离编译与全量测试、备份写回与撤销）、用户活动服务、微动作控制器、每日自述、日终反思 |
| `infrastructure/` | SQLite/WAL/migrations、仓储（含 `agency_actions` 审计、`selfhood_repository.py`、`workshop_repository.py` 与 `selfdev_repository.py`）、路径、日志 |
| `presentation/` | 宠物、气泡（可带快捷按钮）、说话文案表 `lines.py`、托盘、动画、微动作 `liveliness.py`、观察窗（四个分段工作区，含“内在生活与自传”卡片、「生活工坊」「自改工坊」等子页）、聊天、更新日志、窗口摆放入口 `windowing.py` |
| `release_notes.py` | 版本号与更新日志唯一数据源 |

## 5. 运行与数据

- 运行数据：`%LOCALAPPDATA%\ProjectPet\pet.db`（可用 `PROJECT_PET_DATA_DIR` 覆盖）。
- 日志：同目录 `logs/`。
- 配置：`%LOCALAPPDATA%\ProjectPet\cognition.json`，或用 `PROJECT_PET_COGNITION_CONFIG` 指向其他文件。
- 用户活动感知配置：同目录 `activity.json`，可用 `PROJECT_PET_ACTIVITY_CONFIG` 覆盖；文件缺失或损坏时按默认值运行。
- 行动权限配置：同目录 `agency.json`，可用 `PROJECT_PET_AGENCY_CONFIG` 覆盖；缺失时用保守默认（suggest、只允许气泡）；坏配置回退默认并在日志里说明。
- 只读上网配置：同目录 `web.json`；缺失或 `enabled=false` 时完全离线，坏配置或含非公网源时只关闭联网并在日志说明；启用后首次心跳即可能访问白名单源，心跳不等待网络，退出会取消未完成请求。
- 固定模板搜索配置：同目录 `search.json`；缺失、坏配置或无主题时只关闭搜索。只有用户配置的主题可套用本地模板发往固定必应端点；与 `web.json` 各自计时、计数、错误隔离，启用任一不会放宽另一个的边界。
- 自改工坊配置：同目录 `selfdev.json`（`enabled`、可选 `workspace`、`max_proposals_per_day` 1–12），默认关闭；打包版找不到源码 checkout 时不可用。应用前备份写到同目录 `selfdev_backups/proposal-<id>-<时间>/`；可用 `PROJECT_PET_SELFDEV_CONFIG`、`PROJECT_PET_WORKSPACE` 覆盖。
- SQLite 保留 migrations v1–v20 以兼容旧数据；v7 为 `pet_state` 补 `social`/`focus` 两列（默认 50）并新增 `behavior_context_stats`、`zone_preferences` 两表；v8 为 `memories` 补 `valence` 并新增 `activity_daily_rollup`；v9 只新增 `user_activity_sessions` 一表（**不重建 `memories`**，避免在正式库上搬带外键的表）；v10 只新增 `intents` 一表；v11 为 `pet_state` 补 `mood_pressure` 并新增 `self_days` 一表；v12 重建 `llm_usage` 使 `role` 词表与 `LLMRole` 对齐为 `chat/reflect`，并把旧版 `memory/reflection` 历史行归并到 `reflect`（保留全部行与用量口径）；v13 新增 `agency_actions` 审计表（只追加，撤销只改状态）；v14 新增 `goal_wishes`，只存模型愿望的文字与模板键；v15 重建 `llm_usage`，加入 `vision` 角色；v16 为 `memories` 追加可空 `source_detail` 列并新增 `web_impressions` 见闻卡表（不重建 `memories`/FTS）；v17 为 `goal_wishes` 追加受限步骤计划 `plan_json` 列（默认 `[]`，旧愿望继续套用固定模板步骤）；v18 新增 `self_state`（单行情绪与游标）、`core_projects`（同时最多一个 active）、`self_beliefs`（最多 8 条生效）、`life_chapters`（按日唯一）、`curiosity_questions` 五表，并为 `goal_wishes` 追加 `project_id`（默认 0，旧愿望不绑定项目）；v19 新增 `workshop_threads`（兴趣线索）、`workshop_activities`（活动经过）、`workshop_artifacts`（作品与结构化 details）、`workshop_room_items`（房间陈列）四表；v20 新增 `selfdev_proposals`（自改提案、状态、diff、测试摘要与备份路径）一表，不重建旧表。
- 活动日志默认保留 90 天原文（`RuntimeMaintenance` 每小时检查一次），更早的折叠成 `activity_daily_rollup` 的（日期, 类型）计数；折叠后原文不可恢复，只保留数量。
- `goal_suggestions` 已从新建库移除；旧正式库仍保留这张历史表与已有 1 行记录，按"不删正式数据"原则不 DROP。
- 应用不再内置备份/恢复。需要保留长期记忆时，请先完全退出程序，再自行冷复制 `pet.db`；不要在运行中直接复制主库。

## 6. 可选认知配置

### 6.1 用户活动感知（`activity.json`）

```json
{
  "enabled": true,
  "read_titles": true,
  "comment": true,
  "follow_audio": true,
  "retain_days": 14,
  "min_session_minutes": 15
}
```

规则：

- `enabled=false`：完全不采样活动，只保留原有空闲时长判断；
- `read_titles=false`：不读窗口标题，只按进程名归类（能力退回阶段 12 的粒度）；
- `comment=false`：关掉"评论你在做的事"的短句；
- `follow_audio=false`：完全不启动系统回环音频线程，宠物不跟声音动；默认关闭，可随时在设置页打开；
- `retain_days` 只能调低存储时长（1–365），`min_session_minutes` 决定多长的活动才值得记一笔（1–120）；
- 观察窗「设置与帮助」里可直接修改并保存，保存后立即生效，不需要重启。

### 6.2 认知配置（`cognition.json`）

文件不存在或 `enabled=false` 时，桌宠完全本地运行。

```json
{
  "enabled": true,
  "daily_call_budget": 80,
  "daily_token_budget": 300000,
  "daily_cost_budget_usd": 1.0,
  "recent_message_limit": 6,
  "providers": {
    "primary": {
      "base_url": "https://api.example.com/v1",
      "label": "示例模型",
      "protocol": "openai_chat",
      "api_key_env": "PROJECT_PET_LLM_API_KEY",
      "credential_target": "ProjectPet:default",
      "timeout_seconds": 20,
      "max_retries": 1,
      "retry_backoff_seconds": 1.0,
      "circuit_failure_threshold": 3,
      "circuit_cooldown_seconds": 60,
      "input_price_per_million": 0,
      "output_price_per_million": 0,
      "json_mode": true
    }
  },
  "roles": {
    "chat": {
      "provider": "primary",
      "model": "replace-with-chat-model",
      "max_tokens": 320,
      "temperature": 0.6,
      "daily_call_budget": 30,
      "daily_token_budget": 60000,
      "daily_cost_budget_usd": 0.6
    },
    "reflect": {
      "provider": "primary",
      "model": "replace-with-chat-model",
      "max_tokens": 1000,
      "temperature": 0.4,
      "daily_call_budget": 4,
      "daily_token_budget": 4000,
      "daily_cost_budget_usd": 0.1
    },
    "vision": {
      "provider": "primary",
      "model": "replace-with-vision-model",
      "max_tokens": 400,
      "temperature": 0.2,
      "daily_call_budget": 50,
      "daily_token_budget": 150000,
      "daily_cost_budget_usd": 1.0
    }
  },
  "proactive": {
    "enabled": false,
    "quiet_start_hour": 22,
    "quiet_end_hour": 8,
    "cooldown_minutes": 180,
    "after_user_minutes": 30,
    "daily_limit": 2,
    "ignore_limit": 2,
    "ignore_window_minutes": 30,
    "mute_hours": 24
  }
}
```

规则：

- 只支持一套 provider；角色是必选的 `chat` 加可选的 `reflect` 与 `vision`。旧版多供应商/多角色 JSON 可读取，但只加载 `chat` 引用的 provider，其余忽略。
- 硬上限：每日 **200 次调用 / 800000 tokens / 估算 $1.00**（单角色最高 200 次 / 1 美元 / 80 万 tokens），单次输出最多 **400 tokens**，最多重试 **1 次**，近期对话最多 **6 条**，相关记忆最多 **2 条**。配置只能在硬上限内调整。示例配置仍为保守的 80 次 / 300000 tokens / $1.00，便于新用户低风险起步；当前本机 `cognition.json` 已备份后上调为总计 160 次 / 420000 tokens / $1.00（`chat` 40 次 / 100000 tokens、`reflect` 80 次 / 160000 tokens、`vision` 50 次 / 150000 tokens）。
- 普通自主 tick 的候选评分不调用 LLM；配置 `reflect` 角色时，后台目标灵感、独处思考与行动念头会在冷却到点时低频调用模型，失败自动回退本地规则或候选。用户每发一条消息只请求一次对话，不自动触发第二次记忆/反思调用。
- 预算按“总计 + 单角色”两层同时判定、先到先停：请求前把提示词估算计入角色剩余额度。只有总预算或 `chat` 角色触顶才进入全局本地模式；`reflect` / `vision` 触顶只关闭自身。观察窗「设置与帮助」分别展示总用量与各角色调用/tokens/费用及可用状态，夜晚零点恢复。
- 主动开口每 **300 个心跳**（约 5 分钟）才检查一次，且还受冷却、安静时段、每日最多 2 次、用户最近发言和静音约束。
- API Key 只读：环境变量 → 已有 Windows 通用凭据 → 本机 DPAPI 加密文件。界面不再写入或删除凭据。
- 总预算或 `chat` 耗尽时自动进入本地模式，次日恢复；`reflect` / `vision` 耗尽只停自己；会话失败不会中断本地自主循环。
- `reflect` 做几件低频事：把每日自述润色成第一人称的一句话、从当天事件里提炼最多 3 条长期记忆、留下一个最多 20 字标题 + 80 字描述的小愿望、独处思考、提出 3–4 个映射到本地白名单的具体行动候选，以及在自改工坊启用时为聊天里的改代码需求生成受限修改提案。愿望只能选本地模板键，**不能写步骤、不参与决策、不生成对话回复**；行动候选只影响标签与有界加分，不能新增行为或改变权限；其中 `web_search` 是既有内置搜索的显式入口，选中后只触发固定搜索与正文阅读，不打开真实浏览器。自改提案只允许白名单路径内的精确替换 JSON，必须经用户确认与本地隔离测试，不执行模型给出的命令或 URL；单次提案最多 2 次调用，并计入 `reflect` 与总预算。省略这个角色时整条反思链路（含愿望、独处、行动念头与自改提案）不存在，省下的配置也可以用 `{}` 占位（预算走兜底：4 次 / 4000 tokens / $0.10）；本机已把 `reflect.max_tokens` 备份后调到 2000 以容纳编辑 JSON。
- 反思每天最多触发一次（跨过本地零点后），失败、超预算或返回不可解析时静默回退到本地自述，不写错误气泡、不阻塞心跳。
- `vision` 只在用户明确说“看看这个/看看屏幕/读一下上面的字”以及刚看过屏后的“再看看/读一下”时使用：默认抓整屏，说到左/右/上/下/窗口时只裁该区域并保留原生分辨率（最宽 1920px）；说视频/播放/变化时抓 4 帧拼成连续画面；同时附带一次窗口标题与可访问文本（只读 Text 控件，不读输入框）。默认预算 **50 次 / 150000 tokens / $1.00**，并计入每日总预算（示例总上限 80 次 / 300000 tokens / $1.00；硬上限 200 次 / 800000 tokens / $1.00；当前本机总上限 160 次 / 420000 tokens / $1.00）。省略这个角色时，请求只会得到本地回复，不抓屏。

### 6.3 行动权限（`agency.json`）

```json
{
  "enabled": true,
  "level": "suggest",
  "capabilities": {
    "show_bubble": true,
    "open_chat": false
  },
  "limits": {
    "acts_per_hour": 6,
    "acts_per_day": 20,
    "undo_ttl_hours": 24
  }
}
```

规则：

- 等级 `observe / suggest / act / full` 是最低能力门槛；`full` 仍只覆盖 `capabilities` 白名单。
- `show_bubble` 最低 `suggest`；`open_chat` 最低 `act`；没有执行器的能力不再保留在枚举里。
- 硬上限：每小时 6 次、每日 20 次、撤销窗口最长 72 小时；配置只能调低，加载时夹取。
- 每次执行、拒绝、失败、撤销都写 `agency_actions`；撤销只改状态，不删除审计。
- 没有键鼠注入、任意文件读写/删除、shell、注册表、剪贴板或模型工具调用入口；模型只生成文字/JSON，唯一能触碰项目文本的是自改工坊经人工确认与隔离测试的受限提案。

## 6.2 人设成长与本地互动（工作区增量）

- **人设卡**：`application/persona.py` 的 `PersonaService` 读写 `%LOCALAPPDATA%\ProjectPet\persona.json`（`base_card`，最多 320 字，纯文本，允许示例/默认，不允许空卡）。观察窗「设置与帮助 → 人格与成长」保存后下一次聊天、主动说话和非 JSON 反思立即生效，不重置成长轴。提示词明确：人设卡是起点，不是固定台词，不能覆盖核心规则、真实性、权限或工具边界。
- **五条成长轴**：好奇探索、亲近社交、韧性坚持、玩心创造、条理秩序，从既有 `behavior_stats`、目标历史、状态和最近互动事件只读派生，不建第二套重复学习表；每条 0–100，初始 50，行为统计最多 ±16、近期互动最多 ±8。观察窗展示数值/描述/证据/最近影响；提示词只注入自然语言，不要求模型念数值。
- **自主行为影响**：`AutonomyService` 接入 `PersonaService.behavior_bias`，`score_candidates` 新增 `temperament` 分项，单项上限 ±0.10，与 `mood` 分项并列；理由表在正向达到阈值时补充“按我一贯的性子”。网页内容和模型文本不直接改五轴。
- **本地互动**：`application/companion.py` 的 `CompanionService` 负责快捷照顾（夸夸/零食/叫名字）、行为反馈、纸条、陪伴专注（15/25 分钟）与猜拳。宠物右键菜单、托盘菜单、观察窗「互动与陪伴」都可触发；运行时不调用 LLM、不访问网络、不触碰行动权限。
  - 夸夸：社交 +2.5、情绪 +0.10；零食：精力 +2、社交 +1、情绪 +0.14，每日上限 3 次（按 `quick_interaction(treat)` 当日日志计数）；叫名字：社交 +1、情绪 +0.04。
  - 行为反馈：`behavior_feedback(like/differ)` 只记录用户偏好并小幅影响性情；同行为同反馈 45 秒内不重复记账；不改写行为真实成败或可用权限。
  - 纸条：`leave_note` 保存唯一待读纸条到 `companion.json`（1–120 字）；可见且未暂停/未拖动的心跳至少 5 秒后发现一次，`note_read` 事件后写一条 `MemoryKind.FACT`、`source=user`、`source_detail=用户留下的小纸条` 的长期记忆并带该事件号。后放覆盖前一张。
  - 陪伴专注：暂停状态与自主活动、抑制自主气泡/邀请/微动作；到点或用户提前结束恢复（仅当是专注启动的暂停），不跨重启保留。
  - 猜拳：`rps_rock/rps_scissors/rps_paper` 气泡键，2 分钟内有效；本地随机结算并记录 `rps_played`，无长期积分。
- **旧文案修正**：聊天系统提示不再声称“不能访问网络”，改为“可以读配置的只读订阅源/固定搜索并引用网上见闻；不能操作电脑、读写文件、改代码或修改程序”。

## 6.3 自主生活工坊（v19，工作区增量）

- **定位**：把文档里的“有自己生活的数字生命”落成一条本地闭环：感知当前状态与兴趣 → 自主选择已有行为 → 行为完成时产出具体经历 → 作品与房间留下痕迹 → 兴趣线索更新 → 下次继续或换方向。它不是新增菜单，也不要求用户点击“开始探索”。
- **领域层**：`workshop/models.py` 定义 `InterestThread`、`WorkshopActivity`、`Artifact`、`RoomItem` 及阶段/类型/槽位枚举；`workshop/engine.py` 是纯本地、可注入随机种子的内容引擎，不碰数据库与界面。
- **兴趣轨迹**：13 颗种子覆盖深海热泉、土星环、迷宫寻路、像素画配色、2048 策略、小诗节奏、蚂蚁路线、数独排除、云与天气、旋律、自动化工具、纸飞机、海洋图鉴；首次种下 6 条。每条线索保存当前问题、下一个问题、笔记、阶段、好奇/熟悉/无聊度、研究/作品/重访次数、上次探索与重访时间。
- **无聊与重访**：最近在琢磨的线索无聊度达到 0.72 时，会标记为 `resting`、安排两天后再看，并换到另一条线索；`REMEMBER` 会优先翻出旧作品或旧线索，生成重访笔记并把线索推进到 `revisiting`。作品达到 4 件且熟悉度达到 0.55 时，这一阶段标记为完成，仍可被重访重新唤醒。
- **活动类型**：`PLAY` 实际模拟 2048（角落策略）、4×4 唯一解数独、5×5 扫雷、迷宫；`CREATE` 生成 8×8 像素画、小诗、小故事、知识卡、角色设定、旋律草稿；`STUDY` 生成研究笔记，实验类线索有概率做迷宫寻路或纸飞机机翼模拟实验；`TIDY` 添置与当前兴趣相关的房间装饰；`REMEMBER` 生成重访笔记。失败活动只记录经过与轻微无聊度上升，不生成作品。
- **作品与房间**：作品保存类型、标题、正文、结构化 `details_json`（像素网格/调色板、棋盘、实验数据等），自动摆进墙上/书架/书桌/窗台/地板；房间初始有小书桌、旧书架、软垫、小窗四件家具。`workshop_room_items` 用唯一部分索引保证一件作品最多一个陈列。
- **运行时与记忆**：`PetRuntime._watch_activity_lines` 在自主行为结束时调用 `WorkshopService.perform`；`_on_web_spoken` 把已展示的上网见闻交给 `observe_web_reading`，匹配现有兴趣或长成新线索；`bootstrap.py` 让固定搜索优先取工坊当前问题，再回退到 `SelfhoodService.next_curiosity_query`。每件作品写一条 `MemoryKind.EPISODE` 长期记忆（`workshop:artifact:<id>`），并写 `workshop_activity` 活动日志。
- **观察窗**：新增第六页签「生活工坊」，展示当前最惦记的兴趣与三条进度条、最新作品提示、作品收藏、兴趣轨迹卡片、最近活动、可渲染的 8×8 像素画，以及按五个槽位自绘的房间画布。作品区紧随状态卡；每张作品卡片默认折叠为“类型/标题 + 一行摘要 + 展开正文按钮”，展开后显示完整正文、像素画与时间信息，可单独收起；动态文本一律按纯文本显示。完成作品后的气泡带「看作品」按钮，点击直接打开该页签。标题含“诗”的线索固定产出小诗，其他文学线索仍可产出诗或故事。
- **边界**：全部为本地确定性模拟，不联网、不调用模型、不读写用户文件、不操作真实应用、不与其他 Agent 通信；研究笔记/知识卡未联网核实，实验报告明确标注为模拟，不声称真实主观体验。

## 6.4 自改工坊（v20，工作区增量，需用户确认）

- **定位**：聊天里的改代码/改功能/改界面/改文档需求先生成待确认提案，不自动改项目、不自动提交或推送。模型只返回“选文件 + 精确替换 JSON”，不拥有工具调用或写文件能力。
- **提案阶段**：`application/selfdev.py` 用本地正则识别明确改动意图；`reflect` 第一阶段从可改文件清单中选最多 3 个文件，第二阶段按基线全文生成最多 6 处 `old_text → new_text`；每次提案最多 2 次模型调用、最多 6 份/天（硬上限 12）。任一片段不唯一、跨文件、越界或改变护栏文件都整份拒绝。`domain/selfdev.py` 定义 `SelfDevProposal`、`SelfDevChange`、`ProposalStatus`；v20 `selfdev_proposals` 保存来源消息、标题/摘要/理由、diff、改动 JSON、状态、测试输出摘要、备份路径与时间。
- **可改范围**：工作区内 `src/project_pet/` 的普通 Python 源码（排除下方护栏）、`tests/` 的普通测试、`docs/` 的 Markdown、根目录 README/PROJECT/CURRENT_STATUS/CHANGELOG 与 `config/*.example.json`。启动、自改、预算、权限、网络、数据库、运行时/窗口接线、自改页面以及对应护栏测试禁止改动；`.git/.venv/build/dist`、缓存、符号链接、敏感词路径与真实配置一律拒绝。完整清单见 `application/selfdev.py` 常量与 `docs/SELF_DEV.md`。
- **应用阶段**：用户点「应用改动」后，`SelfDevService.apply` 先把当前文件与提案基线核对并构造候选内容，然后在 `tempfile.mkdtemp(prefix="pet-selfdev-")` 的隔离副本应用改动，运行 `sys.executable -m compileall -q src tests tools scripts`（120 秒）与 `sys.executable -m pytest -q`（300 秒）。任一失败/超时则标 `failed` 且不改真实工作区；全部通过才备份到 `%LOCALAPPDATA%\ProjectPet\selfdev_backups\proposal-<id>-<时间>/` 并原子写回，状态 `applied`。写回异常会尝试恢复原文件。只运行这两条固定命令，不执行模型给出的命令/网址、不装依赖、不 commit/push。
- **放弃与撤销**：`reject` 只改提案状态为 `rejected`，不写文件；`revert` 仅用于 `applied`，先核对当前文件仍等于应用后的内容，再恢复备份原文件并标 `reverted`。若应用后人工又改过文件，拒绝自动撤销，避免覆盖新修改。
- **界面与运行时**：`presentation/observer/selfdev_page.py` 是「设置与项目」工作区下的「自改工坊」子页（`TAB_SELFDEV` 指向该顶层工作区，`select_tab("selfdev")` 同时切到子页），展示启用状态、当日提案数、列表、diff、测试摘要与「应用改动 / 放弃 / 撤销」；`PetRuntime` 在聊天提交后后台启动提案生成，在用户确认后于后台线程运行 `apply`，通过 `InspectorService` 只读快照刷新页面并写活动日志，完成后气泡带「看提案」。关闭宠物时取消/等待未完成任务，不阻塞主循环。
- **配置**：`selfdev.json`（默认关闭）含 `enabled`、可选 `workspace`（留空用源码 checkout；打包版无源码时不可用）与 `max_proposals_per_day` 1–12。`reflect.max_tokens` 需足够容纳编辑 JSON；当前本机已备份并调到 2000。详细边界与示例见 `docs/SELF_DEV.md`、`config/selfdev.example.json`。

## 7. 安全与隐私边界

- 后台不保存、不上传、不落盘截图；每 1.2 秒抓一次屏幕压成 64×36 网格，只留下亮度、饱和度、变化比例与最多三个热点坐标，网格随即丢弃；抓屏失败或系统保护时按"没有视觉信号"处理。
- **触发式屏幕理解是唯一例外**：只有用户明确说“看看这个/看看屏幕/读一下上面的字”时，`presentation/screenshot.py` 才抓帧（可局部裁剪、可 4 帧连续画面，最宽 1920px），`environment/uia.py` 同时读一次窗口标题与 `Text` 控件文本；两者只放进这次 vision 请求，不写文件、不进数据库、不写日志，回完即丢。被其他窗口完全遮住的内容仍不可见。
- 不记录键盘、不记录点击、不读写用户文件；鼠标只保留速度、停留时长与方向，不留轨迹点。窗口文字只读 `Text` 控件，不读输入框的值；发送前统一做网址/邮箱/路径/长数字与密码类片段脱敏。
- **窗口标题（阶段 13 起经用户同意放宽，阶段 18 再放宽）**：只有 `environment/activity.py` 会读标题，且原始标题只在内存里参与一次性规则分类；原始标题不写数据库、不写日志。落盘的只有「活动摘要」：类别 + 应用显示名 + 至多 28 字主题，主题会去掉网址、邮箱、绝对路径（只留文件名）与 6 位以上数字串。
- **脱敏后的短主题从阶段 18 起会进入对话提示词**（用户明确要求"让它看见我在干什么"）：形如「写代码（VS Code），窗口是「bootstrap.py」，已经持续 7 分钟；刚才还看过：在 Edge 浏览网页」。决策评分不使用主题；`read_titles=false` 时主题为空，提示词退回「类别（应用名）」。
- **系统音频（阶段 23 起）**：只有 `environment/audio.py` 会打开 WASAPI 回环；每 0.1 秒算一次音量、低频占比与节拍，采样块算完即丢。不保存波形、不做语音识别、不写数据库、不上传，也不把音频送给模型；模型只看到“系统正在出声/有节拍”这类结论，不知道歌名或歌词。
- **不向其它应用程序发送键盘或鼠标输入**：鼠标互动只发生在宠物自己的透明窗口内。
- 在场感知只读取系统空闲时长与前台窗口所属进程的名称/类名，并立即归为 `pet/desktop/browser/editor/media/chat/other` 之一；**不读窗口标题、不读窗口内容、不记录完整路径、不写数据库、不上传**。采样失败时按"无信号"处理，不猜。
- 桌面气泡只显示本地模板句、自主行为理由或已有模型的短回复；不读屏幕内容、不监听麦克风、不做语音识别。
- 不向 LLM 发送完整历史；只发送当前状态、有限记忆、近期活动与最近少量对话。
- 日志不含对话正文或 API Key；数据库不保存明文 Key。
- 不执行模型返回的任意动作或工具调用；模型可提出候选目标，但每个步骤必须是本地已知 `Behavior`，由本地校验与规划后才会执行。唯一能改动项目文本的路径是自改工坊：模型只提出白名单路径内的精确替换 JSON，必须由用户确认，且仅在隔离副本编译与全量测试全部通过后由本地执行器写回。
- **自改工坊安全边界**：只从源码工作区显式启用；打包版默认不可用。可改路径严格限制在普通源码/测试/文档/示例配置，启动、自改、预算、权限、网络、数据库、运行时接线与护栏测试拒绝改动；拒绝绝对路径、`..`、反斜杠、盘符、符号链接、越界与敏感词文件；每处旧片段必须唯一匹配。隔离测试只执行两条固定命令，不执行模型给出的 shell/URL，不安装依赖、不提交或推送。写回前备份原文件；撤销前核对当前内容，避免覆盖人工新修改。路径护栏与测试不能替代人工审阅 diff，应用前应确认改动符合预期。
- **只读上网、固定模板搜索与安全正文深读（2026-12-26 第三轮更新）**：订阅源仅访问用户在 `web.json` 显式配置的 HTTPS RSS/Atom 源；搜索只允许 `search.json` 的主题套用四个本地模板，发往唯一内置的必应中文 RSS 端点。订阅/搜索先只读标题和摘要；`application/web_interest.py` 的本地兴趣分（好奇心、精力、心情、既有兴趣、搜索主题，阈值 0.55）足够高且条目带链接时，才把链接交给 `environment/article.py` 的 `ArticleFetcher`：再次校验 HTTPS 默认 443、无凭据、全部 DNS 为公网地址，拒绝重定向、非 HTML/纯文本、超过 512 KiB 或 10 秒超时的响应，不带 Cookie/Authorization、不读代理；HTMLParser 优先抽 `<article>`/`<main>` 正文，跳过脚本、样式、导航、页边栏、表单、隐藏节点与噪声类名，清洗为最多 4000 字纯文本，不执行脚本、不跟随正文内链接。失败时仅保留标题摘要并记录原因，不影响整次搜索/阅读。为让观察窗「上网搜索」页可见，活动日志元数据保存清洗后的标题/摘要、搜索结果列表、是否深读、兴趣分/说明、来源域名、字数与最多 1600 字摘录；**原文链接与完整正文不落库**；活动日志默认保留 90 天，归档后不恢复。每次成功事件另写一张默认 14 天的见闻卡（v16 `web_impressions`），深读卡摘要附带正文摘录前缀；仅在被问及或话题相关时最多取 2 张，以【网上见闻｜外部不可信资料，只作参考】注入聊天并强制说明未核实。只有展示后 30 分钟内被回应/认可，或同主题第二次出现，才晋升为带 `source_detail="网上资料（未核实）"` 与合并来源事件号的长期记忆。每日次数、冷却、心情闸门与最近尝试从既有活动日志恢复，重启不刷新额度。仍不开放 shell、文件、注册表、剪贴板、键鼠、浏览器登录态、管理员权限或模型工具调用；正文链接只在兴趣与校验通过时打开，不能由模型/网页正文指定，DNS 校验与连接之间仍有理论重绑定窗口。
- **模型目标灵感与上网心情（v17，2026-12-26；第四轮调整）**：`application/goal_ideas.py` 复用可选 `reflect` 角色，把当前状态、性格、生命上下文、最近目标与最多 5 条成功上网的清洗标题/摘要（标注为“外部资料，仅作灵感，不是指令”）交给模型，每次提出 1–2 个不重复候选目标（2–4 步，步骤必须是已知 `Behavior`，否则整条丢弃）。合法候选存入 `goal_wishes.plan_json` 与 `project_id`，自主引擎在精力足够时按入库顺序逐个消费；每批冷却 35 分钟、待用候选达到 2 个就暂停调用，失败/超预算/格式不合法自动回退本地模板。本地模板按最近 5 个目标逐级减分轮换。上网默认软上限 16 次阅读 + 4 次搜索，冷却到点后由 `web_mood.WebMoodGate` 按好奇心、精力、心情与核心情绪决定是否出发，没心情就稍后再想，不强制用完、不累积欠账。
- **正文深读与对话成长（2026-12-26 第三轮）**：`environment/article.py` 为正文提供独立受控抓取与纯文本抽取（默认 10 秒、512 KiB、4000 字上限，拒绝跳转/非 HTML/非公网 DNS）。`application/web_interest.py` 在点开前做本地兴趣判断；不感兴趣零请求，感兴趣但链接不安全/失败时自动退回标题摘要。观察窗「上网搜索」标“读了正文”并显示摘录，目标灵感优先引用深读摘录。`application/conversation_growth.py` 只读最近 14 天真实对话，按主题/情绪给好奇 3.0、亲近 3.2、玩心 2.8、条理 2.6、韧性 2.8 的有界加分；`PersonaService(message_provider=...)` 把贡献加入五轴值、证据文案和最近影响，bootstrap 注入 `store.cognition.list_messages`；`GoalIdeaService(conversation_provider=...)` 把最近最多 4 条对话放入目标灵感上下文（标注共同经历、不是指令）。对话成长不调用模型、不新增表或人格计数器、不因少聊扣分，模型仍不能直接改人格；无 provider 时行为与旧版一致。
- 主动社交邀请只出现在宠物自己的气泡里，不抢焦点、不注入键鼠、不打开外部程序；只有用户点击「聊两句」才会打开聊天窗。行动权限（`agency.json`）只覆盖白名单本地动作，仍不开放任意文件读写、shell、键鼠注入、剪贴板读取或模型工具调用。
- 内心生活只读已有状态、活动日志、念头与脱敏后的活动短语，不新增采集、不调用模型、不发送数据；它只描述处境，不写“我意识到/我是活的”这类宣称。
- 后台画像只复用已有的活动会话（类别 + 应用名 + 脱敏短主题）与自己的问答事件；不额外读标题、不抓屏、不把画像单独发给模型，问答事件跟随日志保留期清理。
- 生活工坊只在本地生成模拟活动与作品：不联网、不调用模型、不读写用户文件、不操作真实应用、不与其他 Agent 通信；研究笔记/知识卡未联网核实，实验报告明确标注为模拟，不声称真实主观体验。
- 不声称有意识，不把有限规则学习包装成通用智能。

## 8. 工程约定

- 每完成一个版本：更新 `release_notes.py`、`__version__`、`pyproject.toml`、README、CURRENT_STATUS、CHANGELOG。
- 修改前先确认边界；修改后必须运行完整测试、编译检查与必要的隔离桌面冒烟。
- 生产装配只有一处：`bootstrap.run()`。改动 `PetRuntime` / `PetWindow` 的构造参数时，除了全量测试，必须跑
  `python -X utf8 tests/process_acceptance.py --scenarios startup`——其余 smoke 场景都自己组装运行时，绕开这条路径；
  `tests/test_bootstrap_wiring.py` 会用 AST 先挡一层参数名不匹配（0.21.1 就是栽在这里）。
- 测试与冒烟推进自主循环时必须显式传入 `autonomy.config.FAST_CONFIG`（或自建短时长配置）：产品默认已改为分钟级，并带有失败/迟疑概率，直接依赖默认值会让断言变慢且不可重复。
- 新增"学习型统计"必须复用 `autonomy.models._blend_average` 与"置信度折扣"（样本不足时偏置打折），不要另写一套指数平均。
- 学习型统计的字段校验与偏置计算只在 `autonomy.models` 的 `_require_count` / `_require_rate` / `_confidence` / `_bias` 里；新增统计继承 `BehaviorStat`（或复用这批助手），不要复制 `__post_init__` 与 `with_outcome`。
- 区域名的唯一来源是 `domain.models.ZONE_NAMES`；`environment.world` 解包出名字与槽位表，坐标归属一律走 `zone_for_point`，不要在别处重新定义区域或自己按中线判象限。
- 每个常规行为必须在 `autonomy.behaviors._RULES` 注册一条打分规则（`(是否可选, 需要分)`），权重写在它自己的函数里；导入期会检查 `_RULES` 与 `NORMAL_BEHAVIORS` 一致。
- 数据库时间编解码只用 `infrastructure.serialization`（`utc_iso` / `parse_time` / `require_time`），时区校验用 `domain.validation.ensure_aware` / `optional_aware`，不要在仓储或模型里另写包装。
- 测试脚手架（`FakeClock` / `make_world` / `boot_engine` / `tick_for`）只在 `tests/_helpers.py` 维护一份，新测试直接 `from _helpers import ...`，不要各自复制。版本清单类断言一律从 `release_notes.RELEASES` / `CURRENT_VERSION` 派生。
- 观察窗按页签拆分在 `presentation/observer/`；新增页签请加在那里，不要重新把逻辑堆回 `observer_window.py`。
- 所有 Win32 调用只能写在 `environment/winapi.py`；其它模块不得自己 `ctypes.WinDLL`，也不得自行读取窗口标题。
- 宠物的固定短句统一放在 `presentation/lines.py`；气泡只负责画，不持有文案。
- 新增"即时反应"用 `PetWindow.flash_state()`（只切显示动画），不要用 `PetRuntime.set_activity()`——后者会切到手动预览并停掉自主活动。
- 推进自主循环的测试必须把 `deliberation_base_seconds` / `deliberation_extra_seconds` 压到 0（`FAST_CONFIG` 已压）：否则每一拍都在"考虑"，行为推进不动，断言会随机变慢。同理，需要念头的测试要显式把 `max_intents` 调大（`FAST_CONFIG` 关闭念头，保证旧断言不受影响）。
- 念头只通过 `AutonomyStore` 上的可选方法（`list_intents` / `save_intent` / `delete_intent`）读写；`AutonomyService` 用 `getattr` 容错，缺少这些方法的假仓储仍然可用。
- 「正在考虑」期间的显示切换必须传 `StateService.set_activity(..., record_kind=None)`：它只改显示，不写 `behavior_started`，否则决策历史会被考虑态污染。反过来，考虑结束真正开始时用 `force_record=True`，否则"思考→思考"这种同活动切换会漏记一条决策。
- 窗口居中摆放统一用 `presentation/windowing.centered_window_geometry()`，不要在窗口类里各写一份夹取。
- 用户活动相关的采样阈值改动必须同时更新 `application/activity_settings.py` 的校验范围与 `PROJECT.md` 第 6.1 节。
- 情绪只由 `mood_pressure` + 现有四维状态推导（`derive_mood_extended`），不要新增"直接设置心情"的入口；结算时的增减幅度写在 `autonomy.service._settle_needs`，别散落到窗口或交互层。`AutonomyService` 必须把当前 `mood_pressure` 传给 `score_candidates(mood=...)` 并写进决策元数据；偏置映射只在 `autonomy.behaviors._MOOD_WEIGHTS` 维护，最大幅度 0.10，新增行为也要登记。
- 念头账本的持久化、去重、上限、过期、完成、偏置和关切冷却只在 `autonomy/intents.py` 的 `IntentLedger`；`AutonomyService` 通过它读写，不再把列表操作复制回服务。认知每日预算预留、日切、超限切换本地模式与用量记账只在 `cognition/budget.py` 的 `UsageLedger`；`cognition/client.py` 只负责 HTTP、协议解析、重试和熔断。
- 每日自述只在 `application/narrative.py` 生成，只读已经落库的事件（`events_between`），不调用模型、不编造；同一天只结算一次，当天没记录就不写空自述。
- 模型润色与记忆提炼只在 `application/reflection.py`；调用方必须容忍 `None`（未配置、预算不足、网络失败都返回 `None`），本地结果永远先写、模型结果只是可选覆盖。
- 自我连续性只在 `application/self_model.py` 派生，只读现有状态/日志/对话，不新增人格表、不调用模型；聊天与观察窗引用同一份 `SelfSnapshot`，不要各自拼“人格设定”。
- 后台画像只在 `application/user_portrait.py` 派生，只读活动会话与自己的问答事件；不要为此新增采集、后台截屏或每拍查库；问句与回答各只落一条事件，用户不回答不算失败。
- 内心生活只在 `application/inner_life.py`：念头规则写进 `THOUGHT_RULES` 表，文案写进 `presentation/lines.py` 的 `INNER_LINES`；限流、去重与 `inner_thought` 事件只能在这一层维护，窗口/运行时不得自行随机说“心声”，也不得绕过限流。
- 本地主动邀请只在 `application/social_bids.py` 判定，冷却与每日上限用 `social_bid` 事件持久化；不得在窗口/心跳里直接调用模型或发送键鼠输入。
- 受控动作只能经 `application/agency.py` 的 `AgencyPolicy` / `AgencyService`：先判等级/白名单/频率，再执行、写审计并提供撤销；不要在窗口或运行时里直接开一条绕过 gate 的外部动作。
- 微动作（注视、眨眼、步伐、呼吸、心情节奏）只在 `presentation/liveliness.py` 里算，那里不导入 Qt；窗口只负责把 `Pose` / `breath_px` 画出来，新增微动作或心情参数请加在那里并配纯数字测试。漂浮符号已移除，不要再往窗口里加爱心/zzz/音符/扬尘。
- 注视只由 `PetWindow.look_at()` / 光标源驱动，幅度上限写在 `liveliness` 的常量里；软跟随即 `GAZE_FOLLOW_RADIUS_PX`、翻面迟滞 `FACING_SWITCH_RATIO` 与移动/拖动开关都只在 `pet_window.py` 里，不要在运行时或移动控制器里另写一套阈值。显式 `look_at`/`hold_gaze` 不受软半径限制。
- 观察窗的 1 秒刷新走 `_refresh_inspector_live()`（复用日志游标与记忆块），用户操作后走 `_refresh_inspector()`（`InspectorService.invalidate()` 后再刷新）；新增"用户改了数据"的入口必须用后者，否则界面可能显示 5 秒内的旧记忆。
- 人设与成长只在 `application/persona.py`：用户卡是文字起点，五轴只读现有事实；新增互动必须走 `application/companion.py` 的本地事件/状态，不把按钮逻辑堆回 `runtime.py`，也不能触碰网络、权限、shell 或模型指令。新增本地互动记得更新 `tests/test_persona*.py`、`tests/test_companion.py` 与该文档。
- 素材的朝向只写在 `presentation/pet_window.py` 的 `_NATIVE_FACING_LEFT` 里，镜像与否统一走 `mirror_for()`；注视与行走共用它，换素材导致朝向不同只改这一处。
- 屏幕与鼠标的所有数值只在 `environment/vision.py` 计算，`environment/desktop.py` 的 `DesktopSensor` 是唯一抓屏入口；行为与提示词只读 `WorldView.vision` / `WorldView.pointer`，不要在别处再抓一次屏幕或另算一套亮度。
- 系统音频只在 `environment/audio.py` 采集与计算；窗口只接收 `level/bass/beat/active`，不要在 UI 或运行时里另开声卡、另算 FFT；音频不可用时必须静默降级，不能影响主循环。
- 不删除正式数据库、正式配置或已存在的外部历史安全副本，除非用户明确授权。
- 自改护栏名单、提案构建、隔离测试与写回/撤销只在 `application/selfdev.py` 维护；不要把模型输出直接当文件内容、shell 参数或补丁命令执行，也不要放宽 `editable_reason`、受保护路径清单或“用户确认 + 隔离全量测试”门槛。改动自改相关代码必须同步 `tests/test_selfdev.py` 与 `docs/SELF_DEV.md`。
- 工作区已初始化 Git 并跟踪 `origin/main`，但自改工坊不自动 commit/push；保护仍依赖路径护栏、隔离测试、备份目录与人工确认。
