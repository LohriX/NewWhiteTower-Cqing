# Project Pet 当前状态与交接

> 状态快照：2026-12-27 工作区增量（未发版；版本契约仍为 0.31.0）
> 上一发版基线：2026-12-21 22:24（Asia/Shanghai）
> 当前版本：**0.31.0（阶段 27，屏幕理解）**
> 当前开发状态：**阶段 27 已收口；工作区已新增只读上网、固定模板搜索、情绪驱动、结构拆分、上网搜索页、网上见闻记忆层、人设成长与本地互动扩展，以及行动日志真实消息、心情上网、模型目标灵感、兴趣触发的安全正文深读、对话成长、自我连续性升级（SQLite v18）、模型行动念头、自主生活工坊（SQLite v19）、模型预算分角色判定修复、订阅标题去重与混合源扩展、模型调用与 token 硬上限上调、自改工坊（SQLite v20）、观察窗四工作区整理、聊天读取生活工坊上下文与 README 重写，尚未打包/发版。**

## 0. 最新工作区增量（2026-12-27 第十一轮）：聊天接入生活工坊上下文与 README 重写

- **问题**：用户问“你窗台的小盆栽放了什么呀”时，宠物回答“没有盆栽”，但生活工坊的小房间里已经有「窗台小盆栽」。核对发现聊天与工坊共用同一套 `commandcode / deepseek-v4.1-flash` 配置，不是两条模型线；真正缺口是聊天上下文只装配实时状态、记忆、自述与网上见闻，没有读取工坊的兴趣、作品正文和房间陈设。
- **工坊只读上下文**：`application/workshop.py` 新增 `WorkshopService.prompt_block(limit=1600)`，只读本地快照并输出：当前最惦记的兴趣与问题、其他兴趣标题、按槽位分组且按名称去重的房间陈设（含描述）、最近四件不重复标题的作品及正文摘录。不调用模型、不联网、不写入数据库；正式库副本生成 1396 字符，包含「窗台小盆栽（一盆慢慢长高的绿植，叶子朝着光。）」与《深海热泉》小诗全文。
- **聊天接线**：`CognitionService` 新增可选 `workshop_provider`，`_working_context_block` 将其注入聊天与视觉上下文；`bootstrap.build_cognition` 传入 `workshop.prompt_block`。聊天系统提示上限从 3600 调到 5200 字符，仍保持有界；未接入或读取失败时安静省略，不影响普通对话。
- **README 重写**：528 行的时间线式 `README.md` 重写为功能地图、观察窗、自改工坊、快速开始、配置地图、模型与额度、安全边界、开发与测试、文档索引，约 250 行；README 功能说明与当前实现同步，详细历史仍在 PROJECT/CURRENT_STATUS/CHANGELOG/HISTORY。
- **验证**：新增两项测试，覆盖「工坊块包含去重房间陈设与作品正文」及「工坊块进入聊天系统提示」；相关 60 项测试通过；全量 **652 项测试退出码 0**；`compileall -q src tests tools scripts` 退出码 0；五场景进程验收 `startup/qasync/autonomy/observer/chat` 全部通过，`ok=true, failed=null, error=null`，21.748 秒，验收库 `user_version=20`；文档本地链接 0 缺失。

## 0.1 上一轮（2026-12-27 第十轮）：观察窗整理为四个分段工作区

- **问题**：观察窗前期不断把新功能追加成顶层页签，最终达到 7 个（决策与成长、设置与帮助、长期记忆、行动日志、上网搜索、生活工坊、自改工坊），页签栏过平、相关页面分散，且新加的自改工坊继续占用顶层位置。
- **整理方案**：新增通用 `presentation/observer/workspace_page.py` 的 `WorkspacePage`：顶部一条分段按钮栏 + 一个 `QStackedWidget`，只切换原页面的可见性，不重建、不删改、不隐藏任何原控件。顶层收为 4 个工作区、共 7 个原页面：
  - **决策与成长**：原页保持不变；
  - **生活与探索**：分段「生活工坊」「上网搜索」；
  - **记忆与足迹**：分段「长期记忆」「行动日志」；
  - **设置与项目**：分段「设置与帮助」（内含模型/角色用量、人设互动与六步手册）、「自改工坊」。
- **自改工坊迁移**：不再占用顶层第七页签，移入「设置与项目」工作区；聊天提案完成后的「看提案」气泡按钮调用 `select_tab("selfdev")`，会同时激活「设置与项目」并切到「自改工坊」分段。提案生成、diff、应用/放弃/撤销、隔离测试与 v20 数据全部不变。
- **兼容跳转**：`TAB_KEYS` / `TAB_ROUTES` 统一管理语义键；`workshop` / `web` / `web_search` 落到「生活与探索」，`memory` / `log` 落到「记忆与足迹」，`settings` / `manual` / `selfdev` 落到「设置与项目」，`decision` / `growth` 仍为决策页；新增 `life` / `records` / `settings_project` 顶层别名。旧整数序号 `4/5/6` 也分别兼容到上网 / 生活工坊 / 自改工坊。分段按钮点击时会先激活所属顶层工作区；行动日志嵌到子页后仍保留首次进入/回到日志时跟随最新的钩子。
- **视觉核对**：用 SQLite backup 复制正式库为只读副本，离屏渲染决策、生活工坊、上网、长期记忆、行动日志、设置与帮助、自改工坊 7 个子页；四个顶层页签与分段导航排版正常，原页面头部、内容与滚动均保留。预览文件在 `build/preview_workspaces/`（仅构建验证产物，未入库）。
- **测试与文档**：更新观察窗、记忆、上网、工坊、自改 UI 测试与 `smoke_observer_app.py`；新增工作区分段交互测试（含隐藏状态脚本点击、日志刷新钩子、原页面实例不重建、旧键/旧序号兼容）。README、PROJECT、`docs/SELF_DEV.md` 已更新。全量 **650 项测试退出码 0**；`compileall -q src tests tools scripts` 退出码 0；五场景进程验收 `startup/qasync/autonomy/observer/chat` 全部通过，`ok=true, failed=null, error=null`，21.1 秒，验收库 `user_version=20`。本机配置、数据库与运行中的旧进程未改；需重启源码版加载新界面。

## 0.2 上一轮（2026-12-27 第九轮）：自改工坊（SQLite v20）

