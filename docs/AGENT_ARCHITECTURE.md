# 阅读助手架构

[总提议 #43](https://github.com/LTX010/readbook/issues/43) 把语义判断交给模型，把可见范围、工具权限、证据和停止条件交给服务端。下图对应显式试用配置 `AGENT_VERSION=v2`、`ENABLE_INFERENCE=1` 且本机 SGLang 就绪时的问答路径。两种提问入口共用它。

```mermaid
flowchart TD
    Q["用户提问 · 直接或划选"] --> S["阅读进度安全检查"]
    S --> U["SGLang + LLM<br/>语义理解 · 任务拆解 · 自主规划"]
    U --> P["模型自主选择工具"]
    P --> T["原文检索"]
    P --> H["人物查询"]
    P --> R["关系查询"]
    P --> M["长期记忆"]
    T --> E["登记原文、证据编号和来源依赖"]
    H --> E
    R --> E
    M --> E
    E -->|还有子任务和预算| P
    E --> K{"核对全部候选与冲突"}
    K -->|存在冲突或无法核实| N
    K -->|有来源的事实缺口| L
    K -->|证据可供选择| A["大模型逐项分析证据"]
    A --> D{"自主反思"}
    D -->|缺证且有可追查线索| L["重新规划 · 最多一次"]
    L --> P
    D -->|合法漏选且本机允许| X2["固定候选重新选择一次"]
    X2 --> V
    D -->|证据充分并显式选证| V["原文、归属、依赖和阅读进度校验"]
    V -->|通过| O["返回引文和原文入口"]
    V -->|证据不通过| N["依据不足"]
    D -->|冲突、拒答或无法补查| N
    N --> C["复查进度后返回空引文"]
    V -->|进度已变| X["丢弃请求"]
    C -->|进度已变| X
    J["本机后台队列 · 仅已读块"] -.-> F[("SQLite 事实与出处")]
    F -.-> R
    F -.-> M
```

## 请求边界

[HTTP 路由](../backend/api/assistant.py) 和 [ReadingAgent.run](../backend/agent.py) 接收书籍、预期进度版本、问题和可选选区。`guardrails/scope.py` 向服务端取得已读前缀。客户端与模型都无法扩大它。明确询问后文的请求直接返回依据不足。没有被旧规则识别的复合问法可以交给新版模型。

- 每次请求独占 `runtime/state.py` 的 `Session`。模型排队完毕、每次等待返回后、降级前和最终返回前都复查进度。回退或推进导致版本变化时返回 `409 SCOPE_CHANGED`，书籍被删除时返回 `404 BOOK_NOT_FOUND`。
- [编排器](../backend/reading_agent/runtime/orchestrator.py) 统一控制执行顺序。前台模型的排队和各阶段共用 12 秒。最多 4 次工具查找、8 段候选、2,200 个候选字符、3 段最终引文，重新规划也计入同一预算。
- [规划器](../backend/reading_agent/runtime/planner.py) 接受 `TaskPlan` 的 1 至 3 个子目标。每个子目标最多发起一次查找，可提前结束。首步使用有效选区或在问题和已读正文中同时定位到的原词。没有锚点时仅能检索原文。换词时必须提供本次证据编号和其中连续出现的 1 至 24 个无空白字符。
- `llm/sglang.py` 使用本机结构化输出。`llm/schemas.py` 按当前阶段限定可用字段与编号。模型输出再次经过服务端校验。`llm/prompts/workflow.py` 记录新版协议提示的版本。

## 四种只读工具

| 模型动作 | 实现与边界 |
| --- | --- |
| `search` 原文检索 | `tools/search.py` 和 `unbound.py` 在已读正文中找候选，支持没有选区的请求 |
| `person` 人物查询 | `tools/person.py` 根据字面名称回查首次、上次和其他提及所在的原文 |
| `relations` 关系查询 | `tools/relations.py` 合并当前可见的事实和原文中的显式关系 |
| `memory` 长期记忆 | `tools/events.py` 只查 SQLite 已持久化的书内事实。无结果时区分索引未就绪与未命中 |

`finish` 结束查找。`first` 与 `previous` 在对应的位置问题中可用，上一处按锚点区分。[工具注册表](../backend/reading_agent/tools/registry.py) 无文件、网络、进度写入、后台任务或立绘权限。工具不写队列优先级。后台 [jobs.py](../backend/jobs.py) 只向抽取器提供当前已读块，分批发送前复查版本，写回时再次验证书籍、版本和边界。记忆按书籍和处理版本隔离，重启后可复用。关系事实与事件分别存储。事件记录包括出处、原动词、物品、交付方向、别名揭示和歧义线索，派生身份关联只存在于本轮请求。

## 反思与返回

1. [证据表](../backend/reading_agent/evidence/pool.py) 同区间复用 `E1` 至 `E8`。保留来源工具、上游编号、语气和最远输入位置。跨步依赖继承所有上游的 `max_input_end`。
2. 模型用 `Analysis.support` 按子目标列出可支持它的编号。[反思](../backend/reading_agent/runtime/reflection.py) 可选择完整引文或证据组、指出缺失目标并申请一次补查，或明确拒答。协同核验先检查全部候选，再区分组内必选证据、消歧上下文和实际展示段落。只有合法漏选且能唯一确定缺项时，显式启用 `ENABLE_LOCAL_RESELECTION=1` 的本机模型才可固定候选再选一次。补查和重选共用一次机会。两次结果不能拼接。冲突、明确拒答、重复动作、补查无新增或修正后仍缺证均停止。
3. [核验器](../backend/reading_agent/evidence/verify.py) 检查选择、已识别的归属及关系约束。每个子目标都必须有入选依据。每段满足 `0 ≤ start < end ≤ max_input_end ≤ cursor`。引文的字面内容、行号和标签由[原文回查](../backend/reading_agent/evidence/citations.py)生成。识别同名和复杂语义仍有局限，见[评测记录](EVALUATION.md)。
4. 模型通过校验返回 `EVIDENCE`，本地规则找到原句返回 `RAW_ONLY`，依据不足返回 `INSUFFICIENT` 和空列表。`steps` 只公开工具名、来源和命中编号。`tools` 记录公开阶段。响应不含内部目标、推理过程或未选原文。
5. `frontend/src/main.tsx` 与 `Assistant.tsx` 管理书籍、请求序号和选区。`api.ts` 核对响应范围。`assistant/` 中的组件展示提及、关系、引文和工具记录。旧响应缺少 `steps` 时仍可显示 `tools`。[人物卡](../backend/reading_agent/runtime/profile.py)使用同一快照和证据表分栏核验。签发的卡片引用绑定书、阅读版本、选区、同名候选及外貌证据。只有读者点击后才允许调用已注入的本机图片提供方。未配置时保留文字和依据。图像提供方与外部文字授权相互独立。

## 兼容与回滚

| 配置 | 实际路径 |
| --- | --- |
| `ENABLE_INFERENCE=1` 和 `AGENT_VERSION=v2`（显式试用） | 自动连接本机 SGLang，模型就绪后使用上图流程 |
| `ENABLE_INFERENCE=0` | 不创建模型客户端。前台和后台均使用本地规则 |
| `ENABLE_INFERENCE=1` 和 `AGENT_VERSION=legacy`（迁移期默认） | 同一个 SGLang 适配器使用 `runtime/legacy.py` 的旧规划与选证协议 |
| `ENABLE_INFERENCE=external` | 仅显式配置的[开发模式](EXTERNAL_LLM.md)。使用兼容协议，后台使用本地规则 |

本机模型未就绪时，问答直接使用规则，后台暂停领取模型任务。探活恢复后，后续问答和后台任务自动使用模型。超时、服务错误、伪造编号或协议错误时，服务端先复查版本，再丢弃模型会话，最多创建一次独立的受限规则会话。`fallback` 标明原因。模型明确拒答、证据冲突或最终核验未通过时不会转为规则重答。

切换 `AGENT_VERSION` 后重启服务，通过 `/api/health` 的 `agent_version` 确认生效路径。数据库保留书籍、阅读状态、关系事实与队列，事件索引迁移至 `user_version=3`。回滚编排器无需修改数据库。旧的 `planning.py`、`rules.py`、`evidence.py`、`joint.py`、`handoff.py`、`comparison.py`、`joins.py`、`external.py` 保留导入兼容性，`inference.py` 另保留探活调度。业务实现集中在 `backend/reading_agent/`。依赖方向由[架构测试](../tests/agent/test_architecture.py)约束。

### 事件索引与备份

- 首次升级前用 SQLite 在线备份，或在完全停写并确认 WAL 已合并后备份。在副本上验证后再切换数据目录。[版本检查](../backend/migrations/events.py) 在建表前进行，支持新库、原结构 v1 和 #42 的试验结构 v2。试验库只重建派生事件，未知结构拒绝启动。迁移事务同时更新表、索引及版本。
- 领取块时保存处理版本与唯一标识。写回要核对同一条运行任务、书籍、阅读版本与已读范围。进度变化重新排队未完成的稳定块，尾块失效时级联删除对应事件。空块也记完成。旧关系块单独补建事件，无需再次调用模型。
- 事件工具沿用 `memory` 名称。选择前核对来源、交接方向与关联依赖。索引未就绪允许再查原文。不能用局部命中推断当前保管人。回退会撤销依赖未来揭示的关联。记忆对照可用 `ENABLE_EVENT_MEMORY=0`，关闭后仍保留普通原文检索。
- 回退先设 `AGENT_VERSION=legacy` 并重启，检查健康接口和最新进度。若必须降版，先停写并保留升级后的完整库，在新目录还原已验证的备份。逐本核对并迁回新增书、删除、视口和进度后才可切换。禁止用旧备份直接覆盖读者目录。[恢复演练](../tests/integration/test_agent_rollback.py) 使用临时副本。
