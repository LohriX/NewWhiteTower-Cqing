<div align="center">
  <img src="docs/images/readme-hero.png" alt="Project Pet：一只住在 Windows 桌面上的本地优先 AI 宠物" width="100%">
</div>

**Project Pet** 是一只住在 Windows 桌面上的本地优先 AI 宠物。它有自己的精力、好奇心、情绪、小目标、长期记忆，还有一间慢慢填满的小房间。

**不配置模型、不联网，它也能自己生活。** 配置一套 OpenAI-compatible 模型后，可以聊天、主动开口和做低频反思；也可选开启只读上网，以及在每次人工确认后尝试修改本项目自身代码的自改工坊。

`Windows 11` · `Python 3.12` · `SQLite schema v20` · `本地优先 / 可选模型`

> **项目状态**：当前 `main` 是 `0.31.0` 开发线（阶段 27），包含生活工坊、只读上网、自改工坊与四工作区观察窗。**这些增量尚未打包发版**；源码可直接运行，最近一次验证结果见 [CURRENT_STATUS.md](CURRENT_STATUS.md)。

[它能做什么](#它能做什么) · [观察窗](#观察窗) · [快速开始](#快速开始) · [配置](#配置) · [自改工坊](#自改工坊) · [安全边界](#安全边界) · [开发与测试](#开发与测试) · [文档](#文档)

---

## 它能做什么

### 自主生活

- **四维状态 + 情绪惯性**：精力、好奇心、社交需要、注意力完整度，以及会缓慢变化的核心情绪；做成事会往上推，失败会往下压。
- **13 种常规行为**：休息、睡觉、观察、探索、回顾、计划、整理、创作、学习、自己玩、重访、留意用户、上网查资料。一次行为持续几十秒到几分钟，可能完成，也可能没做成或放弃。
- **决策可解释**：候选评分、1.6–5 秒的“正在考虑”阶段、评分拆解与理由同源；还会惦记未完成的事、自己创建和推进小目标，并按场合、时段与过去结果积累偏好。
- **记忆与连续性**：长期记忆参与决策并带情绪符号；跨天把前一天压成一句自述；还有自我看法、生活章节、核心项目与关系记忆。原始日志默认保留 90 天，更早记录折叠成按日计数。
- **可选模型灵感**：配置 `reflect` 角色后，后台会低频提出目标灵感与行动念头；每一步必须映射到本地白名单，不能离开屏幕、碰现实物品或操作真实应用/文件。

### 生活工坊与它的小房间

- **持续兴趣轨迹**：每条线索有当前问题、下一个问题、笔记、阶段、好奇/熟悉/无聊度；无聊时歇一歇换方向，之后可重访旧主题。
- **自己玩、自己创作、自己做实验**：本地真实模拟 2048、4×4 数独、5×5 扫雷与迷宫寻路；产出 8×8 像素画、小诗、小故事、知识卡、角色设定、旋律草稿；还有迷宫寻路对比和纸飞机机翼模拟实验。
- **作品收藏与房间**：作品自动进入收藏并摆进墙上、书架、书桌、窗台或地板，房间会慢慢添置小台灯、绿植、留言板等装饰。
- **聊天读得到工坊**：对话模型会收到当前兴趣、去重后的房间陈设描述与最近作品正文，可以聊“你窗台的小盆栽是什么”“你写的那首《深海热泉》讲了什么”。
- 工坊是本地确定性模拟，不联网、不调用模型、不操作真实应用；研究笔记与知识卡未经联网核实。

### 对话、陪伴与成长

- **可选模型对话**：一套 OpenAI-compatible 非流式 Chat Completions 配置；`chat` 负责回复和主动开口，`reflect` 负责低频反思与提案，`vision` 只在你明确让它看屏时工作。
- **它知道自己的处境**：上下文带入实时状态、当前目标、相关长期记忆、最近经历、自述、人设、网上见闻（标明未核实）以及生活工坊内容。
- **有分寸的主动开口**：受冷却、安静时段、每日上限、用户最近活跃与“等会儿”约束；气泡可带「摸摸 / 好呀 / 等会儿」等快捷按钮。
- **本地互动**：短按摸摸、拖动、双击预览、递纸条、猜拳、夸夸/零食/叫名字、15/25 分钟陪伴专注，不需要模型。
- **人设与五条成长轴**：好奇探索、亲近社交、韧性坚持、玩心创造、条理秩序；只从真实行为、互动和对话派生，可在观察窗查看依据。

### 只读上网与桌面感知

- **RSS/Atom 订阅**：默认关闭，源由本机 `web.json` 决定；已读标题从活动日志恢复并跳过，所有源都没有新内容时安静记录，不重复推旧闻。
- **固定模板搜索**：`search.json` 只填兴趣主题，本地套固定句式，向唯一内置的必应中文 RSS 搜索端点查询。
- **正文深读与见闻卡**：只有兴趣足够且链接通过 HTTPS/公网地址检查时才读取单篇正文摘录；清洗后的标题/摘要保存为限时 14 天的见闻卡。只有你回应它，或同一主题再次出现，才晋升为带“网上资料（未核实）”标记的长期记忆。
- **桌面感知**：根据空闲时长、前台窗口类别与脱敏短主题判断你在、离开、专注还是休息；系统声音只算音量、低频和节拍，不做语音识别，也不知道歌名或歌词。
- **看屏幕只在明确要求时**：后台不截屏。你说“看看这个 / 看看屏幕 / 读一下上面的字”时，才在内存里抓帧并读取窗口文字，用完即丢、不落盘；密码、验证码、API Key 等会先脱敏。
- **不控制你的电脑**：不注入键鼠、不运行 shell、不读写用户文件、不携带浏览器 Cookie、没有遥测。

---

## 观察窗

观察窗收为 **4 个顶层工作区、7 个页面**；页面按用途分组，旧的页签键与整数序号仍然兼容。

| 顶层工作区 | 内部分段 | 主要内容 |
|---|---|---|
| **决策与成长** | 决策与成长 | 当前候选比较、评分拆解、目标与成长倾向、内心生活、人设互动 |
| **生活与探索** | 生活工坊 / 上网搜索 | 兴趣轨迹、小游戏/创作/实验记录、作品收藏、像素画与房间画布；搜索/订阅阅读日志与网上见闻卡 |
| **记忆与足迹** | 长期记忆 / 行动日志 | 长期记忆的搜索、筛选、查看与删除；可分类的行动日志与运行审计 |
| **设置与项目** | 设置与帮助 / 自改工坊 | 模型、凭据、角色用量、预算护栏、人设；六步使用手册；自改提案 diff 与「应用 / 放弃 / 撤销」 |

<p align="center">
  <img src="docs/images/observer-workshop.png" alt="观察窗：生活与探索 / 生活工坊" width="86%">
  <br>
  <sub>观察窗 · 生活与探索 → 生活工坊（示例数据）</sub>
</p>

气泡上的「看作品」直达「生活与探索 → 生活工坊」；「看提案」直达「设置与项目 → 自改工坊」。

---

## 快速开始

需要 **Windows 11 x64** 与 **Python 3.12**（脚本通过 `py -3.12` 创建独立环境）。

```powershell
git clone https://github.com/LohriX/NewWhiteTower-Cqing.git
cd NewWhiteTower-Cqing
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\run.ps1
```

- `setup.ps1` 会在 `.venv/` 中按 `requirements.lock` 安装固定依赖，并以 editable 模式安装本项目。
- 首次启动会创建 `%LOCALAPPDATA%\ProjectPet\pet.db`；无需先配置模型。
- 可选启动参数：`-Debug`、`-Inspector`、`-Chat`、`-Changelog`，例如：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run.ps1 -Inspector -Chat
# 或直接运行模块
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

## 配置

所有本机配置都在 `%LOCALAPPDATA%\ProjectPet\`，示例在 [`config/`](config/)。配置只读加载，程序不会替你写入模型密钥。

| 配置文件 | 作用 | 示例 |
|---|---|---|
| `cognition.json` | 可选模型、角色、预算与主动开口 | [cognition.example.json](config/cognition.example.json) |
| `web.json` | 只读 RSS/Atom 订阅源与阅读额度 | [web.example.json](config/web.example.json) |
| `search.json` | 固定模板搜索的主题与额度 | [search.example.json](config/search.example.json) |
| `agency.json` | 本地行动权限与频次 | [agency.example.json](config/agency.example.json) |
| `persona.json` | 人设卡文字起点 | [persona.example.json](config/persona.example.json) |
| `selfdev.json` | 自改工坊开关与工作区（默认关闭） | [selfdev.example.json](config/selfdev.example.json) |
| `activity.json` | 活动感知与音频跟随开关 | [activity.example.json](config/activity.example.json) |

### 启用可选模型

1. 把 [`config/cognition.example.json`](config/cognition.example.json) 复制为 `%LOCALAPPDATA%\ProjectPet\cognition.json`。
2. 修改 `providers.primary.base_url` 与角色的 `model`，填入你的 OpenAI-compatible 服务地址和模型名。
3. 通过环境变量 `PROJECT_PET_LLM_API_KEY`（示例中的 `api_key_env`）、Windows 通用凭据管理器或本机 DPAPI 文件提供 API Key；不要把密钥写进仓库。

- `chat` 必选，`reflect` 与 `vision` 可选；只加载一套 provider。
- 每日总调用/token/费用与各角色配额同时生效：`chat` 触顶或总预算触顶才进入全局本地模式，`reflect` / `vision` 触顶只停自己。
- 当前硬护栏为每日总计与单角色各 **200 次 / 800000 tokens / 估算 $1.00**，单次输出最多 2000 tokens。示例配置是更保守的起点。
- 预算不足、网络失败或输出不合法时，本地生活继续运行；观察窗「设置与帮助」会显示总计与逐角色用量。
- 完整字段与硬护栏见 [`PROJECT.md`](PROJECT.md#5-不可放宽的硬约束)，联网配置见 [`docs/WEB_ACCESS.md`](docs/WEB_ACCESS.md)。

### 数据与备份

- 数据目录：`%LOCALAPPDATA%\ProjectPet\`（`pet.db`、日志、本机配置）。
- 当前 schema：**v20**；旧库启动时自动迁移。
- 想保留长期记忆，请**完全退出程序后**冷复制 `pet.db`；不要在运行中直接复制主库。
- 原始活动日志默认保留 90 天；网上见闻卡默认 14 天；长期记忆除非手动删除，不会随日志折叠丢失。

---

## 自改工坊

自改工坊让宠物根据聊天里的明确需求生成一份**待确认的项目修改提案**，但它不是无人值守开发代理。默认关闭，只在源码工作区显式启用时可用。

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
- 「撤销」前会核对当前内容，避免覆盖你之后的人工修改；打包版默认不可用。
- 配置与完整边界见 [`docs/SELF_DEV.md`](docs/SELF_DEV.md)。

---

## 安全边界

- **模型只负责生成文字/JSON**，没有通用工具调用通道。唯一能触碰项目文本的路径是自改工坊的受限精确替换提案，且必须经你确认与本地隔离测试。
- **行动权限由本地 `AgencyPolicy` 决定**，不执行模型返回的指令、代码或任意 URL；每次执行/拒绝/撤销均可审计。
- **只读上网不是通用浏览器**：不登录、不提交表单、不执行下载、不跟随重定向；模型和网页正文都不能指定新地址。DNS 校验与连接之间仍有极小的重绑定窗口，建议只填写可信订阅源。
- **生活工坊是本地确定性模拟**：小游戏、像素画、诗/故事、实验报告由内置规则与随机种子生成，不是真实游戏客户端、真实物理实验或真实创作模型；研究笔记与知识卡未联网核实。
- **自改工坊不是自动开发代理**：隔离测试只执行两条固定命令；路径护栏与测试只能降低风险，应用前仍应查看 diff。
- **尚未验收**：真实物理多屏/混合 DPI、热插拔、24 小时以上长稳、安装器、代码签名或真实供应商账单对账。

---

## 开发与测试

```powershell
# 全量测试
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

- [`src/project_pet/bootstrap.py`](src/project_pet/bootstrap.py)：唯一的运行装配入口
- [`src/project_pet/application/runtime.py`](src/project_pet/application/runtime.py)：桌面运行时与模块接线
- [`src/project_pet/application/workshop.py`](src/project_pet/application/workshop.py)：生活工坊服务与聊天上下文块
- [`src/project_pet/application/selfdev.py`](src/project_pet/application/selfdev.py)：自改提案、隔离测试与回滚执行器
- [`src/project_pet/presentation/observer/window.py`](src/project_pet/presentation/observer/window.py)：观察窗四工作区

---

## 文档

- [PROJECT.md](PROJECT.md)：项目目标、架构、硬约束与工程约定
- [CURRENT_STATUS.md](CURRENT_STATUS.md)：当前状态、最近验证与下一步
- [CHANGELOG.md](CHANGELOG.md)：最近版本记录
- [docs/HISTORY.md](docs/HISTORY.md)：更早版本与逐轮工作区归档
- [docs/WEB_ACCESS.md](docs/WEB_ACCESS.md)：只读上网的数据流、字段范围与残余风险
- [docs/SELF_DEV.md](docs/SELF_DEV.md)：自改工坊的配置、护栏与隔离测试
- [docs/PERSONALITY_AND_INTERACTION.md](docs/PERSONALITY_AND_INTERACTION.md)：人设、成长与互动设计