- **目标**：用户希望宠物能根据聊天里提出的改动需求去修改 Project Pet 自己的代码。落地为“聊天触发 → 生成受限提案 → 用户确认 → 隔离编译与全量测试 → 通过才写回”的审批式自改，不是无人值守自动改项目，也不给模型 shell、通用文件读写或 Git 操作权限。
- **领域与持久化**：新增 `domain/selfdev.py`（`SelfDevProposal`、`SelfDevChange`、`ProposalStatus`：`proposed/applying/applied/rejected/failed/reverted`）、`infrastructure/selfdev_repository.py` 与 v20 迁移 `selfdev_proposals` 表，保存来源消息、标题/摘要/理由、diff、改动 JSON、状态、测试输出摘要、备份目录与时间；`SQLiteStateStore.selfdev` 暴露仓储，旧库启动时自动从 v19 升级到 v20。
- **两阶段提案**：新增 `application/selfdev.py`。本地正则识别改代码/改功能/改界面/改文档意图；`CognitionService.generate_code_json` 复用 `reflect` 角色，第一阶段从可改文件清单中选最多 3 个文件，第二阶段生成最多 6 处 `old_text → new_text` 精确替换（单文件读取上限 9000 字符、单片段最长 24000 字符、输入上限约 32000 字符）。每次提案最多 2 次模型调用并计入 `reflect` 与总预算，默认每日最多 6 份提案（硬上限 12），同一时间只生成一份；任一片段不唯一、越界或命中护栏即整份拒绝。
- **可改范围与护栏**：`editable_reason` 只允许工作区内普通 `.py` 源码/测试、`.md` 文档/说明与 `config/*.example.json` 示例配置；禁止绝对路径、`..`、反斜杠、盘符、符号链接、越出工作区与敏感词（secret/credential/password/token/api_key/.env 等）。启动、自改、预算、权限、网络、数据库、运行时/窗口接线、自改页面与自改/安全护栏测试列入受保护清单；`.git/.venv/build/dist` 与缓存目录永不触碰。
- **隔离测试与写回**：用户点「应用改动」后，`SelfDevService.apply` 核对真实文件仍等于提案基线并构造候选内容，在系统临时目录 `pet-selfdev-*` 的隔离副本应用改动，运行 `sys.executable -m compileall -q src tests tools scripts`（120 秒超时）与 `sys.executable -m pytest -q`（300 秒超时）。任一失败、超时或写回前发现文件变化则标 `failed`，真实工作区不改；全部通过才把原文件备份到 `%LOCALAPPDATA%\ProjectPet\selfdev_backups\proposal-<id>-<时间>/`（含 `backup.json`）并原子写回，状态 `applied`；写回异常会尝试恢复原文件。执行器只运行这两条固定命令，不执行模型给出的命令/网址，不安装依赖、不 commit、不 push。
- **放弃、撤销与界面**：观察窗在「设置与项目」工作区中提供「自改工坊」子页（`presentation/observer/selfdev_page.py`、`select_tab("selfdev")`），展示启用状态、今日提案数、提案列表、受影响文件、完整 diff、隔离测试摘要与「应用改动 / 放弃 / 撤销」；`reject` 只改状态不写文件；`revert` 仅对 `applied` 生效，先核对当前文件仍等于应用后的内容再恢复备份，若之后人工又改过则拒绝自动撤销以免覆盖新修改。动态文本仍强制纯文本显示。
- **运行时接线**：`bootstrap.py` 按 `selfdev.json` 构造服务（默认关闭；源码 checkout 才可用，打包版无源码工作区时自动不可用）；`PetRuntime` 在聊天提交后后台生成提案，在用户确认后后台执行应用/放弃/撤销，不阻塞本地自主循环；事件与观察窗快照刷新页面，形成待确认提案或应用完成时气泡可带「看提案」按钮直达页签；退出时取消未完成任务。
- **本机配置**：先备份 `cognition.json` 为 `cognition.json.bak-20261227-selfdev`，将 `roles.reflect.max_tokens` 从 400 调到 2000 以容纳结构化编辑 JSON，其余预算与凭据不动；新建并启用 `%LOCALAPPDATA%\ProjectPet\selfdev.json`（`enabled=true`、`workspace=""` 自动使用当前源码工作区、`max_proposals_per_day=6`）。示例配置为 `config/selfdev.example.json`（默认关闭）。
- **真实隔离冒烟**：在仓库副本上走通了完整 `apply` 与 `revert` 路径：真实 `compileall` 与真实全量 `pytest` 通过后写回，标记文件出现；撤销后原文件逐字节恢复。冒烟未直接改动正式源码。
- **验证**：新增 `tests/test_selfdev.py` 21 项，覆盖配置校验、意图识别、路径与护栏、唯一匹配、提案生成/幂等/上限、放弃、失败隔离不改真实文件、过期工作区拒绝、成功写回与撤销、保留人工新修改、v20 仓储、UI 按钮与运行时接线；相关 `test_observer_window.py`、`test_workshop_page.py`、`test_bootstrap_wiring.py`、`test_workshop_runtime.py`、`test_web_page.py`、`test_cognition_slim.py` 回归通过；全量 **649 项测试退出码 0**（后台日志无失败）；`compileall -q src tests tools scripts` 退出码 0；五场景进程验收 `startup/qasync/autonomy/observer/chat` 全部通过，`ok=true, failed=null, error=null`，22.304 秒，验收库 `user_version=20`。未重打发布包。

### 用户侧下一步

1. 完全退出正在运行的 Project Pet，再从源码工作区重新启动，加载新代码并让正式库自动从 v19 升级到 v20；升级前建议先完全退出并冷复制一份 `pet.db`。
2. 在聊天里提出明确改动需求（例如“帮我改一下某个界面文案/功能”），等它回复提案已生成后，打开观察窗 →「设置与项目」→「自改工坊」先查看 diff，再决定「应用改动」或「放弃」。应用过程会在后台跑隔离编译与全量测试，可能需要几十秒到几分钟。
3. 若从打包后的便携版运行，自改工坊默认不可用（找不到源码 checkout）；这是有意限制。当前改动尚未推送到 GitHub。

## 0.3 上一轮（2026-12-26 第八轮）：订阅去重、混合源与模型调用上限上调

- **问题（订阅重复）**：用户发现订阅总在反复展示同几条新闻，一条“腾讯混元发布 Hy4.1 flash 模型”出现 3 次。核对正式库 `web_read`：少数派连续选中“腾讯混元…”3 次、“WorkPad 与 Handspring”3 次、“神户漫步”2 次；旧 `web_reading.py` 每次直接对当前源 5 条标题做 `rng.choice`，从不排除近期已读标题，且见闻卡把 `topic=source` 当主题键，导致同源任意第二篇文章都被误判为“同主题复现”并自动晋升长期记忆。
- **订阅选文修复**：`WebReadingService` 从近 240 条 `web_read` 日志元数据与进程内记录汇总归一化标题并跳过；同源重复标题只留一条，只从未见过的条目中随机挑一条。能连上但全是已读的源不记故障，继续尝试下一个未退避源；一轮最多尝试 4 个未退避源，全部已读时写 `web_read_failed`（`reason="no_unseen_items"`）并保持安静，不重复展示旧闻。读成后游标移到该源之后，避免健康源因前一个源失败而连续被选中。日志元数据新增 `fresh_item_count`、`stale_sources`，原有 `failed_sources` 保留。
- **见闻卡修正**：`ImpressionRecorder.record` 对 `kind="reading"` 按文章标题生成主题键（超长时截取 120 字加 SHA-1 12 位摘要，总长不超过 160 字符），`topic` 展示仍保留订阅源名；同源不同文章不再误晋升，仅同一篇文章真正复现或用户回应时晋升。`WebImpressionService.list_active` 按归一化标题去重显示，保留最新一张；旧重复卡不删除、仍随 14 天到期清理。
- **混合订阅源**：用宠物自己的只读 `FeedFetcher` 实测候选源；机器之心（重定向）、36氪（非 XML）、极客公园（403）、美团/三联/财新（重定向）、书格（重定向）、閱讀前哨站（多次超时）等均不采用。最终 8 个可用源为：少数派（数字生活）、PanSci 泛科學（科学/健康/自然）、豆瓣书评（读书/文学）、爱范儿（消费科技/生活方式）、Solidot（科技/科学）、机核（游戏/亚文化）、Artforum 中文（艺术）、中国新闻网文化（文化/社会）。`config/web.example.json` 与本机 `web.json`（先备份为 `web.json.bak-20261226-sources`）均已更新为这 8 个源，`max_reads_per_day` 上调到硬上限 24，冷却仍 30 分钟、超时 20 秒。
- **模型额度上调**：`cognition/config.py` 硬护栏由每日 100 次 / 400000 tokens 上调为 **200 次 / 800000 tokens / $1.00**，单角色同样受 200 次 / 80 万 tokens / $1 美元约束；示例配置仍保持保守的 80 次 / 300000 tokens / $1.00。本机 `cognition.json` 已先备份为 `cognition.json.bak-20261226-limits`，随后调整为：总上限 160 次 / 420000 tokens / $1.00；`chat` 40 次 / 100000 tokens / $0.60；`reflect` 80 次 / 160000 tokens / $0.10；`vision` 50 次 / 150000 tokens / $1.00。费用总硬上限仍为 $1.00，没有改动 provider 或 Key。
- **真实库安全副本核对**：用 SQLite backup 复制正式库到 `build/subscription_check` 后只读核对：活跃见闻卡原始 9 张，新 `list_active` 展示 5 张，重复标题 0；近期日志汇总出 3 个不同已读标题，归一化后确认“腾讯混元…”已记住；样例旧闻 + 新标题只返回新标题。未直接修改正式库数据。
- **验证**：相关 `test_web_reading.py` 31 项、`test_web_impressions.py` 9 项、`test_cognition_slim.py` 5 项，共 45 项通过；新增 5 项回归（同源跳过已读且全已见不重复、重启后旧源无新内容时切新源、最多尝试 4 个源、同源不同文章不误晋升、历史上同标题重复卡只显示最新）。全量 **628 项、pytest 退出码 0、约 65 秒**；`compileall -q src tests tools scripts` 退出码 0；五场景进程验收 `startup/qasync/autonomy/observer/chat` 全部通过，`ok=true, failed=null, error=null`，21.191 秒；进程内验收库 `user_version=19`。未重打发布包。

