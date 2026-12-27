# Project Pet 当前状态与交接

> 状态快照：2026-12-27（第十二轮：文档与重复代码整理）
> 版本契约：0.31.0（阶段 27，屏幕理解）
> 工作区：SQLite schema v20；尚未打包/发版
> 上一发版基线：2026-12-21 22:24（Asia/Shanghai）

## 1. 本轮整理（2026-12-27 第十二轮）

### 文档收口

- **分工固定**：README 只做使用说明，PROJECT 只做当前基线，CURRENT_STATUS 只留最新状态/验证/下一步；逐轮交接与旧验证记录进 `docs/HISTORY.md`，不再在主文档里反复追加。
- **`PROJECT.md`**：从 399 行、约 3.1 万字符压到 163 行、约 1.2 万字符。保留定位、当前能力、架构、数据与配置、硬约束、安全边界、工程约定与文档地图；移除重复功能长文、内嵌的大段配置 JSON、逐轮验收与重复安全说明，配置改由 `config/*.example.json` 与专门文档承载。
- **修正过时叙述**：常规行为数更新为 13；单次模型输出硬上限改为代码实际的 2000 tokens（旧文写 400，与自改提案所需额度矛盾）；去掉重复的 6.2/6.3 章节编号、旧“第六/第七页签”说法与阶段 27 快照混入的过期验证数字。
- **历史归档**：原 `CURRENT_STATUS.md`（2026-12-25 至 2026-12-27 的逐轮交接）逐字移入 `docs/HISTORY.md` 第 5 节；原 `docs/WEB_ACCESS.md` 第 7 节的早期联网验证记录移入第 6 节。归档标题降级并注明“当时口径”，避免与当前状态混淆。
- **`docs/WEB_ACCESS.md`**：保留数据流、配置字段、安全控制、见闻卡准入、残余风险；第 7 节改为自动化测试覆盖与维护规则，不再堆放一次性验证长文。
- **README 重写为 GitHub 首页**：新增 `docs/images/readme-hero.png` 横幅与 `docs/images/observer-workshop.png` 观察窗截图；快速开始改为通用 `git clone` 步骤，不再写死本机路径；功能、观察窗、配置、自改、安全与开发说明重新分组，文档索引改为“当前状态、验证与下一步 / 更早版本与逐轮工作区归档”。
- **`pyproject.toml`**：project 描述由一长串功能名收成一句话，保留“阶段 27”版本契约。

### 代码去重

- **共享文本规则**：`project_pet/text.py` 统一提供 `clean_text`、`fold_text`、`trim_text`、`clip_text`、`contains_keyword`。
- 替换 `application/action_ideas.py`、`goal_ideas.py`、`web_interest.py`、`conversation_growth.py`、`solitude.py`、`selfhood/service.py`、`selfhood/models.py`、`workshop/engine.py`、`presentation/observer/workshop_page.py` 中各自重复的清洗、折叠、裁剪、ASCII 关键词边界实现。
- **共享观察窗控件**：`_plain`（强制纯文本）与 `_pill`（统一徽标样式）收敛到 `presentation/observer/common.py`；`web_page.py` 的 `_badge` 复用 `_pill`，自改/工坊/上网三页不再各写一份。
- **共享 UTC 规范化**：`domain/validation.py` 新增 `as_utc`，`selfhood/models.py` 与 `infrastructure/selfhood_repository.py` 的重复时区校验/转 UTC 逻辑合并到一处。
- 顺手移除整理范围内不再使用的导入；新增 `tests/test_text.py` 4 项，覆盖清洗、大小写、换行裁剪、词边界与非法参数。
- **未改**：版本号、依赖、数据库 schema/迁移、配置字段、默认值、提示词语义、界面布局、真实用户数据、正式数据库与运行中的进程。

### 当前有效状态

- **观察窗**：4 个顶层工作区（决策与成长 / 生活与探索 / 记忆与足迹 / 设置与项目），共 7 个页面；旧语义键与旧整数序号仍兼容，自改与工坊可通过气泡直达对应子页。
- **自主与表现**：本地自主循环、13 种常规行为的候选、可选 `reflect` 目标灵感与行动念头、自我连续性、生活工坊、人设成长、内心生活、主动邀请与陪伴互动均保持原行为。
- **联网与自改**：只读上网默认关闭；自改工坊默认关闭，必须人工确认并在隔离副本通过 `compileall` 与全量 `pytest` 后写回。边界分别见 `docs/WEB_ACCESS.md`、`docs/SELF_DEV.md`。
- **仍可继续观察的结构债**：`application/runtime.py`、`autonomy/service.py`、`workshop/engine.py` 仍是较大的协调/规则模块。本轮以行为零变化为目标，没有为拆而拆；后续建议在需要修改对应功能时再按职责渐进拆分。

## 2. 验证

| 检查 | 结果 |
|---|---|
| 全量测试 | **656 passed in 84.40s**，退出码 0（整理前基线 652 项 + 新增 4 项共享文本测试） |
| 定向回归 | 文本/模型灵感/工坊/自我连续性等 107 项通过；观察窗、工坊 UI、自改、联网页、自我连续性等 71 项通过 |
| 字节码编译 | `python -m compileall -q src tests tools scripts` 退出码 0 |
| 五场景进程验收 | `startup/qasync/autonomy/observer/chat` 全部通过；`ok=true, failed=null, error=null`，21.260 秒，`db_user_version=20` |
| 文档本地链接与图片 | 58 条，缺失 0（含 README 锚点与两张新图片） |
| 工作区检查 | 仅源码、测试与文档变更；未改正式数据库、正式配置、真实用户数据与后台运行进程 |

本轮未重做真实桌面人工长跑、真实供应商/真实外网联网验收或重新打包。

## 3. 下一步

1. **用户侧**：完全退出正在运行的 Project Pet，建议先冷复制一份 `pet.db`，再从源码工作区重新启动以加载整理后的代码；本轮无 schema 变更，正式库仍为 v20。
2. 需要可分发版本时，按 `PROJECT.md` 第 7.4 节同步版本约定后运行打包脚本；当前整理没有改版本号。
3. 后续维护遵循“当前说明写结论、逐轮细节写当轮交接、历史归档进 `docs/HISTORY.md`”的分工，避免主文档再次膨胀。

## 4. 历史

- 2026-12-25 至 2026-12-27 的逐轮交接原文（含自改工坊、自主生活工坊、自我连续性、联网去重、模型额度等细节）与旧联网验证记录：见 `docs/HISTORY.md` 第 5、6 节。
- 最近版本记录：`CHANGELOG.md`；更早版本索引与阶段 12–26 验收摘要：`docs/HISTORY.md`。
