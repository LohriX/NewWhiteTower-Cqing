# Project Pet

> 一只住在 Windows 桌面上的本地优先 AI 宠物。  
> 它有自己的精力、好奇心、情绪、小目标、长期记忆，还有一间慢慢填满的小房间。

**不配置模型、不联网，它也能自己生活。** 配置一套 OpenAI-compatible 模型后，可以聊天、主动说句话、做低频反思；还可选开启只读上网，以及在每次人工确认后尝试修改本项目自身代码的自改工坊。

当前开发线：`0.31.0` 工作区增量（SQLite schema v20；含生活工坊、只读上网、自改工坊与四工作区观察窗，尚未打包发版）。

**快速导航：** [功能地图](#功能地图) · [观察窗](#观察窗) · [快速开始](#快速开始) · [配置地图](#配置地图) · [模型与额度](#模型与额度) · [安全边界](#安全边界) · [开发与测试](#开发与测试) · [文档](#文档)

---

## 功能地图

### 1. 自主生活

- **四维状态 + 情绪惯性**：精力、好奇心、社交需要、注意力完整度，加上会缓慢衰减的核心情绪；做成事会往上推，失败会往下压。
- **十余种自主行为**：观察、探索、回顾、计划、庆祝、休息、睡觉、整理、创作、学习、上网查资料、自己玩、重访、留意用户等；一次行为持续几十秒到几分钟，可能完成，也可能没做成或放弃。
- **小目标与情境学习**：自己创建并推进目标；白天/夜里、你在/你离开四种场合分别积累经验；按时段记住哪些角落更值得去。
- **记忆与连续性**：长期记忆会参与决策并带情绪符号；跨天后把前一天压成一句自述；还有自我看法、生活章节、核心项目与关系记忆。原始日志默认保留 90 天，更早记录折叠成按日计数。

### 2. 生活工坊与它的小房间

这是它自己的“数字生活”，不是等你点菜单才开始的任务。

- **持续兴趣轨迹**：每条兴趣线索有当前问题、下一个问题、笔记、阶段、好奇/熟悉/无聊度；无聊时会主动歇一歇换个方向，之后可重访旧主题。
- **自己玩小游戏**：2048、4×4 数独、5×5 扫雷、迷宫寻路，都是本地真实走步/求解。
- **自己创作**：8×8 像素画、小诗、小故事、知识卡、角色设定、旋律草稿。
- **自己做小实验**：迷宫寻路对比、纸飞机机翼模拟，生成带数据的实验报告。
- **作品收藏与房间**：作品自动进入收藏并摆进墙上、书架、书桌、窗台或地板；还会添置小台灯、绿植、留言板等装饰。
- **聊天能读到工坊**：对话模型会收到当前兴趣、去重后的房间陈设描述、最近作品正文，所以可以聊“你窗台的小盆栽是什么”“你写的那首深海热泉讲了什么”。

### 3. 对话、主动社交与成长

- **可选模型对话**：一套 OpenAI-compatible 非流式 Chat Completions 配置；`chat` 角色负责回复和主动开口，`reflect` 角色负责低频反思与提案，`vision` 角色只在你明确让它看屏时工作。
- **它知道自己的处境**：对话上下文会带入实时状态、当前目标、相关长期记忆、最近经历、自述、人设、网上见闻（明确标为未核实资料）以及生活工坊的兴趣/作品/房间内容。
- **有分寸的主动开口**：受冷却、安静时段、每日上限、用户最近活跃与“等会儿”约束；气泡上可点「摸摸 / 好呀 / 等会儿」等快捷回应。
- **本地互动**：短按摸摸、拖动、双击预览、递纸条、猜拳、专注陪伴、快捷反馈等，不需要模型。
- **人设与五条成长轴**：好奇探索、亲近社交、韧性坚持、玩心创造、条理秩序；只从真实行为、互动和对话派生，可在观察窗查看依据。

### 4. 只读上网

- **RSS/Atom 订阅**：默认关闭，源由本机 `web.json` 决定；示例配置采用 8 个混合源（少数派、PanSci 泛科學、豆瓣书评、中国新闻网文化、Artforum 中文、机核、Solidot、爱范儿）。
- **不再反复刷旧闻**：已读标题从活动日志恢复并跳过；一个源全是看过的内容就换源；所有源都没有新内容时安静记录“没有读到新内容”，不重复推同一条。
- **固定模板只读搜索**：`search.json` 里只填兴趣主题，本地套固定句式，向唯一内置的必应中文 RSS 搜索端点查询。
- **正文深读与见闻卡**：只有兴趣足够且链接通过 HTTPS/公网地址检查时，才读取单篇正文摘录；清洗后的标题/摘要保存为限时 14 天的见闻卡。只有你回应它，或同一主题再次出现，才晋升为带“网上资料（未核实）”标记的长期记忆。

### 5. 桌面感知与隐私

- **在场与活动**：根据系统空闲时长、前台窗口类别和脱敏标题判断你是在、离开、专注还是休息；标题只做内存分类，落盘的是摘要或主题短语。
- **系统声音**：只算音量、低频和节拍，不做语音识别，不知道歌名或歌词；没有音频设备时静默降级。
- **看屏幕只在明确要求时**：后台不截屏。你说“看看这个 / 看看屏幕 / 读一下上面的字”时才在内存里抓帧并读取窗口文字，用完即丢，不落盘；密码、验证码、API Key 等会先脱敏。
- **不控制你的电脑**：不注入键鼠、不运行 shell、不读写用户文件、不携带浏览器 Cookie、没有遥测。

---

## 观察窗

观察窗收为 **4 个顶层工作区**，内部共 7 个页面；页面与功能全部保留，只做分组，不再把新功能不断堆到顶层。

| 顶层工作区 | 内部分段 | 主要内容 |
|---|---|---|
| **决策与成长** | 决策与成长 | 当前候选比较、评分拆解、目标与成长倾向、内心生活、人设互动 |
| **生活与探索** | 生活工坊 / 上网搜索 | 兴趣轨迹、小游戏/创作/实验记录、作品收藏、像素画与房间画布；搜索/订阅阅读日志与网上见闻卡 |
| **记忆与足迹** | 长期记忆 / 行动日志 | 长期记忆的搜索、筛选、查看与删除；可分类的行动日志与运行审计 |
| **设置与项目** | 设置与帮助 / 自改工坊 | 模型、凭据、角色用量、预算护栏、人设；六步使用手册；自改提案 diff 与「应用 / 放弃 / 撤销」 |

**快捷跳转**：气泡上的「看作品」直达「生活与探索 → 生活工坊」；「看提案」直达「设置与项目 → 自改工坊」。历史页签键（`workshop`、`web`、`memory`、`log`、`settings`、`manual`、`selfdev`、`growth`）仍然兼容。

---

## 自改工坊

自改工坊让宠物根据聊天里的明确需求，生成一份**待确认的项目修改提案**，但它不是无人值守开发代理。

```text
聊天提出改代码需求
        ↓
模型只返回：目标文件 + 精确文本替换
        ↓
本地校验路径、护栏与唯一匹配 → 生成 diff
        ↓
你在「设置与项目 → 自改工坊」点「应用改动」
        ↓
本地执行器在隔离副本运行 compileall + 全量 pytest
        ↓
全部通过 → 备份并写回原文件；失败或超时 → 工作区不变
```

- 必须人工审阅并点「应用改动」，不会自动 commit 或 push，不安装依赖，不给模型 shell 或通用文件写权限。
- 可改范围仅限白名单内的普通源码、测试、文档和示例配置；启动、预算、权限、网络、数据库、运行时接线、自改自身及护栏测试禁止改动。
- 「撤销」前会核对当前内容，避免覆盖你之后的人工修改。
- 只在源码工作区显式启用时可用；打包版默认不可用。
- 配置与完整安全边界见 [docs/SELF_DEV.md](docs/SELF_DEV.md)。

---

## 快速开始

需要 Windows 11、Python 3.12。

```powershell
cd D:\dsh-work\project-pet
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\run.ps1
```

首次启动会创建 `%LOCALAPPDATA%\ProjectPet\pet.db`。可选启动参数：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run.ps1 -Inspector -Chat -Changelog
# 或直接
.\.venv\Scripts\python.exe -m project_pet --inspector
.\.venv\Scripts\python.exe -m project_pet --version
```

### 日常操作

| 操作 | 方式 |
|---|---|
| 移动宠物 | 左键拖动 |
| 摸摸它 | 左键短按一下（不拖动） |
| 切换待机/走动预览 | 双击 |
| 和它聊天 | 右键或托盘「和宠物聊聊…」 |
| 打开观察窗 | 右键或托盘「更多 → 查看思维与行动…」 |
| 回应气泡 | 点气泡上的快捷按钮（如「看作品」「看提案」） |
| 暂停/恢复自主 | 右键菜单或托盘 |
| 隐藏/显示 | 托盘 |
| 退出 | 右键菜单或托盘 |

---

## 配置地图

所有本机配置都在 `%LOCALAPPDATA%\ProjectPet\`，示例在 `config/`。配置只读加载，应用不会替你写入模型密钥。

| 配置文件 | 作用 | 示例 |
|---|---|---|
| `cognition.json` | 可选模型、角色、预算与主动开口 | [cognition.example.json](config/cognition.example.json) |
| `web.json` | 只读 RSS/Atom 订阅源与阅读额度 | [web.example.json](config/web.example.json) |
| `search.json` | 固定模板搜索的兴趣主题与额度 | [search.example.json](config/search.example.json) |
| `agency.json` | 本地行动权限与频次 | [agency.example.json](config/agency.example.json) |
| `persona.json` | 人设卡文字起点 | [persona.example.json](config/persona.example.json) |
| `selfdev.json` | 自改工坊开关与工作区（默认关闭） | [selfdev.example.json](config/selfdev.example.json) |
| `activity.json` | 活动感知跟随开关 | [activity.example.json](config/activity.example.json) |

### 模型与额度

- `cognition.json` 只加载一套 provider；`chat` 必选，`reflect` 与 `vision` 可选。
- 最少只需一个 OpenAI-compatible `/chat/completions` 地址、一个模型名，以及通过环境变量、Windows 凭据管理器或 DPAPI 文件提供的 API Key。
- 每日总调用/token/费用与各角色配额同时生效；`chat` 触顶或总预算触顶才进入全局本地模式，`reflect` / `vision` 触顶只停自己。
- 观察窗「设置与帮助」会显示总计与逐角色用量；预算不足、网络失败或输出不合法时，本地生活继续运行。
- 示例配置是保守起点；硬护栏与各项字段含义见 [PROJECT.md](PROJECT.md)。

### 数据与备份

- 数据目录：`%LOCALAPPDATA%\ProjectPet\`（`pet.db`、日志、本机配置）。
- 当前 schema：**v20**（v16 见闻卡、v17 目标灵感、v18 项目绑定、v19 生活工坊、v20 自改提案）；旧库启动时自动迁移。
- 想保留长期记忆，请**完全退出程序后**冷复制 `pet.db`；不要在运行中直接复制主库。
- 原始活动日志默认保留 90 天；网上见闻卡默认 14 天；长期记忆除非手动删除，不会随日志折叠丢失。

---

## 安全边界

- **模型只负责生成文字/JSON**，没有通用工具调用通道。唯一能触碰项目文本的路径是自改工坊的受限精确替换提案，且必须经你确认与本地隔离测试。
- **行动权限由本地 `AgencyPolicy` 决定**，不执行模型返回的指令、代码或任意 URL；每次执行/拒绝/撤销均可审计。
- **只读上网不是通用浏览器**：不登录、不提交表单、不执行下载、不跟随重定向；模型和网页正文都不能指定新地址。DNS 校验与连接之间仍有极小的重绑定窗口，建议只填写可信订阅源。
- **生活工坊是本地确定性模拟**：小游戏、像素画、诗/故事、实验报告由内置规则与随机种子生成，不是真实游戏客户端、真实物理实验或真实创作模型；研究笔记与知识卡未联网核实。
- **自改工坊不是自动开发代理**：隔离测试只执行两条固定命令；路径护栏与测试只能降低风险，应用前仍应查看 diff。
- **未做真实物理多屏/混合 DPI、热插拔、24 小时以上长稳、安装器、代码签名或真实供应商账单对账验收。**

---

## 开发与测试

```powershell
# 全量测试（当前 650+ 项）
.\.venv\Scripts\python.exe -m pytest -o addopts= -q

# 字节码编译检查
.\.venv\Scripts\python.exe -m compileall -q src tests tools scripts

# 五场景进程验收：startup / qasync / autonomy / observer / chat
.\.venv\Scripts\python.exe tests\process_acceptance.py --json
```

打包（可选，需先准备构建依赖）：

```powershell
.\.venv\Scripts\python.exe scripts\clean_artifacts.py --apply
powershell -ExecutionPolicy Bypass -File scripts\package.ps1
```

产物输出到 `dist/ProjectPet/` 与 `dist/ProjectPet-<version>-win-x64.zip`。

主要入口：

- `src/project_pet/bootstrap.py`：唯一的运行装配入口
- `src/project_pet/application/runtime.py`：桌面运行时与模块接线
- `src/project_pet/application/workshop.py`：生活工坊服务与聊天上下文块
- `src/project_pet/application/selfdev.py`：自改提案、隔离测试与回滚执行器
- `src/project_pet/presentation/observer/window.py`：观察窗四工作区

---

## 文档

- 项目目标、架构与基线：[PROJECT.md](PROJECT.md)
- 当前状态、增量与验证记录：[CURRENT_STATUS.md](CURRENT_STATUS.md)
- 最近版本记录：[CHANGELOG.md](CHANGELOG.md)
- 更早历史归档：[docs/HISTORY.md](docs/HISTORY.md)
- 只读上网的权限边界：[docs/WEB_ACCESS.md](docs/WEB_ACCESS.md)
- 自改工坊的配置与安全边界：[docs/SELF_DEV.md](docs/SELF_DEV.md)
- 人设、成长与互动设计：[docs/PERSONALITY_AND_INTERACTION.md](docs/PERSONALITY_AND_INTERACTION.md)