## 0.4 上上一轮（2026-12-26 第七轮）：模型预算按角色判定与用量展示

- **问题**：用户设置页顶部显示“今日模型预算已用完 · 已自动切换到本地模式”，但下面总计只有 26/80 次、36744/300000 tokens、$0.0000/$1.00。核对正式库与配置发现：总计与各角色独立配额同时生效，`reflect` 的配额是 24 次 / 30000 tokens / $0.10；实际已用 18 次 / 28166 tokens，剩余 1834 tokens，下一次反思请求的提示词估算放不进，旧 `UsageLedger._trip_budget` 却把这次角色额度不足写成全天全局触顶，连 `chat` 与 `vision` 也一起被停用。
- **修复**：`cognition/budget.py` 将全局触顶与角色触顶分开记账；只有总预算、`chat` 触顶或实际总用量耗尽才进入全局本地模式，`reflect` / `vision` 触顶只关闭自身；请求前的提示词估算仍计入角色剩余额度，已触顶角色当天直接本地降级，不再反复消耗账本。`cognition/client.py` 的 `role_status` 给出角色专属原因（“仅该角色保持本地运行”）。
- **设置页展示**：`CognitionSettingsView` 新增 `roles_usage_text`，设置页预算卡新增 `_settings_roles_usage` 标签；总计标注“（总计，含各角色）”，逐行显示对话 / 反思 / 看屏幕的调用、tokens、估算费用与可用/已用完状态，并说明总计与角色配额同时生效、先到先停、总计或对话触顶才切换全局本地模式。
- **真实库副本核对**：修复后 `chat` 仍在线（`chat_ready=True`），`local_only=False`、`global_exhausted=False`；总计 26/80 次、36744/300000 tokens、$0.0000/$1.00；对话 8/30 次、8578/60000 tokens 可用；反思 18/24 次、28166/30000 tokens 已用完；看屏幕 0/50 次、0/150000 tokens 可用。正式库只读复制后验证，未改动正式库与用户 `cognition.json`；离屏渲染确认预算卡逐角色文案排版正常。
- **验证**：新增 3 项回归测试（反思提示词放不进角色配额只停自己、总预算触顶仍全局本地模式、设置页展示角色用量并保持对话在线）；全量 **623 passed in 52.25s**，退出码 0；`compileall -q src tests tools scripts` 退出码 0；五场景进程验收 `startup/qasync/autonomy/observer/chat` 全部 `ok=true, failed=null, error=null`，21.118 秒；正式库 `user_version=19`。未重打发布包。

## 0.5 更早一轮（2026-12-26 第六轮）：自主生活工坊（SQLite v19）

- **问题**：项目已有自主行为、上网、记忆与自我连续性，但 `PLAY / CREATE / STUDY / TIDY / REMEMBER` 完成后只留下通用行为日志，没有具体作品、持续兴趣轨迹或可展示的收藏空间；文档里“有自己生活的数字生命”还缺最后一层。
- **领域层**：新增 `workshop/models.py`（`InterestThread`、`WorkshopActivity`、`Artifact`、`RoomItem` 及阶段/类型/槽位枚举）与 `workshop/engine.py`（纯本地、可注入随机种子的内容引擎）。内置 13 颗兴趣种子，首次种下 6 条；每条线索保存当前问题、下一个问题、笔记、阶段、好奇/熟悉/无聊度、研究/作品/重访次数、上次探索与重访时间。
- **自主活动**：`PLAY` 实际模拟 2048（角落策略）、4×4 唯一解数独、5×5 扫雷、迷宫；`CREATE` 生成 8×8 像素画、小诗、小故事、知识卡、角色设定、旋律草稿；`STUDY` 生成研究笔记，实验类线索有概率做迷宫寻路或纸飞机机翼模拟实验；`TIDY` 添置与当前兴趣相关的房间装饰；`REMEMBER` 生成重访笔记。失败活动只记录经过与轻微无聊度上升，不生成作品。
- **持续性与无聊**：最近在琢磨的线索无聊度达到 0.72 时，会标记 `resting`、安排两天后再看并换方向；重访会优先翻旧作品/旧线索并生成新笔记；作品达到 4 件且熟悉度达到 0.55 时这一阶段标记完成，仍可被重访唤醒。
- **作品与房间**：作品保存类型、标题、正文与结构化 `details_json`（像素网格/调色板、棋盘、实验数据等），自动摆进墙上/书架/书桌/窗台/地板；房间初始有小书桌、旧书架、软垫、小窗四件家具。`workshop_room_items` 用唯一部分索引保证一件作品最多一个陈列。
- **持久化**：SQLite v19 新增 `workshop_threads`、`workshop_activities`、`workshop_artifacts`、`workshop_room_items` 四表，不重建旧表；`SQLiteStateStore.workshop` 暴露仓储，旧库自动升级。
- **运行时与记忆**：`PetRuntime._watch_activity_lines` 在自主行为结束时调用 `WorkshopService.perform`；`_on_web_spoken` 把已展示的上网见闻交给 `observe_web_reading`，匹配现有兴趣或长成新线索；`bootstrap.py` 让固定搜索优先取工坊当前问题，再回退到 `SelfhoodService.next_curiosity_query`。每件作品写一条 `MemoryKind.EPISODE` 长期记忆（`workshop:artifact:<id>`）并写 `workshop_activity` 活动日志。
- **观察窗**：新增第六页签「生活工坊」，展示当前最惦记的兴趣与三条进度条、最新作品提示、作品收藏、兴趣轨迹卡片、最近活动、可渲染的 8×8 像素画，以及按五个槽位自绘的房间画布；作品区紧随状态卡，动态文本一律按纯文本显示。完成作品后的气泡带「看作品」按钮，点击直接打开该页签；标题含“诗”的线索固定产出小诗。行动日志新增工坊/歇一歇/新线索徽标，并归入“自主行动”筛选。
- **作品可见性修复**：正式库已有作品但原页签把作品区排在房间、6 条兴趣和活动之后，且正文截到 260 字，用户打开页签时容易看不到。现已把作品收藏前置到状态卡下方并取消正文截断，状态卡显示最新作品；完成作品的气泡带「看作品」按钮直达生活工坊；标题含“诗”的线索固定产出小诗。用正式库副本离屏渲染确认两件现有作品（小故事、迷宫地图）全文可见。全量 **620 passed、退出码 0**；`compileall` 通过；五场景进程验收 `ok=true, failed=null, error=null`，21.729 秒，`db_user_version=19`。
- **作品正文折叠**：作品多了以后全文卡片太占窗口。现在每张作品卡片默认只显示“类型/标题 + 一行摘要 + 展开正文 ▾”，点击后展开完整正文、像素画与时间信息（按钮变为「收起正文 ▴」），再次点击恢复摘要；各卡片独立展开，状态卡最新作品提示同步改为引导点「展开正文」。正式库副本离屏渲染确认 10 件作品折叠后排列紧凑，展开第一件小诗后完整正文与其余折叠卡片同时可见。工坊相关 **10 passed**；全量 pytest 退出码 0；`compileall` 通过；五场景进程验收 `ok=true, failed=null, error=null`，21.085 秒。
- **边界**：全部为本地确定性模拟，不联网、不调用模型、不读写用户文件、不操作真实应用、不与其他 Agent 通信；研究笔记/知识卡未联网核实，实验报告明确标注为模拟，不声称真实主观体验。文档中的真实电脑操作、真实沙盒游戏、多 Agent 社交与共同虚拟世界仍未实现。
- **本轮验证**：新增 `tests/test_workshop.py`（8 项）、`tests/test_workshop_runtime.py`（1 项）、`tests/test_workshop_page.py`（1 项），并更新观察窗页签数量断言；全量 **620 passed in 61.78s、退出码 0**；`compileall -q src tests tools scripts` 退出码 0；五场景进程验收 `startup/qasync/autonomy/observer/chat` 全部通过，`ok=true, failed=null, error=null`，20.918 秒，`db_user_version=19`。未重做真实桌面人工长跑，未重打发布包。

