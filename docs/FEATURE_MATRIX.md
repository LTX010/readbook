# 阅读 Agent 功能矩阵

[阶段 A · #44](https://github.com/LTX010/readbook/issues/44) 以 2026-12-27 的 [主线 `2d0070a7e8d43aaffa57ec5623b068e2b7a57a9f`](https://github.com/LTX010/readbook/commit/2d0070a7e8d43aaffa57ec5623b068e2b7a57a9f) 为基线。本表追踪 [#43 第 5 节](https://github.com/LTX010/readbook/issues/43) 的 12 个旧 Issue 和 8 个旧 PR。主线已有的直接提问、分支上的补查改进、阶段 A 新增的双入口评测分别验收。

**如何读表**　来源列记录旧提交。负责人、新 PR 和合入 SHA 留给本轮工作，`—` 表示尚无记录。旧任务关闭后保留来源。迁移时按“待迁移 → 开发中 → 已合入 → 已验收”更新，最后一步需附目标分支上可复跑的结果。暂缓或取消时注明原因。

## 主线已有

在 `2d0070a` 的隔离副本中重新构建前端并运行全套测试。**342 项通过，0 项跳过**，其中 `tests/test_ui.py` 36 项通过。模型相关用例使用可控响应。下表列出每项能力的回归入口和这次运行的结果，计数包含参数化用例。

| 能力与读者场景 | 来源 Issue / PR 与提交 | 代码入口与回归用例 | 当前状态 · 迁移阶段 | 负责人 | 新 PR / 合入 SHA | 验收证据 |
| --- | --- | --- | --- | --- | --- | --- |
| **导入与删除**　导入带表情符号的 TXT，查找人名后删除书籍 | 初版 `0f36f3d` | `backend/main.py` 的 `upload`、`delete`<br>`tests/test_agent.py::test_unicode_chapter_and_restart` | 已合入 · A | 待认领 | — / — | 1 项通过，删除后读页返回 404 |
| **视口恢复**　跳到长章中段，重启后从原位置续读 | #26 / #24 `79393fa` | `backend/storage.py` 的 `Store.progress`<br>`tests/test_auto_read.py::test_large_chapter_windows_and_shelf_restart` | 已合入 · A | 待认领 | — / — | 1 项通过，恢复浏览位置时已读边界仍为 0 |
| **自动已读**　连续读完一章后开放这一章，跳章时保留原边界 | #18 `e19ddd6`、#24 `79393fa` | `frontend/src/useAutoRead.ts`、`backend/storage.py`<br>`tests/test_ui.py::test_automatic_chapter_progress`<br>`tests/test_auto_read.py::test_auto_progress_cannot_skip_or_rewind` | 已合入 · A | 待认领 | — / — | 8 项通过，覆盖前台计时、跳读和保存重试 |
| **进度回退**　退到写信人自述之前，回查时看不到那句自述 | 初版 `0f36f3d` | `backend/storage.py` 的 `Store.visible`、`Store.progress`<br>`tests/test_agent.py::test_progress_and_evidence` | 已合入 · A | 待认领 | — / — | 1 项通过，旧版本返回 409，越界回查返回 422 |
| **按书隔离**　在第二本书查第一本书的人名 | 初版 `0f36f3d` | `backend/main.py` 的 `find`<br>`tests/test_agent.py::test_cross_book_find_and_revision` | 已合入 · A | 待认领 | — / — | 1 项通过，两本书分别保持自己的读点 |
| **原文回查**　从人名卡、回答或关系打开原句，关闭后继续阅读 | #2 `d1c9a1c`、#18 `e19ddd6` | `backend/main.py` 的 `source`、`frontend/src/Assistant.tsx`<br>`tests/test_ui.py::test_card_answer_and_relation_sources` | 已合入 · A | 待认领 | — / — | 1 项通过，原句高亮，选区、问题和进度保留 |
| **关系方向**　区分“他帮了谁”和“谁帮了他” | #1 `35410a1`、修正 `144bcb8` | `backend/agent.py` 的 `ReadingTools.relations`<br>`tests/test_agent.py::test_relation_questions_filter_type_and_direction` | 已合入 · A | 待认领 | — / — | 1 项通过，主动、被动问法分别核对 |
| **BM25 检索**　从长篇中段找交接记录，回退后隐藏该记录 | #12 / #14 `5d94b7d`、#27 / #29 `96c4845` | `backend/bm25.py`、`backend/text.py`<br>`tests/test_bm25.py`、`tests/test_indexed_clues.py` | 已合入 · A | 待认领 | — / — | 19 + 12 项通过，含增量索引、排序和后文替换 |
| **后台队列**　中断后继续整理已读块，丢弃回退或删书前的结果 | #1 `35410a1`、#18 `e19ddd6` | `backend/jobs.py` 的 `worker`、`backend/storage.py` 的 `Store.finish`<br>`tests/test_agent.py::test_stale_job_and_resume`<br>`tests/test_recovery.py::test_failure_retry_and_writeback` | 已合入 · A | 待认领 | — / — | 3 项通过，覆盖重启、重试与过期写回 |
| **直接与划选提问**　有无选区都能追问接手人后来把物品藏在哪里 | #23 / #18 `e19ddd6`、#28 / #30 `2d0070a` | `backend/planning.py` 的 `direct_tools`、`backend/handoff.py`<br>`tests/test_handoff.py::test_follow_recipient_across_chapters` | 已合入 · A | 待认领 | — / — | 3 项通过，直接提问、选人、选物都引两句 |
| **模型规划与选证**　沿第一步找到的收件人，回查其早先出现的位置 | 初版 `0f36f3d` | `backend/agent.py` 的 `ReadingAgent.run_model`、`backend/inference.py`<br>`tests/test_planning.py::test_http_decisions_follow_observed_person` | 已合入 · A | 待认领 | — / — | 2 项通过，模拟服务每题收到 3 次规划和 1 次选证请求 |
| **外部模型适配**　显式启用后用已读原句提问，后台整理留在本机 | #9 `b76f3c7` | `backend/external.py`、`backend/main.py`<br>`tests/test_external.py::test_foreground_only_and_multi_step` | 已合入 · A | 待认领 | — / — | 1 项通过，模拟请求未带书名、未读段落和书籍编号 |
| **成组引文与证据链**　问答或交接缺一段时拒答 | #10 / #11 `98fcb2e`、#13 / #15 `83b12f9` | `backend/planning.py` 的 `Session.select_model`、`chain_evidence`<br>`tests/test_agent_protocol.py::test_evidence_group_is_a_hint_not_permission_to_append`<br>`tests/test_reasoning.py::test_valid_model_ids_cannot_hide_a_missing_link` | 已合入 · A | 待认领 | — / — | 7 项通过，模型只选一段时没有擅自补引 |
| **规则降级**　模型给出非法动作或连接中断时，仍能查已读原文 | 初版 `0f36f3d`、#18 `e19ddd6` | `backend/agent.py` 的 `ReadingAgent.run`、`run_local`<br>`tests/test_planning.py::test_bad_actions_restart_cleanly`<br>`tests/test_recovery.py::test_transport_failure_degrades_until_probe_recovers` | 已合入 · A | 待认领 | — / — | 10 项通过，重建规则会话，区分超时与服务不可用 |

## 分支待迁移

8 个旧 PR 均未合入基线，其中 #25、#41、#42 已关闭。每行的 `基底..末端` 标明要核对的增量，路径和运行结果属于**末端提交的独立副本**。用例数按所列测试文件或节点统计，包含这些文件中原有的用例。迁移后还要在目标分支复跑。

| 能力与读者场景 | 来源 Issue / PR 与增量 | 代码入口与回归用例 | 当前状态 · 迁移阶段 | 负责人 | 新 PR / 合入 SHA | 验收证据与待验证项 |
| --- | --- | --- | --- | --- | --- | --- |
| **人物形象**　区分同名人物，回查身份和言行，点击才生成立绘 | [#20][i20] / [#25][p25]<br>`a72546a..ecc729c` | `backend/profile.py`、`backend/portrait.py`、`frontend/src/CharacterProfile.tsx`<br>`tests/test_profile.py`、`tests/test_profile_agent.py` | 待迁移 · E | 待认领 | — / — | 旧版 24 项通过。待验证样书适配、无图保留文字卡、切人和回退后旧图失效 |
| **数值归属**　区分门槛与实测值，核实出价人、物品和金额 | [#21][i21] / [#22][p22]<br>`83b12f9..baf0558` | `backend/joint.py`、`backend/evidence.py`<br>`tests/test_agent_protocol.py` | 待迁移 · C | 待认领 | — / — | 旧版 92 项通过。待验证不同发言人、分段报价和后置否认 |
| **混合检索实验**　换说法找旧线索，同时检查缺证时是否误答 | [#31][i31] / [#32][p32]<br>`2d0070a..46a4453` | `scripts/eval_rag.py`、`scripts/rag_vectors.py`<br>`tests/test_rag_eval.py` | 实验待迁移 · 独立排期 | 待认领 | — / — | 旧版 11 项通过。真实向量对照待验证，分别比较召回、误答与最终引文。沿用 BM25，避免相似但无关的段落引入误答 |
| **联合核验**　沿多段原文追问，中间缺少必要依据时拒答 | [#33][i33] / [#34][p34]<br>`2d0070a..c01956f` | `backend/grounding.py`、`backend/references.py`<br>`tests/test_grounding.py` | 待迁移 · C | 待认领 | — / — | 旧版 97 项通过。待验证逐段删证、主体冲突与回退 |
| **无选区补查**　直接问跨章问题，先确定主体再沿原句找下一个人 | [#35][i35] / [#36][p36]<br>`c01956f..d336348` | `backend/query.py`、`backend/traversal.py`、`scripts/eval_semantic.py`<br>`tests/test_direct_recall.py`<br>`tests/test_eval_semantic.py::test_direct_runner_counts_only_answerable_cases_and_not_the_twin` | 待迁移 · A 评测、B 检索 | 待认领 | — / — | 旧版 171 项通过。阶段 A 已在本地验证直接模式的主请求与重放均无选区，B 待验证主体定位和每步来源 |
| **多引文归属**　分清说话人、转述人和物品类别，保留必要上下文 | [#37][i37] / [#38][p38]<br>`d336348..5ccc411` | `backend/reasoning.py`、`backend/claims.py`<br>`tests/test_joint_reasoning.py`、`tests/test_reported_claims.py` | 待迁移 · C | 待认领 | — / — | 旧版 446 项通过。待验证核验所需的上下文与展示给读者的引文分别处理 |
| **证据复核**　交接或时间对照缺证时补查，候选齐全但漏选时重选 | [#39][i39] / [#41][p41]<br>`2d0070a..8769324` | `backend/evidence_review.py`、`backend/agent.py`<br>`tests/test_reflection.py` | 待迁移 · C | 待认领 | — / — | 旧版 37 项通过。待验证只修正一轮、本机重选需启用、主动拒答后停止 |
| **长期记忆**　重启后追踪物品流转，回退到揭示前隐藏别名关联 | [#40][i40] / [#42][p42]<br>`2d0070a..599a6da` | `backend/memory.py`、`backend/storage.py`<br>`tests/test_memory.py`<br>`python scripts/eval_memory.py` | 待迁移 · D | 待认领 | — / — | 旧版 33 项通过。脚本测 19 个读点，10 个可答读点完整命中由 2 增至 10。待验证旧库补建、重读、同名隔离和删书 |

### 迁移时的依赖

- #34 → #36 → #38 逐层叠加。#36 已同步 #34，按表中相邻提交比较。阶段 A 只参考 #36 的 `--direct` 和重放测试，保留基线问答行为。
- #25 只取 #17 末端 `a72546a` 之后的 `ff58630` 和 `ecc729c`。旧测试依赖 `backend.storage.GUIDE`，主线使用《雾港来信》。迁入时用独立样例复现别名揭示，保留主线阅读器和样书。
- #25 的 `Session.record` 登记证据，#41 的同名方法记录复核，#42 用 `Session._record` 登记记忆命中。合并前先分开这两种职责，再核对各自的选证入口。

## 全新或待补齐

阶段 A 的本地结果来自评测工具提交 `b58b3d3`，详见[复跑与基线](EVALUATION.md)。分支自测与主线验收分开记录。B、C 再调整决策，F 联合验收。

| 能力与读者场景 | 来源 Issue 与基线 | 代码入口与对照用例 | 当前状态 · 迁移阶段 | 负责人 | 新 PR / 合入 SHA | 验收证据与待验证项 |
| --- | --- | --- | --- | --- | --- | --- |
| **双入口问答契约**　直接问或划选后问，回查同一读点的引文 | #44 A2 `2d0070a` | `backend/main.py` 的 `ask`<br>`tests/test_ask_contract.py` | 分支自测通过 · A | 待认领 | — / — | 30 项通过。覆盖省略选区、显式 `null`、合法选区、三种状态及两类 422、404、409、503，含原文逐字回查 |
| **逐题证据诊断**　定位“依据不足”发生在路由、检索、选择还是核验 | [#3][i3]、#44 A3 `2d0070a` | `scripts/eval_semantic.py`、`scripts/evidence_diagnostics.py`<br>`tests/test_eval_semantic.py`、`tests/test_evidence_diagnostics.py` | 分支自测通过 · A | 待认领 | — / — | 16 + 19 项通过。开关前后 390 个主请求和 336 次重放一致，可控模型下 `seed-05` 两个入口的规划与选证均为 0 |
| **真实模型前台基线**　核实回答是否经过本机规划和选证 | #44 A4 `2d0070a` | `scripts/eval_semantic.py` 的 `advance`、`backend/inference.py`<br>`python scripts/eval_semantic.py --suite v2 --engine sglang` | 待补齐 · A | 待认领 | — / — | 真实模型未验证。服务就绪后按[评测说明](EVALUATION.md)分入口记录实际调用、跳过、故障与降级。基线预建规则关系索引 |
| **统一执行状态与工具协议**　跨章追问时只沿已读证据继续查找 | #43 `2d0070a` | `backend/planning.py` 的 `Session.execute`、`backend/agent.py`<br>`tests/test_planning.py::test_stop_conditions_and_budget` | 待新增 · B | 待认领 | — / — | 对照 1 项通过。待验证统一的进度快照、动作来源和预算，以及 `seed-05` 三段取证与提前读点拒答 |
| **统一核验与修正**　证据不齐时区分缺少事实和模型漏选 | #43 `2d0070a` | `backend/agent.py` 的 `ReadingTools.verify`、`backend/evidence.py`<br>`tests/test_reasoning.py::test_valid_model_ids_cannot_hide_a_missing_link` | 待新增 · C | 待认领 | — / — | 对照 2 项通过。待验证共用证据表、冲突拦截、补查与重选共享预算 |
| **真实模型全流程**　断网启动、导书、阅读、后台抽取，再提问和回查 | #43 `2d0070a` | `backend/jobs.py`、`backend/inference.py`、`frontend/src/Assistant.tsx`<br>`tests/test_recovery.py::test_disconnect_and_resume_without_manual_retry` | 待补齐 · F | 待认领 | — / — | 模拟断连恢复 1 项通过。真实全流程待验证，需有后台抽取、前台推理、服务离线恢复和版本回滚记录 |

## 旧任务复查与独立排期

| 能力与读者场景 | 来源 Issue / PR 与提交 | 代码入口与回归用例 | 当前状态 · 迁移阶段 | 负责人 | 新 PR / 合入 SHA | 验收证据与待验证项 |
| --- | --- | --- | --- | --- | --- | --- |
| **跨章问答团队目标**　追查多次转交，读点提前后不透露后续 | [#4][i4]、#43 `2d0070a` | `backend/handoff.py`、`scripts/eval_semantic.py`<br>`tests/test_handoff.py::test_rewind_and_unread_replacement` | 待联合验收 · F | 待认领 | — / — | 基线 1 项通过。待验证两种入口在同一模型下的回退、未读后文替换与逐题退化 |
| **阅读器集成**　自动已读、查目录、三栏提问，切书后丢弃迟到响应 | [#19][i19]、[#17][p17] `a72546a`、[#18][p18] `e19ddd6`、[#24][p24] `79393fa` | `frontend/src/main.tsx`、`frontend/src/Assistant.tsx`<br>`tests/test_ui.py` | 分支自测通过 · A | 待认领 | — / — | #17 已关闭，未单独合入。#18 整合自动已读、目录和直接提问，#24 随后合入长章与断点恢复。主线 36 项通过。阶段 A 分支 38 项通过，覆盖三个提问栏、切书、回退和迟到响应 |
| **桌面安装包**　双击启动，升级后保留书库与阅读进度 | [#8][i8]、#43 `2d0070a` | `scripts/start.sh`、`scripts/start.ps1`、`backend/main.py` 的 `create_app` 与 `/api/health`<br>`tests/test_auto_read.py::test_large_chapter_windows_and_shelf_restart` | 暂缓 · 独立排期 | 待认领 | — / — | Web 续读对照 1 项通过。各平台安装、健康检查、数据目录和升级待验证，打包可独立交付，不阻塞阶段 A |

## 复跑与更新

在对应提交的独立副本中，按 [README](../README.md) 安装依赖、激活 Python 环境。下列命令在项目根目录的 POSIX shell 中执行。运行界面测试前先构建该版本的前端，确认 Node 和 jsdom 可用。单项复跑时，将表里的测试文件或 `文件::函数` 直接接在 `python -m pytest -q -rs` 后。

```sh
(cd frontend && node_modules/.bin/tsc --noEmit && node_modules/.bin/vite build)
python -m pytest -q -rs --tb=short
python -m pytest -q -rs tests/test_agent.py::test_progress_and_evidence
```

基线实测使用 Python 3.12.16、pytest 9.2.0、Node 24.24.0 和 Vite 7.3.8。测试有 1 条 Starlette 对 httpx 测试客户端的弃用警告。#32 初跑因缺少 NumPy 跳过 1 项，隔离环境加入 NumPy 2.3.5 后重跑该文件，11 项全部通过。

旧分支可按来源 PR 的提交号定位。已有对应 Git 对象时，可直接检查增量与原测试，无需切换当前分支。

```sh
git diff --stat c01956f..d336348
git show d336348:tests/test_direct_recall.py
```

[i3]: https://github.com/LTX010/readbook/issues/3
[i4]: https://github.com/LTX010/readbook/issues/4
[i8]: https://github.com/LTX010/readbook/issues/8
[i19]: https://github.com/LTX010/readbook/issues/19
[i20]: https://github.com/LTX010/readbook/issues/20
[i21]: https://github.com/LTX010/readbook/issues/21
[i31]: https://github.com/LTX010/readbook/issues/31
[i33]: https://github.com/LTX010/readbook/issues/33
[i35]: https://github.com/LTX010/readbook/issues/35
[i37]: https://github.com/LTX010/readbook/issues/37
[i39]: https://github.com/LTX010/readbook/issues/39
[i40]: https://github.com/LTX010/readbook/issues/40
[p17]: https://github.com/LTX010/readbook/pull/17
[p18]: https://github.com/LTX010/readbook/pull/18
[p22]: https://github.com/LTX010/readbook/pull/22
[p24]: https://github.com/LTX010/readbook/pull/24
[p25]: https://github.com/LTX010/readbook/pull/25
[p32]: https://github.com/LTX010/readbook/pull/32
[p34]: https://github.com/LTX010/readbook/pull/34
[p36]: https://github.com/LTX010/readbook/pull/36
[p38]: https://github.com/LTX010/readbook/pull/38
[p41]: https://github.com/LTX010/readbook/pull/41
[p42]: https://github.com/LTX010/readbook/pull/42
