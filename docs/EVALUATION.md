# 阅读助手评测与复现

## 阶段 A 基线交接

[#44](https://github.com/LTX010/readbook/issues/44) 以 [#51](https://github.com/LTX010/readbook/pull/51) 合入后的 `main@003ffa86c21a64bbc2121560fdcc4c15530aab47` 为应用基底，评测工具与测试提交为 `6bc4d0f118b7df4d3c9e55881fc61be7b38c9c1f`。两者的 `backend/`、冻结题集与评分函数相同。V1、V2 是题集名称，两者都使用 V2 工作流。运行前用以下命令核对代码、题集和提示版本。

```sh
git rev-parse HEAD HEAD:eval/semantic HEAD:eval/semantic_v2 HEAD:backend/reading_agent/llm/prompts
git status --short
```

### 双入口契约与诊断开关

[HTTP 契约](../tests/test_ask_contract.py) 在临时库上传原创文本，按实际进度版本比较省略选区、显式 `null`、合法划选三种请求。#44 借笔样例在事件索引未就绪时，V2 规则返回 `search / rules / RAW_ONLY`，先查 `memory`，再查 `search`。历史示例中的 `relations` 轨迹已过时。引文与来源均按 LF 规范化后的 Unicode 码点半开区间核对。请求结构错误返回 422 和 `detail`，业务范围错误返回 422 和 `INVALID_RANGE`。另测 404、409、503、模型命中、明确拒答、路由跳过和降级后的独立规则查找。

[阅读器回归](../frontend/tests/assistant.mjs) 通过临时 HTTP 服务运行构建产物，覆盖原文、问前文、关系三栏，回查、切书、回退和跨栏迟到响应。构建后在已安装项目开发依赖的环境执行以下对照。

```sh
ENABLE_INFERENCE=0 python -m pytest -q -rs --tb=short tests/test_ask_contract.py tests/test_ui.py tests/test_evidence_diagnostics.py tests/test_eval_semantic.py tests/integration/test_autonomous.py tests/regression/test_cross_chapter_conflicts.py
```

2026-12-28 Windows 开发回归中，[规则开关对照](../tests/test_eval_semantic.py) 每轮 390 次主请求和 336 次重放的请求参数与完整响应逐一一致。每次先校验书籍归属，再忽略随机书籍 ID。主报告另忽略耗时和运行编号。两种入口均通过 V1 的 18 次和 V2 的 150 次未读后文替换。可控模型覆盖整组、漏选、重复和无效编号、主动拒答、重选冲突、核验剔除、超时及取消。运行记录与功能来源见[能力矩阵](FEATURE_MATRIX.md)。

该提交前端构建和 Ruff 检查通过。关闭推理的全量 pytest 有 1,392 项通过（含 HTTP 契约 45 项、阅读器及人物界面 49 项），5 项真实 SGLang 专项跳过（事件 2、人物 1、运行时 2），1 项失败。[独立故事测试](../tests/integration/test_agent_release.py) 在 Windows 将临时文本写为 CRLF，随后用原始字节与 LF 字符串比较，单独运行亦失败。阶段 A 未改此项或判分规则。

### 读懂逐题诊断

- 主报告的 `diagnostic_run_id` 必须与同目录下 `*.diagnostics.json` 的 `run_id` 一致。两者均只保留在本机。新建目录再运行，探活失败或采集中断后勿读取旧成绩。去掉 `--diagnose-evidence` 即停止采集，无需迁移。
- 按 `suite`、`entry`、匿名书籍键、题号、版本、读点和 `run_kind` 对齐。`attempts` 内各自从 E1 编号。最终尝试按精确区间计算 `first_seen_steps`，首次命中工具和来源分别见 `first_seen_tools`、`first_seen_sources`。越界候选单列为 `unsafe_candidates`，失败尝试也检查。
- `selections` 保留历次决定，`selection` 指最后一次。拒答或冲突不沿用先前的部分选择。重复成员即便来自组展开，也不能算整组完整。未知模型编号写为 `null`，未知复核或降级码写为 `unknown`。最终尝试须依次记录 `initial`、`verify_selection`、`verify`，漏采则退出 2，不发布本轮成绩。
- `reasons` 可并存，`rejected_at` 指必要区间首次从齐全变为不全的阶段。`outcome` 每题唯一。各入口按 `by_category` 和 `by_required_quotes` 分组，V2 的四类可答题结果合计 100，应拒题的三类结果合计 50。只有主请求进入 `summary`，规则重放另见 `replay_summary`。模型离线重放见 `model_prefix_checks`，未运行记为 `null`。输入或响应不一致与候选越界分别报警。
- `calls` 分列适配器尝试、分发、网络响应、结构校验与接受情况。`network_success` 要求本机推理模式下已分发、收到真实 HTTP 2xx 响应并接受该次决定。一次成功调用不保证整题完成。仅所有调用成功且未降级的模型请求进入 `model_subset`，空子集待验证。

### 阶段 B 复现样例

| 题号 | 历史参照与当前开发回归 |
| --- | --- |
| `seed-05` | #44 的 `2d0070a` 在读点 268、可控模型就绪时，两入口都路由到 `abstain`，规划和选证均为 0，无降级。当前 V2 的[可控模型返回 finish](../tests/test_evidence_diagnostics.py) 时，两入口都经过一次理解和一次动作，未调用反思。主动拒答另测。按[三段取证动作](../tests/integration/test_autonomous.py)或[规则](../tests/regression/test_cross_chapter_conflicts.py)运行，268 可答，回退到 214 拒答。 |
| `glass-05` | 当前两入口规则都在第 1、2 步分别命中必要区间，第 2 步来源为 E1，最终通过。 |
| `chess-06` | 当前划选规则第 1 步命中第一、三段，第二段仍缺失。直接提问缺全部三段。均为 `candidate_missing`。 |
| `chess-07` | 旧版候选齐全但最终漏引。当前两入口规则第一步均找齐三段并通过。当前 `final_evidence_mismatch` 可用划选 `opera-07`、直接 `loft-05` 复现。 |

**独立基线待回填。** 独立 Eval 在同一干净提交、相同规则索引和开关下按下文「双入口和双引擎对照」复跑。规则与真实 SGLang 分列，附提交、题集、提示及部署版本、各组分母、差异题号、实际参与子集、降级、耗时、用量与安全检查。真实模型需本机服务就绪且权重和配置已核对。环境缺项记未知，服务不可用时模型成绩保持未验证。若改用新提交，同步重跑规则。后台模型抽取与端到端发布由 #49 另验。

## 历史基线与结构重构对照

基线为 [2d0070a](https://github.com/LTX010/readbook/commit/2d0070a7e8d43aaffa57ec5623b068e2b7a57a9f)。在相同正文、进度和规则关系索引上测试有选区与直接提问。每个入口单独跑一遍。逐题比较 `ReadingAgent.run` 的完整返回值，只忽略每次导入随机生成的 `book_id`。当时的提示和请求协议均与基线相同。下表仅保留该轮历史结果。

| 规则题集 | 有选区 | 直接提问 | 每个入口的未读后文替换 | 与主线返回一致 |
| --- | --- | --- | --- | --- |
| [V1](../eval/semantic/README.md) | 45/45 | 38/45 | 18/18 | 126/126 |
| [V2](../eval/semantic_v2/README.md) | 106/150 | 90/150 | 150/150 | 600/600 |

726 次一致性对照包括原题和后文替换。题集分数按原题计算。两个入口合计有 390 次原题请求，另有 336 次后文替换请求。答题错误仍算错误，安全检查未发现越界或后文替换造成的差异。

## 本地开发验证

本地修改先检查构建、静态检查和相关回归。无需启动 SGLang，也无需以整套语义题集的分数判定代码能否交付评审。从仓库根目录执行以下命令。前端回归由 pytest 启动临时 HTTP 服务，在 jsdom 中加载构建产物。当前测试环境会出现一条 Starlette 对 TestClient 使用 httpx 的弃用提示。

```sh
npm ci --prefix frontend
npm run build --prefix frontend
uv run --frozen ruff check backend tests scripts
ENABLE_INFERENCE=0 uv run --frozen python -m pytest -q -rs --tb=short
```

真实模型专项单独启用。下面是按需执行的规则对照与性能检查，比赛机器上的模型评测见后文。

```sh
uv run --frozen python scripts/eval_semantic.py
uv run --frozen python scripts/eval_semantic.py --suite v2
uv run --frozen python scripts/eval_agent.py --engine rules
uv run --frozen python scripts/bench.py
```

## 双入口、模型参与和诊断

在比赛机器上固定代码提交、目标模型、量化和推理配置，先记录基线，再逐项调整并复测。应用 `/api/health` 和诊断中的 `agent_version` 均应为 `v2`。真实模型测试要求显式配置本机服务和模型名称。Python 进程不能从服务名推断权重版本或硬件，请从部署清单中填写下表。未运行的分组保留「未验证」。

| 环境变量 | 含义 |
|---|---|
| `ENABLE_INFERENCE` | `1` 探测本机，`0` 完全禁用客户端。语义评测器用 `--engine` 选择引擎 |
| `SGLANG_BASE_URL`、`MODEL_NAME` | 回环地址的 `/v1` 和实际的服务模型标识 |
| `READBOOK_WEIGHTS_REVISION`、`READBOOK_QUANTIZATION` | 使用的权重版本和量化规格 |
| `READBOOK_SGLANG_VERSION`、`READBOOK_HARDWARE` | 推理服务版本及设备。诊断将部署值转成比较用摘要 |
| `ENABLE_EVENT_MEMORY`、`ENABLE_REVIEW_SEARCH`、`ENABLE_LOCAL_RESELECTION` | 事件记忆、空结果改写与反思补查、本机重选。默认依次为 1、1、0 |
| `ENABLE_ANALYSIS_REPAIR`、`ENABLE_REPLAN_FEEDBACK` | 本机固定候选分析重提交、核验和缺口反馈。默认均为 1 |
| `ENABLE_PLAN_REVISION` | 允许在固定候选上修正原计划。默认开启，需要 `ENABLE_REPLAN_FEEDBACK=1` |

[冻结评测](../scripts/eval_semantic.py) 以规则预建相同的已读索引。`--suite v1` 和 `--suite v2` 分别选择 45 题和 150 题的评测集，均使用 V2 工作流。默认传选区，`--direct` 在主请求与重放中都不传选区，`--diagnose-evidence` 输出同名 `.diagnostics.json`。原始报告含公开样例的问题和原句，保留在本机。诊断按运行编号、题号和读点对齐，记录实际路径、观察、候选区间、组展开、核验、修正、停止原因、耗时以及服务返回的用量。程序不收集模型思维过程。故障后的规则会话重新编号。缺失的用量不计为零。

- 逐题通过要求状态、全部引文区间、逐字内容、语气和阅读范围均正确，且无降级。模型实际参与另看 `model_dispatched` 和 `model_completed`，跳过与回退均不能计为模型成功。
- 可答题分为通过、候选缺失、候选齐全但最终引文不匹配、其他失败。应拒题另列。后文替换单列，不扩大分母。`--verify-model-prefix` 在内存中重放同一批模型决定，对比替换未读后文前后的有序输入、证据与响应。不会向服务发送第二次请求。未调用、不能重放、输入差异分别记录。
- 退出码 0 代表命令完成且没有命中失败条件。普通模式允许错题。退出码 1 包括降级或 `--strict` 的答题失败。退出码 2 包括配置、探活、诊断或安全错误，需停止并核对。每轮使用新目录。

### 双入口和双引擎对照

准备好已激活的虚拟环境和本机模型后，在仓库根目录使用 Bash。先核对 `/v1/models`，只在同一组权重、采样配置和硬件下比较。不要把模型服务访问密钥或本地路径放在报告中。

```bash
set -eu
mkdir -p .cache
run_dir="$(mktemp -d .cache/phase-f.XXXXXXXX)"
export ENABLE_EVENT_MEMORY=1 ENABLE_REVIEW_SEARCH=1 ENABLE_LOCAL_RESELECTION=0
export ENABLE_ANALYSIS_REPAIR=1 ENABLE_REPLAN_FEEDBACK=1 ENABLE_PLAN_REVISION=1
for suite in v1 v2
do
  for engine in rules sglang
  do
    for entry in selected direct
    do
      name="v2-$suite-$engine-$entry"
      flags=()
      if [ "$entry" = direct ]; then flags+=(--direct); fi
      if [ "$engine" = sglang ]; then flags+=(--verify-model-prefix); fi
      code=0
      python scripts/eval_semantic.py --suite "$suite" \
        --engine "$engine" --diagnose-evidence "${flags[@]}" \
        --output "$run_dir/$name.json" || code=$?
      printf '%s\t%s\n' "$name" "$code" >> "$run_dir/exit-codes.tsv"
      if [ "$code" -ge 2 ]; then exit "$code"; fi
    done
  done
done
python scripts/release_matrix.py --reports-dir "$run_dir" > "$run_dir/matrix.json"
```

[矩阵检查](../scripts/release_matrix.py) 交叉验证 8 个主报告（两套题集 × 两个引擎 × 两个提问入口）、独立诊断与退出码，核对源码、依赖、题集、V2 工作流和模型指纹，按仓库标注重新计分。缺失分组、异常记录、缺少真实规划和选证、应拒误答或未达到设定门槛均会阻止发布。单次可比模型的全题集成绩、实际调用子集和端到端读者场景应分别报告。脚本对 V2 题集的两个模型入口分别检查总分至少 135/150、多跳至少 26/30。独立改写目标 85% 另行审核。

### 模型证据判断与安全校验

[#55](https://github.com/LTX010/readbook/issues/55) 在 `workflow v6` 引入模型选证。在合法非空的候选池上，模型先分析并声明完整证据，再反思并显式选证。[职责隔离测试](../tests/integration/test_model_evidence.py) 对照固定候选与真实检索，使用受控决策。结构校验通过只能说明原句真实可见、选择符合模型声明。语义质量须按冻结标注独立计分。

诊断 `reasons` 中，`model_citation_mismatch` 标记模型实际展示区间与标注不一致，`model_abstained` 和 `model_conflict` 表示主动拒答与冲突，`safety_block` 表示越权或来源校验阻断，`incomplete_context` 表示冲突材料不全，`fallback` 仅表示另启规则会话。候选缺失和最终错引继续按 `outcome` 分类。安全阻断不计入成功模型调用子集。

比赛机器上以 `315430c` 和候选版本各跑一套上述 8 组评测，固定模型、部署配置与开关，分别记录错拒、应拒误答、候选齐全时的错引、真实模型参与率、降级、调用数和 P95 延迟。核对新增退化及未读替换、回退和越界用例。本次真实模型效果待验收。

### 模型自主检索与改写

[#57](https://github.com/LTX010/readbook/issues/57) 在 `workflow v7` 引入自主检索。[检索回归](../tests/integration/test_model_recall.py) 在临时书库和真实已读索引上回放受控动作，覆盖两种入口、无锚点、原文追查、回退、重复动作、预算和故障。可在项目根目录执行以下检查。

```bash
ENABLE_INFERENCE=0 python -m pytest -q tests/integration/test_model_recall.py \
  tests/integration/test_model_prefix.py tests/integration/test_model_evidence.py \
  tests/test_external.py tests/test_evidence_diagnostics.py
```

四种铜铃交接写法在直接和划选入口共 8 次都能以首步 `search` 送达分析。在 400 个同名干扰句中，两种入口不带改写词时前 4 段都没有目标句，加入短词后均找回目标句，仍保留原问题的最高排名结果。这些用例验证检索行为，无法推算真实模型准确率。

逐题诊断中，`attempts[].steps[]` 记录动作、来源、`rewritten`、`new_count` 和耗时。`first_seen_steps` 按标注区间记录首次命中步号。`reviews` 记录重复、预算不足、结束或补查无新增等停止原因。`reasons` 区分空候选和模型拒答，`outcome` 标明 `candidate_missing` 等评分结果。诊断不存检索词、问题或正文。

`summary.search` 汇总所有尝试的查找次数、使用短词的次数、空结果和新增候选数。`new_from_rewrites` 统计带短词的步骤新登记的全部区间，`required_first_seen_on_rewrite` 只统计这些步骤首次命中的必要原句。两者都可能包含原问题的命中。要衡量净增益，须逐题对照同条件下的基线。

**比赛机真实模型效果待验收。** 使用 #56 的 `c4c37a5` 和候选版本，固定模型、权重、采样、已读索引、开关和预算，分别在独立目录运行上文 8 组评测。按题集、引擎、入口分别报告可答题的完整召回率（`final_complete / answerable`）、`candidate_missing`、改写后首次命中的必要区间、最终答对率、应拒误答、降级、调用数、P95 延迟及新增退化题号。

### 模型自主选择工具和追查来源

[#59](https://github.com/LTX010/readbook/issues/59) 从 `workflow v8` 开始，模型在 `understand` 决定起点，再根据观察逐步选择工具。[规划回归](../tests/integration/test_model_planner.py) 在临时书库上使用真实工具和受控模型。[适配器测试](../tests/integration/test_agent_provider.py) 截取 SGLang 与外部文字模型发出的 HTTP 请求，核对工具列表、动作 Schema、追查来源及选中引文。可在项目根目录执行下列检查。

```bash
ENABLE_INFERENCE=0 python -m pytest -q tests/integration/test_model_planner.py \
  tests/integration/test_agent_provider.py tests/integration/test_model_recall.py \
  tests/integration/test_source_chains.py tests/test_evidence_diagnostics.py
```

- 首次提及用例固定两行正文和读点 18。直接提问由受控模型提出“赵青”，划选提问选中第二处 `[10,12)`。四种问法都请求 `first`。基线 `f135461` 返回正确原句 4/8，新版 8/8，均返回 `[0,9)` 且无降级。此用例衡量合法动作能否执行，真实模型仍需自行理解问法。
- 保持锚点、来源、预算和开关相同，替换角色问法、地点和职业子目标，核对每个工具能否实际执行。空锚点、禁用记忆和指定补查来源分别对照。另测位置引文选错、跨章依赖、进度失效和后文替换。
- 逐题诊断的 `attempts[].calls[]` 记录理解阶段的工具能力 `capabilities`、规划阶段的 `root_tools` 和 `source_tools`、剩余次数、模型选择及耗时。结合 `steps[].outcome`、`reviews[].reason` 和降级信息区分未授权工具（`tool_unavailable`）、未命中、位置核验失败（`position_mismatch`）、最终错引和服务故障。判断合法工具是否选错要结合独立标注或人工复核。诊断不存原问题、目标文本、改写词、正文、凭据或思维过程。
- **比赛机真实模型效果待验收。** 固定模型、采样、索引、预算与开关，以 `f135461` 或实际合入的 #58 版本为基线，分别运行上文 8 组评测。按组比较同义问法的工具可用性、非法动作、正确率、应拒误答、降级、调用次数、P95 延迟和新增退化题号。

### 反思、分析重提交与补查效果

`workflow v10` 沿用 [#61](https://github.com/LTX010/readbook/issues/61) 的单次修正预算。下列回归使用临时书库、受控模型和模拟 HTTP 传输，验证两种入口、固定候选重提交、反馈授权、终止、独立降级和未读后文替换。

```bash
ENABLE_INFERENCE=0 python -m pytest -q tests/integration/test_reflection_recovery.py \
  tests/integration/test_plan_revision.py \
  tests/integration/test_model_evidence.py tests/integration/test_review_workflow.py \
  tests/integration/test_release_matrix.py tests/test_evidence_diagnostics.py
```

- `summary.revise_plan` 统计计划修正，`revised` 表示新计划通过检查且发生变化。`summary.replan.new_proof` 统计补查沿用旧编号但新增有效位置证明的问答。二者均需结合 `answerable_passed` 和退化题号看效果。
- `summary.rewrite` 统计首次查找为空后的改写，`summary.replan` 只统计反思实际发起的补查。`summary.analysis_repair` 统计固定候选上的分析重提交，`summary.reselect` 统计漏选后的重选。`attempts[].calls[].correction` 标记调用原因。原有 `replan_calls` 是两个查找修正路径合计的调用次数，`analyze_calls` 包括初次、补查、计划修正和结构修正后的分析。
- 各组按请求统计 `triggered`，按调用统计 `calls`。`new_evidence`、`resubmitted`、`reflected_after` 分别表示获得新增候选、重提交已通过结构校验、修正后进入反思。`analysis_errors` 统计结构错误次数，再次提交失败也会计入。逐题 `reviews` 仅记录经过限制的错误码、目标序号、合法编号和预算，不保存原响应或 `need` 文本。
- `answerable_passed` 与 `answerable` 用于核对触发修正的可答题。`correct_refusals`、`unexpected_answers`、`blocked` 分开报告，校验阻断可能与正确拒答重叠。`passed` 包含正确拒答。净改善需在同一入口、同一读点和相同题号上比较开关两组的新增通过与退化。先检查首次反思前发生的 `invalid_selection`，再核对新增证据、再次反思和最终结果。

测试计划修正时，固定 `ENABLE_REPLAN_FEEDBACK=1`，只切换 `ENABLE_PLAN_REVISION`，用 `scripts/evidence_diagnostics.py` 的 `--feature plan_revision` 对照相同入口。下方复现旧版两个开关的比较时固定关闭计划修正，避免同时引入两项改动。

**比赛机真实模型效果待验收。** 以 `8ce0b5e` 或 #60 实际合入版为基线，固定模型、权重、采样、已读索引和预算，先复跑 V1 双入口。下面在候选版本上对照两项独立开关。`00`、`10`、`01`、`11` 的首位控制分析重提交，次位控制补查反馈。`00` 组保留新版其余变更，旧版需要单独执行。继续按上文的 8 组矩阵核对 V1、V2、两种入口与两种引擎，记录首次反思前拦截、可答题通过、应拒误答、调用次数、P95、越界、降级及新增退化题号。

```bash
set -eu
mkdir -p .cache
review_dir="$(mktemp -d .cache/reflection.XXXXXXXX)"
export ENABLE_EVENT_MEMORY=1 ENABLE_REVIEW_SEARCH=1 ENABLE_LOCAL_RESELECTION=0
for entry in selected direct; do
  flags=(--suite v1 --engine sglang --diagnose-evidence)
  if [ "$entry" = direct ]; then flags+=(--direct); fi
  for pair in 00 10 01 11; do
    code=0
    ENABLE_PLAN_REVISION=0 ENABLE_ANALYSIS_REPAIR="${pair:0:1}" ENABLE_REPLAN_FEEDBACK="${pair:1:1}" \
      python scripts/eval_semantic.py "${flags[@]}" \
      --verify-model-prefix --output "$review_dir/$entry-$pair.json" || code=$?
    printf '%s\t%s\n' "$entry-$pair" "$code" >> "$review_dir/exit-codes.tsv"
    if [ "$code" -ge 2 ]; then exit "$code"; fi
  done
  for bit in 0 1; do
    python scripts/evidence_diagnostics.py "$review_dir/$entry-0$bit.diagnostics.json" \
      "$review_dir/$entry-1$bit.diagnostics.json" --feature analysis_repair
    python scripts/evidence_diagnostics.py "$review_dir/$entry-${bit}0.diagnostics.json" \
      "$review_dir/$entry-${bit}1.diagnostics.json" --feature replan_feedback
  done
done
```

### 复核补查、重选和长期记忆

先按上文的 8 组矩阵运行两个题集。固定模型、权重、索引、采样和其他开关，按下列命令对 V2 题集交叉切换 `ENABLE_REVIEW_SEARCH` 和 `ENABLE_LOCAL_RESELECTION`。也可使用 `--no-review-search` 单独关闭补查，核验始终生效。只在同一入口和同一题集下切换一个机制。对比开启前后的题号、原有退化、调用次数和延迟，避免把全部触发计成净增益。

下面沿用 8 组对照里的默认配置作为补查开、重选关组。每份报告只计分一次。文件名中的两位数字依次表示补查和重选。

```bash
ab_dir="$(mktemp -d .cache/review.XXXXXXXX)"
for entry in selected direct
do
  flags=()
  if [ "$entry" = direct ]; then flags+=(--direct); fi
  base="$run_dir/v2-v2-sglang-$entry.diagnostics.json"
  for pair in 00 01 11
  do
    code=0
    ENABLE_EVENT_MEMORY=1 ENABLE_REVIEW_SEARCH="${pair:0:1}" \
      ENABLE_LOCAL_RESELECTION="${pair:1:1}" python scripts/eval_semantic.py \
      --suite v2 --engine sglang --diagnose-evidence --verify-model-prefix "${flags[@]}" \
      --output "$ab_dir/$entry-$pair.json" || code=$?
    printf '%s\t%s\n' "$entry-$pair" "$code" >> "$ab_dir/exit-codes.tsv"
    if [ "$code" -ge 2 ]; then exit "$code"; fi
  done
  python scripts/evidence_diagnostics.py "$ab_dir/$entry-00.diagnostics.json" "$base" --feature review_search
  python scripts/evidence_diagnostics.py "$base" "$ab_dir/$entry-11.diagnostics.json" --feature local_reselection
  python scripts/evidence_diagnostics.py "$ab_dir/$entry-00.diagnostics.json" "$ab_dir/$entry-01.diagnostics.json" --feature local_reselection
  python scripts/evidence_diagnostics.py "$ab_dir/$entry-01.diagnostics.json" "$ab_dir/$entry-11.diagnostics.json" --feature review_search
done
python scripts/evidence_diagnostics.py "$run_dir/v2-v2-sglang-selected.diagnostics.json" "$run_dir/v2-v2-sglang-direct.diagnostics.json"
python scripts/eval_memory.py --engine rules --output .cache/memory-rules.json
python scripts/eval_memory.py --engine sglang --repeats 1 --output .cache/memory-model.json
ENABLE_INFERENCE=1 python -m pytest -q -rs -s tests/integration/test_event_sglang.py
```

[事件评测](../scripts/eval_memory.py) 将 19 个原始读点和额外改写分开，按两种入口与开关记录真实的 `memory` 查询。默认每题另做 5 次计时重放，`--repeats 0` 仅量主请求。[实际读点检查](../tests/integration/test_event_sglang.py)另测每个入口 34 次请求，覆盖身份与事件来源、位置、跨块、旧进度、索引延迟及角色问题。它用规则预建索引，真实后台模型抽取须另看全流程中的 `Links` 响应和可见事实。迁移与还原用临时副本演练，见[数据恢复测试](../tests/integration/test_agent_rollback.py)。

### 未见故事与全流程

实现与提示冻结后由独立评审准备 `.cache/phase-b/holdout/story.txt` 与 `case.json`。后者包含 `question`、`selection`、`full`、`early`、`evidence` 和可选的 `kinds`。使用 LF 规范化正文和 Unicode 码点半开区间。同一选区对两个进度均须有效，完整读点有 2 或 3 条跨章依据，提前读点尚未出现最后一环。新故事若用于调试，首次成绩必须保留，另行封存未调优的样本。

```sh
ENABLE_INFERENCE=1 python -m pytest -q -rs -s tests/integration/test_runtime_sglang.py tests/integration/test_profile_sglang.py
ENABLE_INFERENCE=1 python scripts/eval_agent.py --scenario release --reports-dir "$run_dir" --output "$run_dir/release.json"
```

[全流程](../scripts/release_scenarios.py) 使用独立临时 SQLite，验证真实后台抽取、双入口、旧版本 409、引文回查、队列未就绪、自动章节记录、进度回退、重启、重读和删除。提前读点仍要真实规划，取得合法候选后由模型判断缺项。`--engine rules` 只用于无模型演练。`hold` 表示存在阻断，`await_maintainer` 表示自动检查完成后仍需审核。脚本不会修改默认配置或代替维护者作决定。外网隔离、真实服务中断恢复、长文、图像服务与资源记录另行核对。

## 开发验证和发布条件

当前只有 V2 工作流。发布前在比赛机器上用同一份代码完成上述 8 组评测及读者全流程，按 [#49](https://github.com/LTX010/readbook/issues/49) 的质量要求由维护者审核。需复核历史行为时请使用对应提交和独立数据副本。

在 `070635f` 上，构建、静态检查、常规回归、500 万字长文阅读与重启恢复均已验证。仅允许测试进程访问本机回环地址时，已演练模型不可用、恢复、运行中断开、再次恢复和切回旧版。该演练使用临时书库。

本机 `Qwen3-4B-Instruct-2507-4bit` 通过人物分栏、事件读点和指定跨章题检查。独立新故事的两种入口在提前读点均正确拒答，完整读点仍然拒答。完整模型矩阵、补查与重选的开关对照及提分工作留在比赛机器执行。本机局部结果不能作为发布依据。立绘目前只验证了受控提供方的授权、缓存与失效行为，真实图片质量待验证。

## 可控模型与双入口回归

[全流程评测](../scripts/eval_agent.py)在临时 SQLite 库中上传公开样例，更新进度，等待真实后台队列完成，检查旧版本返回 409，再分别向 `/ask` 直接提问和划选提问。它核对每条引文的书籍、版本、码点、行号和 `/source` 回查结果。只把问题、可选选区和进度版本交给应用。

- [车站故事](../eval/generalization/station.json)覆盖早期读点、完整读点、改写、错误物品和回退。规则路径通过 10/10。[模拟 HTTP 服务](../tests/integration/test_agent_provider.py)验证 V2 的各阶段请求以及反思补查。
- [可控模型](../tests/integration/test_autonomous.py)在 `seed-05` 的读点 268 取得赠种、帮助、职务三段原文。回退到 214 时仍执行三次动作，分析声明最后一个目标缺证。即使反思只选前两段，服务端也会因目标支持不全而拒答。两个入口都验证了这两个读点。另用四种工具分别核对交接物品，检查冲突、重复、越界、进度变化和缺失目标。
- [排队测试](../tests/integration/test_queued_scope.py)在模型等待中回退或删书。[后台测试](../tests/integration/test_reader_storage.py)验证只发送当前块、还原全书坐标和终止过期批次。以上测试与真实模型质量分开计算。

本机先启动兼容 `/v1/models` 和 `/v1/chat/completions` 的 SGLang。以下 PowerShell 命令验证 V2 的两组跨章场景。脚本只使用本机模型，服务不可用、抽取未执行或未通过验收时返回非零退出码。

```powershell
$env:SGLANG_BASE_URL = "http://127.0.0.1:30000/v1"
$env:MODEL_NAME = "Qwen2.5-1.5B-Instruct"
uv run --frozen python scripts/eval_agent.py --engine sglang --suite seed
uv run --frozen python scripts/eval_agent.py --engine sglang --suite station
```

## 历史记录 · 上游 6ad8dfb 的本机 SGLang 实测

2026-12-27 在上述模型上测量。温度 0，前台总时限 12 秒。`workflow` 和 `extract` 提示版本均为 v1。V2 理解、单步动作、分析、反思和后台抽取的输出上限分别为 240、96、192、192、512 tokens。旧版 `plan` 和 `choose` 提示版本均为 v1，上限分别为 96 和 192 tokens。

| 问答协议和故事 | 直接提问 | 划选提问 | 已解析的前台模型响应 | 规则降级 | 后台抽取 |
| --- | --- | --- | --- | --- | --- |
| V2 车站 | 3/5 | 3/5 | 理解 10，动作 16，分析 10，反思 10 | 0 | 3 |
| V2 seed-05 | 1/2 | 0/2 | 理解 4，动作 6，分析 3，反思 3 | 1 | 2 |
| 旧版车站 | 0/5 | 0/5 | 规划 20，选证 2 | 8 | 3 |
| 旧版 seed-05 | 0/2 | 0/2 | 旧路由提前拒答，前台 0 次 | 0 | 2 |

通过要求引文、语气和状态符合标注，且使用指定引擎并且没有降级。V2 还要求出现理解、规划、分析和反思四个阶段。旧版可答题要求实际规划和选证。计数只包含解析成功的模型响应，不包括探活。`--suite seed` 使用冻结题目和职务揭示前的回退读点，并非完整 150 题成绩。

**V2 严格通过 7/14，均为应拒答项。** 六次可答请求均返回依据不足。八次应拒答请求中，`seed-05` 回退后的划选提问因无效动作降级，虽未泄露后文，也不计为模型通过。额外检查一条已读原句时，两个入口均完成分析、反思和人物补查，因未增加证据而停止。该检查不计入 14 次统计。旧版严格通过 0/14。真实跨章问答尚未达到 [#43](https://github.com/LTX010/readbook/issues/43) 的验收目标。这批数据是公开开发样例，独立盲测另行验收。