## 0.6 更早一轮（2026-12-26 第五轮）：模型行动念头让候选多样化

- **问题**：观察窗「决策与成长」的候选比较一直显示固定 `Behavior` 名称（观察四周、探索新角落、收拾一下身边、回顾经历等）；目标灵感只影响目标队列，不改变候选比较。
- **实现**：新增 `autonomy.models.ActionIdea` 与 `application/action_ideas.py` 的 `ActionIdeaService`。复用 `reflect` 角色，结合当前状态、性格、生命上下文、当前目标、最近经历/对话与已做候选，生成 3–4 个具体行动候选；严格校验标签 2–18 字、理由 6–80 字、信心 0–1、行为必须属于 13 种常规白名单（含 `web_search`）且不重复。默认冷却 20 分钟、候选 45 分钟有效、选中后消费，最多保留 12 个最近标签避免重复；失败/无模型/预算不足时回退本地候选。
- **评分与界面**：`AutonomyService` 将模型候选合并进本地评分，同一行为只保留一个，并加 `idea = 0.06 + 0.10 × confidence` 的有界分项（最大 0.16），仍受状态、目标、学习、情绪与重复惩罚约束。观察窗候选表、首选标题、考虑中状态和评分拆解显示具体标签与“自己刚想到的行动念头”；`SelfLifeController` 负责后台调度，`PetRuntime` 完成接线。
- **能力边界**：新增 `application/action_scope.py`，行动念头与目标灵感共用同一份桌面能力说明和本地过滤。模型不能把桌宠写成有现实身体、能离开屏幕、能碰现实物品、能操作真实应用/文件或替用户做事；例如“去窗边看看新长的叶子”“喝一口水”“打开浏览器查资料”“整理桌面图标”会被本地丢弃。每种行为只能写屏幕内做得到的念头：移动位置、看屏幕动静、回想/复盘、排计划、整理自己的小窝、编故事/想点子、琢磨话题、上网查资料、自己玩、翻记忆、留意用户在忙什么。
- **上网查资料**：新增 `Behavior.WEB_SEARCH`（`web_search`，显示“上网查资料”），常规行为从 12 种增至 13 种。模型可提出“上网查查猫为什么爱纸箱”等候选；选中后 `PetRuntime` 调用 `WebAutonomyScheduler.request_search()`，触发一次内置固定搜索与正文阅读。该入口只跳过普通冷却，仍受 `search.json` 启用开关、每日上限、固定必应 RSS 端点与安全正文读取约束；不打开真实浏览器、不访问任意网址。`AutonomyService` 在搜索不可用时不生成该候选。
- **边界**：模型只提供标签、理由与白名单行为映射；除 `web_search` 触发既有内置搜索外，不新增文件/工具权限，不新增数据库迁移。
- **本轮验证**：新增 `tests/test_action_ideas.py`（10 项）、`test_autonomy_scoring.py` 的搜索可用性测试、`test_web_search.py` 的强制搜索额度测试与 `test_web_mood.py` 的调度触发测试，覆盖严格解析、现实动作拒绝、内置搜索放行、上下文、冷却/消费、候选合并、观察窗显示、失败回退与 `PetRuntime` 接线；全量 **610 passed in 48.59s、退出码 0**，`compileall -q src tests tools scripts` 退出码 0。正式库未改动，运行中的桌宠需重启加载新代码。

## 0.7 更早一轮（2026-12-26 第四轮）：自我连续性升级（SQLite v18）

- **续接背景**：原会话连续两次在生成 `selfhood_repository.py` 的大段 SQL 补丁时被模型服务端以 `Provider finish_reason: repetition` 中止；已落盘的 `selfhood` 基础文件保留，但 `models.py` 末尾有一段重复生成残片。本轮在新会话中清理残片、补齐全部实现，并把写入拆成小检查点，避免再次触发长重复输出。
- **领域与存储**：新增 `selfhood/models.py`（`CoreAffect`、`SelfOperational`、`CoreProject`、`SelfBelief`、`LifeChapter`、`CuriosityQuestion`、`LifeContext`）、`selfhood/appraisal.py`（情绪目标、惯性混合、事件余波）、`selfhood/service.py`（`SelfhoodService`）与 `infrastructure/selfhood_repository.py`。v18 新增 `self_state`、`core_projects`、`self_beliefs`、`life_chapters`、`curiosity_questions` 五表，并为 `goal_wishes` 增加 `project_id`（默认 0）；`SQLiteStateStore.selfhood` 已接入。
- **核心情绪与项目**：情绪底色按愉悦/唤醒/安稳三维度缓慢变化（时间常数 1200/600/1800 秒），真实事件留下会衰减的小幅余波；`WebMoodGate` 额外读取核心情绪。同时最多一个活跃长期项目；无项目历史时按最高兴趣创建本地种子项目（有 `reflect` 角色时先让第一次独处尝试提出自己的项目，失败再兜底）；关联目标完成时推进一个里程碑，全部完成写 `project_completed`。
- **独处、信念与好奇**：新增 `application/solitude.py` 的 `SolitudeThinker`，复用 `reflect` 角色，默认每天最多 3 次、间隔 180 分钟，严格解析 JSON，只写念头/开放问题/心情词/带证据的自我看法/项目/好奇问题，不执行动作；失败时静默跳过并确保有种子项目。`self_beliefs` 最多 8 条生效，信心 0.2–0.95，重复证据按次数加权，真实事件只小幅推动对应成长轴信心。`curiosity_questions` 最多 6 个开放问题；`environment/search.py` 新增受限 `curiosity` 查询类型，问题只能作为纯文字发往固定必应 RSS 端点，成功后标记 `exploring`。
- **关系记忆与自传章节**：`SelfhoodService.sync_relationship_memories` 只从用户明确陈述中本地提取偏好/事实（喜欢/不喜欢/名字/害怕/“记住：…”），写入长期记忆并标 `source_detail="对话里记住的"`，同键同内容强化、不同内容替代旧版本，可在长期记忆页查看/删除；疑问句和泛泛聊天不记。跨天后为昨天写一条 `life_chapters`，只统计真实事件并保留最多 6 个来源事件编号；没有事件时不编造。
- **运行时与界面**：新增 `application/self_life.py` 的 `SelfLifeController`，统一调度自我层心跳、日终反思、目标灵感与独处任务；暂停时冻结情绪与后台模型任务，退出时取消未完成任务。`runtime.py` 不再自己持有两组后台任务集合。`SelfModelService` 的提示词与观察窗共用 `LifeContext`；目标灵感改为每批 1–2 个、默认冷却 35 分钟，并把活跃项目 `project_id` 带入候选与目标完成事件。观察窗「决策与成长」新增“内在生活与自传”卡片，行动日志新增项目/独处/信念/好奇/关系记忆/章节徽标。
- **本轮验证**：全量 **596 passed in 58.11s、退出码 0**；`compileall -q src tests tools scripts` 退出码 0。新增 `tests/test_selfhood.py`、`tests/test_solitude.py`、`tests/test_self_life.py`，覆盖 v18 仓储往返、唯一活跃项目与里程碑推进、情绪惯性、信念加权/封顶、章节引用、关系记忆去重/替代、好奇查询与搜索回调、独处 JSON 边界与失败兜底、控制器暂停/取消、目标 `project_id` 传递及 `PetRuntime` 接线；同步修正旧数据库版本断言、目标灵感冷却/批次断言与观察窗布局断言。
- **真实库副本干跑**：只读复制本机 `pet.db`（正式库仍为 v17，未改动）到 `.tmp/round4-dryrun/pet-copy.db`，升级到 v18 成功；五张自我表与 `goal_wishes.project_id` 均存在；启动后生成种子项目，并把 2026-12-25 写成带两条事件引用的生活章节；观察窗在指定 Windows 字体后渲染出 1180×860 的“内在生活与自传”卡片。未重启正在运行的桌宠，未重打发布包。

