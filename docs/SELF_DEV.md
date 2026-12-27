# 自改工坊（v20）

> 状态：工作区增量，未发版；当前版本契约仍为 `0.31.0`，数据库迁移到 v20。

## 1. 它做什么

自改工坊让宠物在聊天里接住“帮我改一下项目代码”这类请求，把想法整理成一份**待确认的源码/文档改动提案**。它不会在后台偷偷改项目，也不会自动提交或推送 Git：

1. 你在聊天里提出明确改动需求；
2. 本地规则识别改代码意图，用 `reflect` 角色先选最多 3 个可改文件，再生成结构化“旧片段 → 新片段”；
3. 本地校验路径、片段长度、唯一匹配与护栏清单，生成 diff 并保存为待确认提案；
4. 观察窗「设置与项目 → 自改工坊」显示提案、理由、受影响文件与完整 diff；
5. 只有你点「应用」，本地执行器才在临时隔离副本里尝试修改、运行 `compileall` 与全量 `pytest`；
6. 全部通过才写回真实工作区并先留备份；任何一步失败，真实文件保持原样；
7. 应用后若文件没有再被其他改动，可点「撤销」恢复原文件。

它适合改小范围行为、文案、界面、文档或测试辅助，不是无人值守的大型开发代理。

## 2. 配置

配置文件为 `%LOCALAPPDATA%\ProjectPet\selfdev.json`，示例见 `config/selfdev.example.json`：

```json
{
  "enabled": true,
  "workspace": "",
  "max_proposals_per_day": 6
}
```

- `enabled`：默认 `false`；当前本机配置已启用。
- `workspace`：留空时使用当前源码 checkout（要求同时存在 `src/project_pet/` 与 `pyproject.toml`）；打包后的临时目录不会被自动当成可改项目。
- `max_proposals_per_day`：1–12，默认 6。
- 环境变量覆盖：`PROJECT_PET_SELFDEV_CONFIG`、`PROJECT_PET_WORKSPACE`。
- 提案生成复用 `reflect` 角色；本机已把 `cognition.json` 中 `roles.reflect.max_tokens` 备份后从 400 提升到 2000，以容纳结构化编辑 JSON。成功生成一份提案按最多 2 次模型调用计入账本（选文件 + 生成编辑），仍受角色与总计预算约束。

## 3. 提案与本地校验

- 领域模型：`domain/selfdev.py` 的 `SelfDevProposal`、`SelfDevChange`、`ProposalStatus`；状态包括 `proposed / applying / applied / rejected / failed / reverted`。
- 每次最多 3 个文件、6 处编辑；单文件读取上限 9000 字符，单片段最长 24000 字符，模型输入上限约 32000 字符。
- 每处编辑都要求 `old_text` 在提案基线文件中**唯一出现**；不唯一或已经变化则拒绝，不做模糊替换。
- 模型只能返回受限 JSON；本地拒绝绝对路径、`..`、反斜杠、盘符、符号链接与越出工作区的解析路径。
- 只允许 Python 源码、Markdown 文档和 `config/*.example.json` 示例配置，不触碰真实数据目录、凭据、数据库、构建产物或用户文件。

### 明确禁止自动改动的护栏

- 目录/文件：`.git`、`.venv`、`build`、`dist`、缓存目录；路径含 `secret / credential / password / token / api_key / .env` 等敏感词的文件。
- 启动、预算、权限、网络、数据库与自改自身：`cognition/`、`infrastructure/`、`application/selfdev.py`、`application/runtime.py`、`application/window_lifecycle.py`、`application/cognition_scheduler.py`、`application/agency.py`、`bootstrap.py`、`__main__.py`、`presentation/observer/window.py`、`presentation/observer/selfdev_page.py`、`presentation/observer/__init__.py`。
- 护栏测试：`tests/test_selfdev.py`、`tests/test_usage_ledger.py`、`tests/test_cognition_slim.py`、`tests/test_bootstrap_wiring.py`、`tests/test_state_database.py`、`tests/test_agency.py`、`tests/test_web_reading.py`、`tests/test_web_search.py`、`tests/test_vision.py`、`tests/process_acceptance.py`，以及任何 `tests/test_selfdev*`。

## 4. 应用、隔离测试与备份

- 隔离测试在系统临时目录 `pet-selfdev-*` 中复制工作区（不复制 `.venv`、`.git`、`build`、`dist` 等）；仅为快捷方式测试复制两个启动器占位副本。
- 先写候选改动到隔离副本，再运行：
  - `sys.executable -m compileall -q src tests tools scripts`，超时 120 秒；
  - `sys.executable -m pytest -q`，超时 300 秒。
- 任一命令非零、超时或写回前发现真实文件已变化，提案标记 `failed`，真实工作区不写入。
- 全部通过后，把原文件备份到 `%LOCALAPPDATA%\ProjectPet\selfdev_backups\proposal-<id>-<时间>\files\...`，并保存 `backup.json`，再原子写回新内容。
- 撤销前会核对当前文件仍等于“应用后的预期内容”；若之后人工又改过，不会覆盖新修改，而是把原因记在提案上。
- 执行器只运行以上两条固定命令，不执行模型给出的 shell、URL 或任意脚本，也不安装依赖、不提交、不推送。

## 5. 界面与运行时

- 观察窗把自改工坊放在「设置与项目」工作区的「自改工坊」子页（`TAB_SELFDEV` 指向该顶层工作区，`select_tab("selfdev")` 会同时切到子页），展示启用状态、当日提案数、每条提案的状态/标题/理由/文件/diff/隔离测试摘要，并提供「应用改动」「放弃」「撤销」。
- 聊天提交时若检测到改代码意图，后台生成提案，不阻塞本地自主循环；完成后刷新观察窗并记录活动事件。生成待确认提案时气泡带「看提案」按钮直达「设置与项目 → 自改工坊」。
- 数据库 v20 新增 `selfdev_proposals` 表（`SQLiteStateStore.selfdev`），保留 v1–v20 迁移链，不重建旧表。

## 6. 边界

- 不是让宠物拥有 shell、文件系统通用写权限或 Git 操作权限；它仍是本地执行的桌宠，只生成受限文本提案。
- 不是无人值守自动开发：必须由用户点「应用」，且隔离全量测试通过才写回；不自动发版、不自动推 GitHub。
- 模型可能提出不合理或错误的改动；本地路径/片段校验与隔离测试降低风险，但不保证补丁在语义上完美，应用前仍应查看 diff。
- 隔离测试使用同一台机器的 Python 环境与同一轮测试时长，最长约数分钟；期间界面显示“正在隔离测试”，不会假装已成功。
- 打包版默认找不到源码 checkout，因此自改工坊保持不可用，须从源码工作区运行并显式启用。
