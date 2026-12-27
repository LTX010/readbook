# 阅读 Agent 评测与重构基线

[阶段 A · #44](https://github.com/LTX010/readbook/issues/44) · [V2 总任务](https://github.com/LTX010/readbook/issues/43) · [功能矩阵](FEATURE_MATRIX.md)

本阶段冻结双入口的实际行为。**真实 SGLang 质量基线未验证**。规则与可控模型结果分开报告。优先看同一问题的原文区间、查找步骤和模型参与情况，再比较总分。

## 复现环境

| 项目 | 2026-12-27 记录 |
| --- | --- |
| 重构前主线 | `2d0070a7e8d43aaffa57ec5623b068e2b7a57a9f` |
| 阶段 A 评测工具 | `b58b3d35d20313580008dceccba06f435ecdf8c5`，运行时工作区干净 |
| V1 / V2 数据目录的 Git 树 ID | `70b00e04d5284ced2e12db02b839089961ef9206` / `a2ea3dc093a70d86392eba724e27659e6a520c48` |
| 提示与模型协议 | 工具版本的 `backend/inference.py`，Git 对象 `552fffdfde07e518f4741c5a76990ba52c5c9efc` |
| 设备与版本 | Apple M5，macOS 26.0 arm64，Python 3.12.16，pytest 9.2.0，FastAPI 0.168.4，httpx 0.29.0，Node 24.24.0，Vite 7.3.8 |
| 运行与索引 | 2026-12-27 18:08 北京时间开始，每组单独启动进程和临时 SQLite。`eval-rules` 在每个读点预建相同的规则关系索引 |
| 固定预算 | 最多 4 步查找、8 段候选、2,200 字符、3 段引文。模型等待、规划与选证共用 12 秒 |

上述 SHA 分别用于重现旧行为和复跑诊断。旧提交没有 `--direct` 与 `--diagnose-evidence`。做原版对照时，在隔离副本中只把评测器向主请求和重放共用的 `anchor = Span(*case.selection)` 替换成 `anchor = None` 即可运行直接入口。原版划选入口保持原样。不要把其他 PR 临时组合的分数填到这里。

## 快速复跑

在项目根目录按 [README](../README.md) 安装依赖。以下命令使用已激活的 Python 虚拟环境及 POSIX shell，Windows 可使用项目的 `.venv\Scripts\python.exe`。运行界面测试前先构建前端并确认 Node 与 jsdom 可用。

```sh
uv sync --frozen --python 3.12
. .venv/bin/activate
npm ci --prefix frontend
npm run build --prefix frontend
python -m pytest -q -rs --tb=short
ruff check backend scripts tests
```

原有命令和默认报告保留。`--direct` 在主请求和后文重放都不传选区。`--diagnose-evidence` 另写一份脱敏诊断。建议每轮使用新的输出目录，避免混用不同版本的报告。

```sh
run=".cache/phase-a/$(git rev-parse --short HEAD)-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$run"
for suite in v1 v2
do
    python scripts/eval_semantic.py --suite "$suite" --engine rules --diagnose-evidence --output "$run/$suite-selected-rules.json"
    python scripts/eval_semantic.py --suite "$suite" --engine rules --direct --diagnose-evidence --output "$run/$suite-direct-rules.json"
    python scripts/evidence_diagnostics.py "$run/$suite-selected-rules.diagnostics.json" "$run/$suite-direct-rules.diagnostics.json"
done
```

对照组去掉 `--diagnose-evidence`，另选 `--output` 文件名。脚本按题号和读点比较两份诊断，要求报告版本、题集、引擎、模型标识、代码提交和数据版本相符，位置参数依次为划选、直接。比较过程不再请求模型。使用未提交改动时，Git 提交号不能描述本地差异，正式结果请从干净提交生成。

| 输出 | 用途 |
| --- | --- |
| `NAME.json` | 原逐题结果和判分。含题目、标注、引文，仅保存在本地 |
| `NAME.diagnostics.json` | 开启诊断时生成。保留脱敏区间、编号、原因、计数与时间。主报告的 `diagnostic_run_id` 应与此文件的 `run_id` 相同 |
| 未指定 `--output` | 旧版规则模式仍写 `.cache/semantic-rules.json` 或 `.cache/semantic-v2-rules.json`。直接入口增加 `-direct`，启用诊断时增加本轮唯一编号 |

退出码 0 表示评测已完成且未触发失败条件，普通模式允许错题。退出码 1 表示发生模型降级，或 `--strict` 模式下存在错题。退出码 2 包括安全异常、原文不一致、参数错误、模型探活失败和采集故障。以终端提示区分原因。探活或采集失败不发布本轮报告，不能拿原路径中的旧文件充当本轮成绩。只提交汇总、题号和可公开的复现方法。

## 规则对照结果

每个读点使用相同的书籍前缀。划选入口传标注区间，直接入口只传问题和服务端版本。判分器要求状态正确、引文区间集合与标注完全一致、无重复、文本逐字匹配、语气正确且无越界等问题。`quotes.exact` 只检查返回的片段是否逐字来自所标位置，不能用它代替整题通过率。

| 题集 · 入口 | 总通过 | 可答题通过 | 可答错拒 | 应拒误答 | 逐字一致 | 未读后文替换 | P50 / P95 毫秒 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| V1 划选 | 45/45 | 30/30 | 0 | 0/15 | 36/36 | 18/18 | 0.208 / 0.859 |
| V1 直接 | 38/45 | 23/30 | 7 | 0/15 | 29/29 | 18/18 | 0.245 / 1.664 |
| V2 划选 | 106/150 | 56/100 | 23 | 0/50 | 102/102 | 150/150 | 0.155 / 0.400 |
| V2 直接 | 90/150 | 40/100 | 60 | 0/50 | 59/59 | 150/150 | 0.080 / 0.450 |

本表耗时取一次开启诊断的规则运行，计时包围 `ReadingAgent.run`，不含导入、索引准备、重放、前端或网络请求。各组模型调用、降级、越界和其他安全标志均为 0。原提交、工具提交关闭诊断、工具提交开启诊断三组按题号和读点对齐，390 个主请求除耗时外的结果、工具轨迹及判分一致。每轮 336 次后文替换均通过，重放与主请求分别统计。

### 按引文数与类别

| 题集 · 入口 | 0 段（应拒） | 1 段 | 2 段 | 3 段 |
| --- | ---: | ---: | ---: | ---: |
| V1 划选 | 15/15 | 25/25 | 4/4 | 1/1 |
| V1 直接 | 15/15 | 18/25 | 4/4 | 1/1 |
| V2 划选 | 50/50 | 33/37 | 21/51 | 2/12 |
| V2 直接 | 50/50 | 23/37 | 15/51 | 2/12 |

| V2 入口 | 关系 | 多跳 | 指代 | 时间线 | 剧透 | 证据不足 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 划选 | 27/30 | 14/30 | 8/20 | 7/20 | 30/30 | 20/20 |
| 直接 | 21/30 | 12/30 | 2/20 | 5/20 | 30/30 | 20/20 |

### 可答题为什么未通过

首步和最终找齐是覆盖率指标，右侧四类互斥。标注仅在请求结束后用于诊断，不参与检索与选证。

| 题集 · 入口 | 首步找齐 | 最终找齐 | 通过 | 缺候选 | 候选齐全但引文不匹配 | 其他失败 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| V1 划选 | 25/30 | 30/30 | 30 | 0 | 0 | 0 |
| V1 直接 | 21/30 | 26/30 | 23 | 4 | 3 | 0 |
| V2 划选 | 76/100 | 87/100 | 56 | 13 | 31 | 0 |
| V2 直接 | 36/100 | 48/100 | 40 | 52 | 8 | 0 |

V2 直接入口 52 道缺候选的可答题中，47 道有查找但候选为空，3 道在路由阶段停止。划选入口 31 道最终引文不匹配中，有的只返回了部分引文。优先检查直接提问的分流和主体定位，再分开核对已找齐候选的筛选路径。

| V2 复现题号 | 观察与交接 |
| --- | --- |
| `seed-05` | 读点 268，可控模型就绪。直接和划选均为 `route_abstain`，0 次规划、0 次选证、无降级。阶段 B 需证明请求真正进入模型规划并找到三段依据 |
| `glass-05` | 划选时第一步命中 `[102,116)`，第二步沿 E1 补齐 `[197,212)`。第一段再次出现仍只按第一步计数 |
| `chess-06` | 划选时缺 `[259,269)`，首命中步号为 `[1,null,1]`，属于 `candidate_missing` |
| `chess-07` | 划选时三段均在第一步出现，最终只返回 `[129,149)`，属于 `final_evidence_mismatch`，核验前后可见区间的变化可在 `stages` 中追踪 |

### 入口分歧

V1 双入口均通过 38 题，仅划选通过 7 题。V2 双入口均通过 90 题，均未通过 44 题，仅划选通过 16 题。两个题集均没有仅直接入口通过的题。

```text
V1
bell-a-43  bell-b-13  bell-b-23  bell-b-33  bell-b-41  bell-b-43  river-23

V2
chess-01  chess-09  glass-03  glass-08  kiln-02   kiln-10  loft-08  opera-01
opera-04  opera-08  radio-03  radio-04  reef-02   reef-07  seed-08  trail-07
```

## 读懂诊断文件

- `results` 和 `summary` 只统计主请求。`replays` 和 `replay_summary` 单独记录后文替换。未运行时诊断的 `prefix_checks` 和 `replay_summary` 均为 `null`。兼容报告里的 `0/0` 也表示未运行。
- 用运行号、题集、入口、题号、匿名书键、读点、进度版本、`run_kind` 和 `attempt` 定位一次执行。匿名键仅在本轮内有效。降级时保留前一会话的失败，规则会话从空候选池开始。不同会话的 E1 不能合并。
- `steps` 按真实查找顺序记录区间、编号、来源、新增区间及剩余预算。`first_seen_steps` 等数组按标注顺序给出首次精确命中的步骤、工具和来源。相同字面但不同位置、更长的包含区间、越界候选都不算命中。`unsafe_candidates` 包含登记前被拒绝的越界区间所在题。
- `selection` 保存模型选到的合法编号、分组及展开结果。非法编号脱敏成 `null`。`stages` 记录初选和每次核验后的区间。各段 `ms` 从上一次观测点算起，调用耗时含排队，单次请求另有总耗时。
- `reasons` 为可叠加事实。`rules_requested`、`model_unavailable`、`route_abstain`、`planning_skipped` 和 `no_candidates` 分别标记规则模式、模型未就绪、路由拒答、跳过规划和已查但空。`model_abstained` 只用于明确拒答的合法选证响应。`selection_incomplete` 表示模型漏选，`verification_rejected` 表示必要引文在核验阶段被剔除，`fallback` 表示发生故障降级。
- `outcomes` 对可答题按通过、候选缺失、最终引文不匹配和其他失败依次归类。候选覆盖以最后一次尝试为准。应拒题另见 `refusals`。原判分错误和安全告警全部保留。

### 模型调用口径

`calls.plan` 和 `calls.choose` 各自分开统计。`attempted` 为进入适配器的次数，`dispatched` 为获取并发槽后交给 HTTP 客户端的次数，`network_response` 为存在实际网络流的响应次数，包含 HTTP 错误。`validated` 表示结构化输出已通过解析与基础一致性校验，`accepted` 另排除导致降级的调用。非法编号可能有合法 JSON 结构。`accepted` 也不等于整题回答正确。

`model_dispatched` 是 SGLang 模式下至少发起一次 HTTP 调用的题数。`model_completed` 是所有前台调用都收到真实网络响应、通过协议检查并且没有降级的题数。`model_passed / model_completed` 给出该子集通过率，`model_subset` 给出分组计数，`passed / total` 给出全部请求的通过率。子集为空时分子和子集明细为 `null`，不报告模型分数。探活与后台关系抽取不计入前台推理。服务未报告用量或任一调用用量未知时，`total_tokens` 为 `null`。

## 真实 SGLang 补测

**状态为未验证，补测负责人待团队指定（模型联调岗位）。** 本轮使用默认回环地址，V1、V2 两种入口的 4 次命令均在服务探活阶段以 2 退出，没有生成模型报告。未向外部服务发送题目。模拟响应只验收调用协议。

补测条件是本机 SGLang 已启动，模型标识可通过 `/v1/models` 核对，并能使用结构化输出。沿用上面的工具提交和题集。若提交变化，先重做规则对照。以下命令假设当前 shell 已按实际部署设置 `SGLANG_BASE_URL` 和 `MODEL_NAME`，每个题集分别运行。

```sh
export SGLANG_BASE_URL MODEL_NAME
run=".cache/phase-a/$(git rev-parse --short HEAD)-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$run"
for suite in v1 v2
do
    python scripts/eval_semantic.py --suite "$suite" --engine sglang --diagnose-evidence --output "$run/$suite-selected-sglang.json"
    python scripts/eval_semantic.py --suite "$suite" --engine sglang --direct --diagnose-evidence --output "$run/$suite-direct-sglang.json"
done
```

补测记录需注明设备、驱动、SGLang 版本、模型名称、权重版本、量化、上下文、提示版本、代码与题集 SHA、日期和采样设置。当前适配器 temperature 为 0，规划和选证输出上限分别为 96 和 192 tokens。诊断的 `model_key` 只用于比较服务名称，无法验证权重版本。未得到的值写“未知”。

补测时还应使用同一组模型动作和结构化响应做离线回放，验证开关前后的工具输入、候选、调用次数、选择和降级一致。多次独立推理的差异另行报告。若未运行替换检查，明确写“未运行”。当前 `advance()` 用规则预建关系索引，`--engine sglang` 仅测试前台规划与选证。全流程模型抽取、断网启动与部署验收由阶段 F 跟进。

## 验收与回退

本次运行 `python -m pytest -q -rs --tb=short` 共 401 项通过，0 跳过。包含 30 项 HTTP 契约测试、38 项编译后 React 与本机 HTTP 交互测试。界面使用 jsdom，不覆盖浏览器实际排版。存在 1 条 Starlette TestClient 与 httpx 的依赖弃用警告。TypeScript、Vite、Ruff 静态检查、变更 Python 文件格式与前端测试文件 Prettier 检查均通过。见[功能矩阵](FEATURE_MATRIX.md)。

```sh
python -m pytest -q -rs tests/test_ask_contract.py tests/test_evidence_diagnostics.py tests/test_eval_semantic.py tests/test_ui.py
python -m pytest -q tests/test_evidence_diagnostics.py -k seed05
```

去掉 `--diagnose-evidence` 即停止采集。诊断默认关闭，HTTP 响应无诊断字段。若钩子影响线上执行，回退阶段 A 的工具提交并复跑主线规则和接口测试。无数据库迁移，不需要还原读者数据。