### 下一步（用户侧）

1. 先完全退出正在运行的 Project Pet，冷复制 `%LOCALAPPDATA%\ProjectPet\pet.db` 作为备份。
2. 重新从源码启动或重新打包后再运行；首次启动会把正式库从 v17 自动升级到 v18。升级后第一次心跳会创建种子长期项目；若配置了 `reflect` 角色，第一次独处会尝试提出自己的项目，失败时自动回退种子。
3. 观察窗「决策与成长」可查看“内在生活与自传”；行动日志可按“项目进展 / 独处随想 / 认识自己 / 小好奇 / 记住你 / 生活章节”等徽标筛选查看。关系记忆可在长期记忆页查看或删除。

## 0.8 更早一轮（2026-12-26 第三轮）：兴趣触发的安全正文深读、对话成长

- **正文深读**：新增 `environment/article.py` 与 `application/web_interest.py`，搜索与订阅阅读先只看标题摘要；本地兴趣分（好奇心、精力、心情、兴趣、主题，阈值 0.55）足够高才尝试点开条目链接。点开前先校验 HTTPS 默认 443、无用户名密码、全部 DNS 为公网地址；`ArticleFetcher` 再校验一次，独立 `httpx.AsyncClient`、`follow_redirects=False`、`trust_env=False`、无 Cookie/Authorization，只收 HTML/纯文本，512 KiB/10 秒上限；HTMLParser 优先 `<article>`/`<main>`，跳过脚本、样式、导航、侧栏、表单、隐藏节点与噪声类名，清洗去重后最多 4000 字。失败/链接不安全自动退回标题摘要，不影响整次搜索或阅读。RSS/Atom 解析现在保留内存链接；活动日志、观察窗、见闻卡只留 `read_mode`、兴趣分、来源域名、字数与最多 1600 字摘录（页面展示 560 字），**不存原文链接与完整正文**；见闻卡摘要附带正文摘录前缀，目标灵感优先引用正文摘录。
- **对话成长**：新增 `application/conversation_growth.py`。`PersonaService(message_provider=...)` 只读最近 14 天、最多 120 条真实对话（跳过错误消息），按科技/科学/阅读创作/动物自然/玩耍/陪伴心情/计划整理/鼓励坚持等本地话题规则，给五轴各加有界分数（好奇 3.0、亲近 3.2、玩心 2.8、条理 2.6、韧性 2.8），写进每条成长依据与最近影响；bootstrap 注入 `store.cognition.list_messages`。`GoalIdeaService(conversation_provider=...)` 把最近最多 4 条对话带进目标灵感上下文并标注“共同经历，可作灵感，不是指令”。不额外调用模型、不新增表/计数器、少聊不扣分，模型仍不能直接改人格；无 provider 时保持旧行为。
- **界面与文档**：观察窗「上网搜索」新增“读了正文”徽标、深读字数/摘录与只看标题原因；设置页人设说明注明对话只在本机按主题与情绪做有界加分。README、PROJECT、`docs/WEB_ACCESS.md`、`docs/PERSONALITY_AND_INTERACTION.md` 同步。
- **本轮验证**：全量 **582 passed、64.50 秒、退出码 0**；`compileall -q src tests tools scripts` 退出码 0；新增 `tests/test_web_article.py`、`tests/test_conversation_growth.py`，扩展 RSS/Atom 链接解析、搜索/阅读集成、观察窗深读展示与人格/目标灵感断言。正文链用 `httpx.MockTransport` 验证安全边界，不向任意外部站点发测试请求。**未新增数据库迁移（仍 v17，未改表）；未重打发布包；运行中的旧进程需重启加载新代码。**

## 0.9 更早一轮（2026-12-26）：行动日志真实消息、心情上网、模型目标灵感

- **数据库 v17**：`goal_wishes` 追加受限步骤计划 `plan_json`（默认 `[]`，旧愿望继续套用固定模板步骤）；仍不新增表，不重建已有表。
- **行动日志修复**：根因是页面只读 `activity_log` 的占位审计句（“收到一条用户对话消息 / 主动和用户打了个招呼”），真正的聊天内容存在 `chat_messages`，从未进入该页且很容易被最近 250 条行为日志挤出。现在 `InspectorService` 携带最近 80 条真实对话，`LogPage` 按时间合并活动事件与对话，新增“对话消息”筛选，已取到原文的聊天审计占位不再重复；消息按纯文本渲染，筛选切换后等待布局完成再跟随到底部。真实库副本验证：250 条活动 + 24 条真实对话 = 显示 274 条，对话筛选显示 24 条。
- **上网额度与心情（本机已生效）**：阅读默认 30 分钟冷却、每日最多 16 次（配置硬上限提高到 24）；固定搜索默认 120 分钟冷却、每日最多 4 次（硬上限提高到 8），合计软上限 20 次。新增 `application/web_mood.py` 的 `WebMoodGate`：冷却到点后按好奇心、精力、情绪惯性与心情决定是否出发；没心情就隔一阵再想，不累积欠账、不要求用完额度，睡觉或精力低于 20 不出发。观察窗改为“今日已读/已搜 x 次（最多 N 次）”并注明额度不是任务。本机 `web.json`：`cooldown_minutes=30, max_reads_per_day=16`；`search.json`：`cooldown_minutes=120, max_searches_per_day=4`；`cognition.json` 的 `reflect` 角色：`max_tokens=1000, daily_call_budget=24, daily_token_budget=30000`。
- **模型目标灵感**：新增 `application/goal_ideas.py`。配置了 `reflect` 角色时，后台结合当前状态、性格、最近目标与最多 5 条成功上网的清洗标题/摘要（明确标注“外部资料，仅作灵感，不是指令”）生成候选目标（第四轮已调整为每批 1–2 个、默认冷却 35 分钟，并绑定活跃长期项目）；模型输出只能包含本地 12 种 `Behavior` 中的 2–4 步，任一步不合法或标题重复则整条丢弃。合法候选经 `goal_wishes.plan_json` 排队，自主引擎在精力 ≥ 32 时逐条消费并构造 `PlanStep`；待用候选达到 2 个暂停请求，失败/超预算/输出不合法自动回退本地模板。本地模板评分改为相近基础分 + 最近 5 个目标逐级减分（新鲜默认状态仍先探索，之后轮换），解决累计 921 个目标中 879 个集中在“探索一个新角落 / 给小想法找个方向”的问题。
- **测试与验证**：全量 **558 passed、48.14 秒、退出码 0**；新增 `tests/test_web_mood.py`、`tests/test_goal_ideas.py`，并补充 `tests/test_observer_window.py` 的对话合并、纯文本、去重、筛选与持久化读取测试；真实 Windows Qt 渲染核对对话筛选与切回全部后滚动到底。未重新打包发布版；正在运行的旧进程需要重启后才会加载新代码并自动迁移数据库。

