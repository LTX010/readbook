# 阅读助手架构

本页说明 [#43 第 2 节](https://github.com/LTX010/readbook/issues/43) 的目录如何承载现有阅读器。开发状态见[能力矩阵](FEATURE_MATRIX.md)，复现结果见[评测说明](EVALUATION.md)。

## 从入口到引文

```mermaid
flowchart TD
    UI["main.tsx / Assistant.tsx"] --> Reader["api/reader.py"]
    UI --> Ask["api/assistant.py"]
    Reader --> Store["Store"]
    Ask --> Entry["ReadingAgent.run"]
    Ask --> Profile["tasks/profile"]
    Entry --> Store
    Entry --> Run["runtime/orchestrator"]
    Run --> Local["runtime/local"]
    Run --> Planner["runtime/planner"]
    Planner --> Providers["llm/provider"]
    Local --> Session["runtime/state"]
    Planner --> Session
    Session --> Registry["tools/registry"]
    Profile --> Tools["ReadingTools"]
    Registry --> Tools
    Tools --> Prefix["已读 Prefix"]
    Tools --> Lookup["关系查询"]
    Lookup --> Facts["memory/repository"]
    Session --> Pool["evidence/pool"]
    Run --> Verify["evidence/verify 与 checks"]
    Verify --> Citations["evidence/citations"]
    Citations --> Prefix
    Jobs["jobs.worker"] --> Extract["memory/extract 或本机抽取"]
    Jobs --> Store
    Store --> Facts
```

[应用工厂](../backend/main.py)在生命周期内为每个应用创建存储、模型和 Agent，启动队列消费者以及可选的本机探活任务。关闭时取消并等待任务，再关闭模型与数据库。`api/reader.py` 处理书库、章节、阅读位置和原文预览，`api/assistant.py` 处理问答、查找、人物提及、关系和分析状态。输入由 `api/schemas.py` 校验。

[兼容入口](../backend/agent.py)仍接受 `run(key, revision, selection, question)`。`selection=None` 表示直接提问。`contracts.py` 定义请求、工具能力、模型动作、观察和复核结果。调用方只能指定书、版本、问题和可选区间。服务端从 `Store.visible` 得到 `Snapshot(book_id, revision, cursor)` 和裁剪后的 `Prefix`。原文使用规范化正文的 Unicode 码点半开区间。

## 一次问答如何运行

1. `guardrails/scope.py` 打开快照。`tasks/question.py` 判断问题类型并尝试在已读范围定位直接提问的主体。命中拒答规则时结束，简单位置查询走本地策略。
2. `runtime/orchestrator.py` 接收 `QuestionTools`、`ScopeGuard` 和可选模型。每次创建独立的 `Session`。启用且就绪的模型只处理需要规划的任务。`runtime/planner.py` 每轮验证一个动作，选证型适配器仍可只调用 `choose`。
3. `guardrails/actions.py` 根据锚点或已登记原句解析目标词，拒绝重复动作和伪造来源。`tools/registry.py` 分派 `search`、`relations`、`first` 和 `previous`。`finish` 由规划器处理。`tools/events.py` 仅为关系查询补查已读的显式交接。
4. `evidence/pool.py` 按位置去重并分配请求内编号。`runtime/state.py` 记录每步来源、返回编号与关系，构造本轮可选证据组。`runtime/reflection.py` 区分主动拒答、选择完整和组内漏选，重复根检索会停止规划。当前没有自动重选。
5. `runtime/local.py` 执行本地查找及补查。模型超时、连接故障或非法输出由 `runtime/fallback.py` 分类，复查进度后用新会话重跑规则。模型主动拒答或选证不足时不会用本地证据补成答案。
6. `evidence/verify.py` 调用 `checks/` 下的交接、归属、时间、数量和语气检查。`citations.py` 从已读原文重取引文、行号和标签。模型调用返回后及问答返回前复查版本。版本过期返回 `409 SCOPE_CHANGED`，书已删除返回 `404 BOOK_NOT_FOUND`。

预算集中在 [guardrails/budget.py](../backend/reading_agent/guardrails/budget.py)。每次最多查找 4 次，保留 8 段、共 2200 字符，引用最多 3 段。模型前台排队、规划与选证共享 12 秒。`telemetry.public_steps` 仅公开工具名、来源编号和命中编号。返回的 `items` 单独承载经核验的原文。

## 存储、模型与前端的边界

- `storage.py` 管理 SQLite 事务、书库、进度和队列。`migrations/v1.py` 集中原有建表语句和首次样书初始化，仍用 `user_version=1`。重启会恢复中断的任务。`jobs.py` 在提交抽取结果前检查书籍、版本与进度。
- `memory/extract.py` 提取显式关系，`resolve.py` 在可见引文中判断别名，`repository.py` 按书籍和流水线查询，要求 `end` 和 `max_input_end` 都不超过当前进度。关系查询可由存储层调整待处理块的优先级。规划器没有写入事实、修改进度或迁移数据库的动作。
- `llm/provider.py` 定义规划、选证和抽取能力，`llm/schemas.py` 与 `contracts.Action` 校验模型输出。`llm/prompts/` 分别维护三份提示及版本。`ENABLE_INFERENCE=0` 默认离线，`1` 指向本机 SGLang。`external` 仅用于显式配置的[前台开发模式](EXTERNAL_LLM.md)，后台继续使用本地规则。
- `frontend/src/main.tsx` 管理当前书籍与阅读状态。`Assistant.tsx` 保留请求、选区和标签页状态。`assistant/` 下的 `ProfileCard`、`MentionsView`、`RelationsView`、`AnswerView` 与 `ToolTrace` 分别渲染人物卡、提及、关系、引文和查找记录。旧响应缺少 `steps` 时沿用 `tools`。
- `tasks/profile.py` 提供已读提及与关系。`portrait.py` 只定义独立提供方协议和引文范围校验，没有生成端点或图片缓存。模型无法调用立绘、后台任务或数据库升级。

## 迁移与回滚

旧的 `planning.py`、`rules.py`、`evidence.py`、`joint.py`、`handoff.py`、`comparison.py`、`joins.py`、`inference.py`、`external.py` 保留原有导入入口。新代码直接使用 `reading_agent/` 下的实现。`backend.main.Change`、`backend.agent.Span` 及旧脚本仍然可用。

本次沿用主线决策和数据库格式，只有一套编排实现。`AGENT_VERSION` 双路径切换留给后续策略迁移。回滚时停止进程，保留数据目录，在原基线版本重新构建前端并启动即可。无需降级表结构或重建读者进度。
