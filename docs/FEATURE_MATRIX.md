# 能力与迁移记录

以 [#43](https://github.com/LTX010/readbook/issues/43) 和 [主线 2d0070a](https://github.com/LTX010/readbook/commit/2d0070a7e8d43aaffa57ec5623b068e2b7a57a9f) 为参照。这里把代码所在层、当前能运行的功能、后续迁移分别列出。阶段负责人以关联 Issue 的指派为准，历史作者只用于追溯。

## 当前实现

| 能力 | 代码位置 | 验证入口 |
| --- | --- | --- |
| 书架、正文、已读进度、预览和切书 | `backend/api/reader.py`、`frontend/src/main.tsx` | `test_auto_read.py`、`test_ui.py` |
| 两种提问入口、旧导入路径及响应字段 | `agent.py`、`api/assistant.py`、`reading_agent/contracts.py` | `test_agent.py`、`test_direct_agent.py`、`regression/test_station.py` |
| V2 理解、拆解、四种只读工具、逐项分析和反思补查 | `runtime/`、`tools/`、`llm/` | `integration/test_autonomous.py`、`integration/test_agent_provider.py` |
| 旧规划协议、离线策略、降级和双版本切换 | `runtime/legacy.py`、`local.py`、`fallback.py`、`backend/agent.py` | `test_planning.py`、`test_agent_protocol.py`、`test_external.py` |
| 已读范围、来源权限和依赖方向 | `guardrails/`、`contracts.py` | `agent/test_architecture.py`、`agent/test_boundaries.py`、`integration/test_queued_scope.py` |
| 已读 BM25、显式交接、联合选证和原句核验 | `bm25.py`、`evidence/` | `test_bm25.py`、`test_handoff.py`、`test_evidence.py`、`test_reasoning.py` |
| 持久化事实、别名核对、后台分批抽取和进度回退 | `memory/`、`storage.py`、`jobs.py`、`migrations/v1.py` | `test_recovery.py`、`integration/test_reader_storage.py` |
| 人物提及、关系、原文、查找记录和旧响应兼容 | `tasks/profile.py`、`frontend/src/assistant/` | `frontend/tests/assistant.mjs`、`frontend/tests/recovery.mjs` |
| 立绘输入范围与独立提供方协议 | `backend/portrait.py` | `agent/test_boundaries.py` 仅验证授权范围，不生成图片 |

测试路径相对于 `tests/`，前端路径从仓库根目录起算。各层职责见[阅读助手架构](AGENT_ARCHITECTURE.md)。V2 已有可控模型的跨章回归，真实模型尚未通过可答题验收。结果见[评测记录](EVALUATION.md)。

## 历史功能来源

下列 8 个历史 PR 均已关闭且未合入。表中的测试文件名用于定位历史提交的场景，后续迁移时需补充新 PR、合入提交和实测结果。#34、#36、#38 之间存在前后依赖，应先核对各自增加的行为。

| 需求与历史 PR | 原作者及提交 | 迁移状态与阶段 | 后续验收重点 |
| --- | --- | --- | --- |
| #20 人物形象 · [#25](https://github.com/LTX010/readbook/pull/25) | luicarus · [ecc729c](https://github.com/LTX010/readbook/commit/ecc729c7761085a7579d50c9cb54b018a4022fb9) | 身份、言行、按需立绘待迁移至 E | `test_profile.py`、`test_profile_agent.py`，含缓存回退与不可用状态 |
| #21 数值归属 · [#22](https://github.com/LTX010/readbook/pull/22) | LTX010 · [baf0558](https://github.com/LTX010/readbook/commit/baf05582fae09f74b6c457682fd39c5ea655855c) | 专项行为待迁移至 C | `test_agent_protocol.py` 中的门槛、实测值和出价人 |
| #31 混合检索 · [#32](https://github.com/LTX010/readbook/pull/32) | LTX010 · [46a4453](https://github.com/LTX010/readbook/commit/46a4453a33982faa9ecf810107e8395d62ea24e9) | 独立实验，保留 BM25 默认路径 | `test_rag_eval.py` 的召回率、误答和引文 |
| #33 联合核验 · [#34](https://github.com/LTX010/readbook/pull/34) | LTX010 · [c01956f](https://github.com/LTX010/readbook/commit/c01956f6aa0f940c2911562791f320f0101b8247) | 补充核验待迁移至 C | `test_grounding.py` 的必要证据缺失场景 |
| #35 无选区补查 · [#36](https://github.com/LTX010/readbook/pull/36) | LTX010 · [d336348](https://github.com/LTX010/readbook/commit/d336348a538f9b3e0ae86fb4f33df2c0342a738a) | 完整评测与检索策略待迁移至 A、B | `test_direct_recall.py` 的主体定位和每步来源 |
| #37 多引文归属 · [#38](https://github.com/LTX010/readbook/pull/38) | LTX010 · [5ccc411](https://github.com/LTX010/readbook/commit/5ccc411aeba8e13ef8cbc389f05f79dd6eb7c2aa) | 上下文与引文区分待迁移至 C | `test_joint_reasoning.py`、`test_reported_claims.py` |
| #39 自主复核 · [#41](https://github.com/LTX010/readbook/pull/41) | luicarus · [8769324](https://github.com/LTX010/readbook/commit/8769324861c946b2b180b3a961f4ecfb8e252f46) | 已有一次缺证补查，原候选重选待 C 验收 | `test_reflection.py` 分开统计缺证和漏选 |
| #40 长期记忆 · [#42](https://github.com/LTX010/readbook/pull/42) | luicarus · [599a6da](https://github.com/LTX010/readbook/commit/599a6dad894fcf0b57310e52c59d917448702ef0) | 已有持久化事实查询，完整事件索引与旧库补建待 D 验收 | `test_memory.py`、`eval_memory.py` 检查重启、回退、重读和同名 |

## 分阶段验收

| 阶段 | 后续任务与关联来源 | 验收依据 |
| --- | --- | --- |
| [A · #44](https://github.com/LTX010/readbook/issues/44) | #3 逐题诊断、#19 阅读器集成。#17 已关闭，#18 和 #24 已合入 | 冻结题集、逐题诊断等价性、切书与迟到响应 |
| [B · #45](https://github.com/LTX010/readbook/issues/45) | 真实 SGLang 跨章规划及新旧路径切换 | 服务标识、规划和选证调用、提前读点与回退 |
| [C · #46](https://github.com/LTX010/readbook/issues/46) | 联合证据与有限修正 | 反例拒答、缺证和漏选分类、预算 |
| [D · #47](https://github.com/LTX010/readbook/issues/47) | 长期事件与明确身份 | 旧库升级、依赖边界、书籍和流水线隔离 |
| [E · #48](https://github.com/LTX010/readbook/issues/48) | 人物形象和前端呈现 | 原文核验、按需授权、撤销和降级 |
| [F · #49](https://github.com/LTX010/readbook/issues/49) | #4 团队跨章目标和联合验收 | 双入口盲测、未读替换、回归和部署回滚 |
| 独立排期 | #8 桌面应用 | 启动命令、健康检查、数据目录保持兼容 |