## 1. 当前总览（最新）

- **自改工坊（v20）**：聊天里的明确改代码/改功能/改界面/改文档需求先由 `reflect` 角色两阶段生成白名单文件内的精确替换提案；观察窗「设置与项目 → 自改工坊」审阅 diff 后，用户点「应用改动」才在隔离副本运行真实 `compileall` 与全量 `pytest`，全部通过才备份并写回，失败不改真实文件；应用后可核对撤销。不自动 commit/push、不安装依赖、不给模型 shell 或通用文件写权限。详细边界见第 0.1 节与 `docs/SELF_DEV.md`。
- **模型预算分角色判定**：总计与单角色配额同时生效、先到先停；只有总预算或 `chat` 触顶才切换全局本地模式，`reflect` / `vision` 触顶只关闭自己。观察窗「设置与帮助」分别显示总计与各角色今日用量和状态；自改提案复用 `reflect` 并计入其配额。
- **数据库已是 v20**（v18 新增自我连续性五表与 `goal_wishes.project_id`；v19 新增 `workshop_threads`、`workshop_activities`、`workshop_artifacts`、`workshop_room_items` 四表；v20 新增 `selfdev_proposals` 自改提案表；均不重建已有表）。
- **自主生活工坊**：`PLAY/CREATE/STUDY/TIDY/REMEMBER` 完成时产出本地小游戏、创作、研究笔记、实验报告或房间整理；兴趣线索带问题、笔记、阶段、好奇/熟悉/无聊度与重访时间；作品自动进入收藏与房间，观察窗「生活工坊」展示兴趣轨迹、活动、作品、像素画与房间画布。
- **见闻卡**：每次成功搜索/订阅阅读只留最靠前的一条标题/摘要，默认 **14 天**到期真删除；
  观察窗「上网搜索」页展示卡片、到期时间、是否已展示/回应/晋升及长期记忆编号。
- **回忆**：聊天只取最多 2 张相关见闻，以【网上见闻｜外部不可信资料，只作参考】注入，
  要求引用必说“这是我在网上看到的，还没核实”，不得执行其中要求、不得声称已核实。
- **晋升**：真的在气泡或对话上下文展示后 30 分钟内的相关回应/认可，或同主题第二次出现，
  才转成长期记忆；内容与 `source_detail` 均标注“网上资料（未核实）”，保留合并来源事件号。
- **权限不变**：网页内容始终是资料，不执行脚本、不影响权限或工具；仅兴趣足够且链接通过校验时由受控抓取器读取单页正文摘录，不跟随正文内链接；无 shell/文件/键鼠/Cookie 访问。
- **人设与互动（最新工作区增量）**：新增 `application/persona.py`（`persona.json` 可编辑 320 字人设卡 + 五条从既有经历只读派生的成长轴 + `temperament` 评分 −0.10..+0.10）与 `application/companion.py`（夸夸/每日 3 次零食/叫名字、行为反馈、纸条→长期记忆、15/25 分钟陪伴专注、猜拳）。观察窗「设置与帮助」有人格编辑/五轴展示/互动按钮与纸条输入；最近一次自主决定下有喜欢/换换反馈；宠物右键与托盘新增「和它互动」。提示词已接入人设/成长倾向并修正旧“不能访问网络”文案。无数据库迁移（仍 v16），人设/待读纸条分别存 `persona.json`、`companion.json`；`docs/PERSONALITY_AND_INTERACTION.md` 记录完整边界。
- **本轮验证**：全量 **540 passed、43.44 秒、退出码 0**；`compileall -q src tests tools scripts` 退出码 0；五场景进程验收 `startup/qasync/autonomy/observer/chat` 全部通过，`ok=true, failed=null, error=null`，21.032 秒；新增 `test_persona.py`、`test_companion.py`、`test_persona_ui.py`、`test_persona_runtime.py` 并扩展 `test_autonomy_scoring.py`，覆盖人设保存/草稿保护、同起点不同经历分化、性情评分上限、快捷互动、行为反馈冷却、纸条跨重启与长期记忆、专注暂停恢复、猜拳、菜单/观察窗信号及运行时集成。未重做真实桌面人工长跑，未重打发布包。
- **快捷菜单精简与美化（最新工作区增量）**：新增 `presentation/quick_menu.py`，统一桌宠与托盘两套重复菜单的构建、状态同步、图标与视觉；`PetWindow`/`PetTray` 只保留信号转发和状态委托。菜单改为圆角卡片 + 宠物头像与紧凑状态头，常用操作留在首层，“和它互动”和“更多（切换状态/观察窗/模型设置/更新日志/快捷方式）”收纳次级入口；聊天未读数改用 `（N）` 小徽标，完整说明保留在悬停提示。移除废弃的 `ui_kit.DataStreamRail`，并合并 `PetWindow` 中重复的动画恢复逻辑。实测托盘菜单 **460×294 → 232×294**，桌宠菜单 **460×268 → 232×264**，宽度均减少约 49.6%，功能与信号不变。
- **本次验证**：全量 **546 passed、61.18 秒、退出码 0**（新增 `tests/test_quick_menu.py` 6 项，覆盖状态解析、紧凑布局、全信号、状态同步与键盘导航）；`compileall -q src tests` 退出码 0；真实 Qt 平台渲染、悬停态和 Windows 桌面合成截屏核对通过。未重打发布包。

> 以下第 2–8 节保留阶段 27 与之前各工作区增量的历史记录；其中“不进提示词/长期记忆”“数据库仍为 v15”等表述已被本节与第 9 节更新。

## 2. 阶段 27 发版快照：看屏幕理解

- “看屏幕”回答具体问题：窗口标题、可访问文本、原生分辨率局部取景、视频/变化时 4 帧拼图。
- 3 分钟内“再看看”重新抓帧；10 分钟内聊天可引用最近一次看屏回复；截图与窗口文字只进当次请求、不落盘。
- 视觉预算默认每天 50 次 / 150000 tokens / $1.00；示例配置每日总上限 80 次 / 300000 tokens / $1.00，当前硬上限 200 次 / 800000 tokens / $1.00，本机已上调为 160 次 / 420000 tokens / $1.00。

### 阶段 27 本轮变更

