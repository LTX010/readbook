# 阅读助手架构

[总提议 #43](https://github.com/LTX010/readbook/issues/43) 把语义判断交给模型，把可见范围、工具权限、证据和停止条件交给服务端。下图对应默认配置 `AGENT_VERSION=v2`、`ENABLE_INFERENCE=1` 且本机 SGLang 就绪时的问答路径。两种提问入口共用它。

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
    E --> A["大模型逐项分析证据"]
    A --> D{"自主反思"}
    D -->|缺证且有可追查线索| L["重新规划 · 最多一次"]
    L --> P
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

`finish` 结束查找。`first` 与 `previous` 继续供旧接口和离线策略使用。[工具注册表](../backend/reading_agent/tools/registry.py) 无文件、网络、进度写入、后台任务或立绘权限。工具不写队列优先级。后台 [jobs.py](../backend/jobs.py) 只向抽取器提供当前已读块，分批发送前复查版本，写回时再次验证书籍、版本和边界。记忆按书籍和处理版本隔离，重启后可复用。当前只持久化有出处的交付、帮助、同行和自称等显式关系，别名在可见原文中核对，不记录跨会话聊天。

## 反思与返回

1. [证据表](../backend/reading_agent/evidence/pool.py) 同区间复用 `E1` 至 `E8`。保留来源工具、上游编号、语气和最远输入位置。跨步依赖继承所有上游的 `max_input_end`。
2. 模型用 `Analysis.support` 按子目标列出可支持它的编号。[反思](../backend/reading_agent/runtime/reflection.py) 可选择完整引文或证据组、指出缺失目标并申请一次补查，或明确拒答。冲突、重复动作、补查没有新增和漏选必要成员均停止。没有可靠锚点或来源时不能重新规划。
3. [核验器](../backend/reading_agent/evidence/verify.py) 检查选择、已识别的归属及关系约束。每个子目标都必须有入选依据。每段满足 `0 ≤ start < end ≤ max_input_end ≤ cursor`。引文的字面内容、行号和标签由[原文回查](../backend/reading_agent/evidence/citations.py)生成。识别同名和复杂语义仍有局限，见[评测记录](EVALUATION.md)。
4. 模型通过校验返回 `EVIDENCE`，本地规则找到原句返回 `RAW_ONLY`，依据不足返回 `INSUFFICIENT` 和空列表。`steps` 只公开工具名、来源和命中编号。`tools` 记录公开阶段。响应不含内部目标、推理过程或未选原文。
5. `frontend/src/main.tsx` 与 `Assistant.tsx` 管理书籍、请求序号和选区。`api.ts` 核对响应范围。`assistant/` 中的组件展示提及、关系、引文和工具记录。旧响应缺少 `steps` 时仍可显示 `tools`。人物卡复用同一已读范围。`portrait.py` 只有独立提供方协议和输入校验，尚未接通图片生成。

## 兼容与回滚

| 配置 | 实际路径 |
| --- | --- |
| `ENABLE_INFERENCE=1` 和 `AGENT_VERSION=v2`（默认） | 自动连接本机 SGLang，模型就绪后使用上图流程 |
| `ENABLE_INFERENCE=0` | 不创建模型客户端。前台和后台均使用本地规则 |
| `ENABLE_INFERENCE=1` 和 `AGENT_VERSION=legacy` | 同一个 SGLang 适配器使用 `runtime/legacy.py` 的旧规划与选证协议 |
| `ENABLE_INFERENCE=external` | 仅显式配置的[开发模式](EXTERNAL_LLM.md)。使用兼容协议，后台使用本地规则 |

本机模型未就绪时，问答直接使用规则，后台暂停领取模型任务。探活恢复后，后续问答和后台任务自动使用模型。超时、服务错误、伪造编号或协议错误时，服务端先复查版本，再丢弃模型会话，最多创建一次独立的受限规则会话。`fallback` 标明原因。模型明确拒答、证据冲突或最终核验未通过时不会转为规则重答。

切换 `AGENT_VERSION` 后重启服务，通过 `/api/health` 的 `agent_version` 确认生效路径。数据库沿用原有表，`migrations/v1.py` 记录 `user_version=1`。回滚编排器无需修改数据库。旧的 `planning.py`、`rules.py`、`evidence.py`、`joint.py`、`handoff.py`、`comparison.py`、`joins.py`、`external.py` 保留导入兼容性，`inference.py` 另保留探活调度。业务实现集中在 `backend/reading_agent/`。依赖方向由[架构测试](../tests/agent/test_architecture.py)约束。