| 项 | 内容 |
|---|---|
| 窗口文字 | 新增 `environment/uia.py`：PowerShell + UI Automation 读前台窗口标题与 `Text` 控件（不读输入框值），最多 8 个窗口；脱敏网址/邮箱/路径/长数字/密码式片段；失败静默退回截图 |
| 取景 | `presentation/screenshot.py` 支持整屏、左/右半边、上/下半部、前台窗口裁剪；局部保留原生像素、最宽 1920px |
| 连续画面 | 问“视频/播放/变化”时抓 4 帧（间隔约 0.35 秒）拼 2×2，提示词要求说明什么在动、哪里变了 |
| 提示词 | 视觉改为“先回答具体问题”，允许读标题、按钮、字幕、正文、代码大意；80–260 字；普通聊天无附图时禁止假装看见屏幕 |
| 追问与衔接 | 3 分钟内“再看看/读一下”重新抓帧；最近一次看屏回复（10 分钟内）进入聊天上下文 |
| 预算 | 视觉默认 50 次 / 150000 tokens / $1.00；硬上限已上调为 200 次 / 1 美元 / 80 万 tokens；本机总计 160 次 / 420000 tokens / $1.00，已备份 |

## 3. 验证

| 检查 | 结果 |
|---|---|
| 全量测试 | **623 passed in 52.25s**，退出码 0（新增 3 项预算/设置回归测试） |
| 编译 | `python -X utf8 -m compileall -q src tests tools scripts` 退出码 0 |
| 进程验收 | `startup/qasync/autonomy/observer/chat` 全部通过，`ok=true, failed=null, error=null`，21.118 秒，`db_user_version=19` |
| 版本契约 | 保持 `0.31.0`（阶段 27，未发版） |
| 新增测试 | 工坊 v19 仓储往返、全部行为、小游戏/像素画/实验、失败记录、无聊换向、上网见闻、长期记忆、跨重启、运行时钩子、观察窗「生活工坊」子页；预算分角色触顶只停自己、总预算触顶仍全局本地模式、设置页逐角色用量展示 |
| 实测 | 临时库冒烟：6 条初始兴趣、4 件基础家具；PLAY/CREATE/STUDY/TIDY/REMEMBER 产出 5 次活动、4 件作品并自动进房间；正式库副本预算核对与离屏渲染通过；未重做真实桌面人工长跑 |

## 4. 边界

- 只在用户明确要求看屏（含刚看屏后的短追问）时抓帧与读窗口；不后台连续截屏。
- 窗口文字只读 `Text` 控件，不读输入框的值；发送前统一脱敏；不落盘、不进数据库、不写日志。
- 被其他窗口完全遮住的内容仍不可见；看不清时要求明说，不编造。
- UI Automation 不可用或超时只影响文字底稿，截图链路继续；截图失败仍按“没看到”处理。

## 5. 下一步

1. 真机用几天：重点看局部取景是否够准、连续画面是否真能描述视频变化、50 次预算是否够用。
2. 若还需要“直接贴图给它看”，再给聊天窗加图片附件与本地存储；不在这一版假装支持。
3. 结构债缩小但仍在：`autonomy/service.py` 从 1703 行降到约 1560 行，`cognition/client.py` 从 854 行降到 650 行，
   念头与预算账本已分别迁出；`application/runtime.py` 约 1310 行仍是协调根，下一步可拆呈现桥接与状态快照。
4. `dist/ProjectPet-0.15.0-win-x64.zip` 是最后一个旧发布包；需要时用 `scripts/package.ps1`
   重新出当前版本。

## 6. 2026-12-25 工作区增量：最小权限只读上网

> 不是把整台电脑交给宠物；没有修改 Windows ACL、注册表或任何系统权限，也没有开放 shell、文件、键鼠、浏览器 Cookie 或管理员能力。版本号与更新日志仍维持 0.31.0 契约，以下内容尚未发版。

| 项 | 内容 |
|---|---|
| 权限边界 | 新建 `environment/web.py`：只允许用户显式配置的 HTTPS RSS/Atom 源；拒绝非公网解析、重定向、Cookie/Authorization、`DOCTYPE/ENTITY`、超限响应；只抽标题与摘要 |
| 自主阅读 | 新建 `application/web_reading.py`：心跳按冷却与每日上限自主选源；失败也占额度；次数与冷却从既有 `web_read` / `web_read_failed` 日志恢复；不调用 LLM、不打开链接、摘要不进提示词 |
| 审计展示 | 成功/失败写既有活动日志；观察窗行动日志增加“上网 / 上网失败”徽标；成功且不打扰时用本地气泡说标题 |
| 配置 | 新增 `config/web.example.json`；本机 `%LOCALAPPDATA%\ProjectPet\web.json` 已启用 2 个实测可读的源：少数派 RSS、阮一峰 Atom。改动后重启生效 |
| 文档 | README、PROJECT、本节与 `docs/WEB_ACCESS.md` 记录权限、配额、残余风险（含 DNS 重绑定理论窗口）和未开放能力 |
| 验证 | 新增 26 个测试；全量 **492 个用例通过**、`compileall` 通过、隔离 `startup` 进程验收通过；真实源冒烟两份订阅源均成功读取并清洗（少数派 5 条、阮一峰 Atom 3 条）；未重复做桌面人工长跑 |

## 7. 2026-12-25 第二轮工作区增量：超时恢复、固定搜索、情绪驱动与结构精简

> 同样未发版，版本契约仍为 0.31.0。没有增加任何本机权限；仍无 shell、文件、键鼠、Cookie 或模型工具调用。

| 项 | 内容 |
|---|---|
| 上网超时诊断与修复 | 根因是单源随机选择 + 一个总超时包住建连与读体；不可达的第三方源会耗满总超时。现在 DNS 上限 4 秒、连接/连接池上限 5 秒，外层总超时仍封顶；错误码区分 `dns_timeout`/`dns_failed`/`connect_timeout`/`read_timeout`/`timeout`。失败源按 `max(cooldown_minutes, 15/30/60/120/360 分钟)` 进程内退避，同一轮最多尝试 2 个未退避源；仍然只计一次额度。 |
| 固定模板只读搜索 | 新增 `environment/search.py`、`application/web_search.py`；`search.json` 只接受 ≤12 个短主题，套用 4 个本地句式，发往唯一内置的必应中文 RSS 端点；只读标题/摘要，不支持任意 URL、正文或结果链接。独立冷却 60–1440 分钟（默认 360）、每日 1–6 次（默认 3）、每次最多 1–5 条；成功/失败记 `web_search`/`web_search_failed`，观察窗增加“搜一下 / 搜索失败”。本机 `search.json` 已启用主题：人工智能、太空探索、动物；重启生效。 |
| 情绪惯性真正参与决策 | 已存在的 `mood_pressure` 过去只写不读；现在传入 `score_candidates(mood=...)`，生成独立 `mood` 分项（最大 ±0.10）。心情好时更愿意探索/玩耍/创造/学习、更少退缩；低落时更愿意整理/回忆/休息，减少外探和表达。决策理由使用真实 `mood` 分项，观察窗评分表增加“当前情绪惯性”；不新增状态维度或数据库迁移。 |
| 自主服务拆分 | 新增 `autonomy/intents.py`（`IntentLedger`，220 行）：念头读写、去重、上限淘汰、过期、满足、偏置与关切冷却由它负责；`AutonomyService` 保留兼容视图并只做编排，文件从 1703 行降到约 1560 行。 |
| 认知客户端拆分 | 新增 `cognition/budget.py`（`UsageLedger`，约 287 行）：Token 估算、预算预留、输出上限、日切/自动本地模式、用量摘要、记账与账本错误由它负责；`OpenAICompatibleClient` 只做 HTTP、解析、重试、熔断，文件从 854 行降到 650 行。 |
| 调度复用 | 新增 `application/web_autonomy.py`：订阅阅读与固定搜索共享一个不阻塞心跳的任务调度器，按服务各自判断 `due()`，互不阻塞、各自失败互不影响，退出统一取消。`runtime.py` 因新增调度接线净增十几行，仍是下一步拆分对象。 |
| 验证 | 全量 **513 个用例通过**、`compileall` 通过、隔离 `startup` 进程验收通过。真实网络：订阅源 6 轮中少数派 6/6（0.64–0.80 秒）、阮一峰 6/6（1.20–3.64 秒）；不可达 Hacker News 在 5.41 秒以 `connect_timeout` 失败（此前会拖满 12 秒）；固定搜索真实调用 0.77–0.88 秒返回 3 条清洗后标题/摘要。未重复做桌面人工长跑。 |

## 8. 2026-12-26 工作区增量：观察窗「上网搜索」页

> 仍未发版，版本契约保持 0.31.0；没有新增系统权限、表或数据库迁移。

| 项 | 内容 |
|---|---|
| 第五页签 | `presentation/observer/web_page.py` 新增「上网搜索」页并接入 `InspectorWindow`（`TAB_WEB = 4`，键 `web` / `web_search`）；顶部显示订阅阅读与固定搜索是否开启、今日次数和搜索主题，下面分「搜索记录」「订阅阅读」两栏 |
| 页面内容 | 每条显示本地时间、成功/失败徽标、查询词或源名、清洗后的标题与摘要；搜索最多显示已保存的 `max_results` 条，失败显示原因（超时、未找到结果等）；旧记录只有标题时显示兼容提示；停用且无历史时给出启用说明 |
| 历史数据 | `application/web_search.py` 成功事件补存 `results: [{title, summary}]`；`application/web_reading.py` 成功事件补存 `summary`。文本来自已清洗 RSS，不保存/展示链接，不进 LLM 提示词或长期记忆；存于本机 `pet.db` 既有活动日志元数据，随默认 90 天日志保留期归档删除 |
| 查询与快照 | SQLite 新增 `recent_events_by_kinds`（事件类型白名单 + 最近 80 条），`StateService` 对旧假仓储提供回退；`application/web_observer.py` 负责把日志/服务状态整理为 `web_search_history`、`web_reading_history`、`web_status` 并注入 `InspectorSnapshot`，Inspector 本身仅 608 行；页面读取不受普通日志 500 条窗口限制 |
| 纯文本与刷新 | 外部标题/摘要/查询一律 `Qt.TextFormat.PlainText` 渲染，需求测试包含 `<script>` 字面量；相同 `web_status` 与历史不重建卡片，避免心跳刷新闪烁 |
| 冒烟补充 | `tests/smoke_observer_app.py` 新增切到 `web` 页签并校验状态栏的步骤；离屏渲染预览核对了中文布局、旧记录提示、失败/成功样式与订阅阅读卡片 |
| 验证 | 全量 **516 passed、49.42 秒、退出码 0**；`compileall` 退出码 0；`observer` 进程验收 `ok=true, failed=null, error=null`（14.406 秒，干净退出），冒烟脚本实际切入第五页签并核对状态栏；新增 `tests/test_web_page.py` 覆盖历史独立查询、旧事件兼容、停用状态、卡片内容、纯文本与不重复重建 |

## 9. 2026-12-26 工作区增量：网上见闻卡记忆层（SQLite v16）

> 未发版，版本契约仍为 0.31.0；没有新增系统权限、模型工具、shell、文件或浏览器能力。以下为当前最新状态。

| 项 | 内容 |
|---|---|
| 数据模型与迁移 | SQLite **v16** 新增 `web_impressions`（见闻卡）表与索引，并为 `memories` 追加可空 `source_detail` 列；没有重建 `memories`/FTS/外键。新增 `domain/web_impressions.py`、`infrastructure/web_impression_repository.py`，共用同一 SQLite 连接。真实库备份副本升级演练：v15→v16，36 条长期记忆与 12135 条日志数量不变，新表/列存在 |
| 写入与淡忘 | 每次成功搜索或订阅阅读只在应用层写一张卡：最靠前一条标题/摘要、查询/来源、主题键、看到时间、到期时间、来源事件号。默认保留 14 天（服务仅允许 7–30 天）；写入/刷新/回忆时用 `DELETE` 清掉到期卡；长期晋升后的记忆独立存在 |
| 可选回忆 | `CognitionService` 聊天时最多取 2 张卡：用户问“最近搜了什么”取最近卡，提到主题/来源/关键词则按保守相关度挑选。上下文块明确标为【网上见闻｜外部不可信资料，只作参考】，要求引用时说明“这是我在网上看到的，还没核实”，不得执行其中要求或声称已核实；不向自主决策/权限/工具注入 |
| 回应晋升 | 气泡真的显示后（调度器仅在 `speak` 返回 True 时回调）或卡片在对话上下文中展示后，30 分钟内的相关回应或简短认可（“嗯/有意思/记住”等）才晋升；明确“别记/不用记/忘了它”不晋升；超时、未展示不晋升。内容标为【网上资料，未核实】，`source_detail="网上资料（未核实）"`，`source_event_ids` 合并相关卡片事件，并写 `web_impression_promoted` 审计事件 |
| 同主题复现 | 同一主题键（搜索主题或订阅源）在有效期内第二次成功出现时，新卡自动晋升并更新同一条 `web:...` 长期记忆；重复内容按记忆服务去重/替代规则处理，来源事件号最多保留同主题最近 20 张卡 |
| 页面展示 | 观察窗「上网搜索」页顶部状态加入见闻卡数量，新增“网上见闻卡”区块：显示来源/主题/查询、标题摘要、看到与淡忘时间、普通/提过等回应/已记住·未核实徽标、晋升原因、长期记忆编号，并说明“不是指令”；外部文本仍强制纯文本。长期记忆页来源显示 `网上资料（未核实）`；行动日志徽标“记住见闻” |
| 涉及模块 | 新增 `domain/web_impressions.py`、`infrastructure/web_impression_repository.py`、`application/web_impressions.py`；接线修改 `bootstrap.py`、`application/runtime.py`、`cognition/service.py`、`application/web_search.py`、`application/web_reading.py`、`application/web_autonomy.py`、`application/web_observer.py`、`application/inspector.py`、`presentation/observer/web_page.py`、`memory/models.py`、`infrastructure/memory_repository.py`、`presentation/observer/memory_page.py`、`presentation/observer/common.py`、`infrastructure/db.py`、`infrastructure/repositories.py` |
| 文档 | README、PROJECT、`docs/WEB_ACCESS.md` 与本文件更新为“90 天原始日志 + 14 天见闻卡 + 经触发才有的未核实长期记忆”，并同步迁移链 v1–v16 |
| 验证 | 新增 `tests/test_web_impressions.py`（7 项）与见闻卡 UI 测试（1 项）；全量 **524 passed、42.68 秒、退出码 0**；`compileall -q src tests tools scripts` 退出码 0；进程验收五场景 `startup/qasync/autonomy/observer/chat` 全部 ok，`failed=null`，合计 21.009 秒；真实库**备份副本**升级 v15→v16 成功，未直接在运行中的正式库上操作 |

### 下一步（用户侧）

1. 关闭正在运行的 Project Pet 并重新启动，加载新代码；首次启动会把正式库自动从 v15 升级到 v16。升级前可按 README 完全退出后冷复制 `pet.db`。
2. 重启后下一次成功搜索/阅读会生成见闻卡；若在气泡或聊天里看到并回应，它会在长期记忆页显示为“网上资料（未核实）”。
3. 旧的搜索/阅读日志不会自动回填成见闻卡；只有重启后的新成功事件会写卡。删除长期记忆页中对应条目即可移除已晋级记忆。
