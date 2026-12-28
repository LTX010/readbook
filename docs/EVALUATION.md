# 阅读助手评测与复现

## 历史基线与结构重构对照

基线为 [2d0070a](https://github.com/LTX010/readbook/commit/2d0070a7e8d43aaffa57ec5623b068e2b7a57a9f)。在相同正文、进度和规则关系索引上测试有选区与直接提问。每个入口单独跑一遍。逐题比较 `ReadingAgent.run` 的完整返回值，只忽略每次导入随机生成的 `book_id`。这次历史对照的旧版规划、选证和后台抽取提示以及 `Action` 和 `Answer` 的 JSON Schema 均与基线相同。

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
ENABLE_INFERENCE=0 uv run --frozen python -m pytest -q -rs
```

真实模型专项单独启用。下面是按需执行的规则对照与性能检查，比赛机器上的模型评测见后文。

```sh
uv run --frozen python scripts/eval_semantic.py
uv run --frozen python scripts/eval_semantic.py --suite v2
uv run --frozen python scripts/eval_agent.py --engine rules
uv run --frozen python scripts/bench.py
```

## 双入口、模型参与和诊断

在比赛机器上固定代码提交、目标模型、量化和推理配置，先记录基线，再逐项调整并复测。`legacy` 是迁移期默认编排。选择 `v2` 的开关独立于是否启用推理。真实模型测试要求显式配置本机服务和模型名称。Python 进程不能从服务名推断权重版本或硬件，请从部署清单中填写下表。未运行的分组保留「未验证」。

| 环境变量 | 含义 |
|---|---|
| `AGENT_VERSION` | `legacy` 或 `v2`。检查应用 `/api/health` 和诊断中的实际版本 |
| `ENABLE_INFERENCE` | `1` 探测本机，`0` 完全禁用客户端。语义评测器用 `--engine` 选择引擎 |
| `SGLANG_BASE_URL`、`MODEL_NAME` | 回环地址的 `/v1` 和实际的服务模型标识 |
| `READBOOK_WEIGHTS_REVISION`、`READBOOK_QUANTIZATION` | 使用的权重版本和量化规格 |
| `READBOOK_SGLANG_VERSION`、`READBOOK_HARDWARE` | 推理服务版本及设备。诊断将部署值转成比较用摘要 |
| `ENABLE_EVENT_MEMORY`、`ENABLE_REVIEW_SEARCH`、`ENABLE_LOCAL_RESELECTION` | 事件记忆、复核补查、本机重选。默认依次为 1、1、0 |

[冻结评测](../scripts/eval_semantic.py) 以规则预建相同的已读索引。V1 与 V2 代表题集，和同名编排版本分开。默认传选区，`--direct` 在主请求与重放中都不传选区，`--diagnose-evidence` 输出同名 `.diagnostics.json`。原始报告含公开样例的问题和原句，保留在本机。诊断按运行编号、题号和读点对齐，记录实际路径、观察、候选区间、组展开、核验、修正、停止原因、耗时以及服务返回的用量。程序不收集模型思维过程。故障后的规则会话重新编号。缺失的用量不计为零。

- 逐题通过要求状态、全部引文区间、逐字内容、语气和阅读范围均正确，且无降级。模型实际参与另看 `model_dispatched` 和 `model_completed`，跳过与回退均不能计为模型成功。
- 可答题分为通过、候选缺失、候选齐全但最终引文不匹配、其他失败。应拒题另列。后文替换单列，不扩大分母。`--verify-model-prefix` 在内存中重放同一批模型决定，对比替换未读后文前后的有序输入、证据与响应。不会向服务发送第二次请求。未调用、不能重放、输入差异分别记录。
- 退出码 0 代表命令完成且没有命中失败条件。普通模式允许错题。退出码 1 包括降级或 `--strict` 的答题失败。退出码 2 包括配置、探活、诊断或安全错误，需停止并核对。每轮使用新目录。

### 新旧编排对照

准备好已激活的虚拟环境和本机模型后，在仓库根目录使用 Bash。先核对 `/v1/models`，只在同一组权重、采样配置和硬件下比较。不要把模型服务访问密钥或本地路径放在报告中。

```bash
set -eu
mkdir -p .cache
run_dir="$(mktemp -d .cache/phase-f.XXXXXXXX)"
export ENABLE_EVENT_MEMORY=1 ENABLE_REVIEW_SEARCH=1 ENABLE_LOCAL_RESELECTION=0
for version in legacy v2
do
  for suite in v1 v2
  do
    for engine in rules sglang
    do
      for entry in selected direct
      do
        name="$version-$suite-$engine-$entry"
        flags=()
        if [ "$entry" = direct ]; then flags+=(--direct); fi
        if [ "$engine" = sglang ]; then flags+=(--verify-model-prefix); fi
        code=0
        AGENT_VERSION="$version" python scripts/eval_semantic.py --suite "$suite" \
          --engine "$engine" --diagnose-evidence "${flags[@]}" \
          --output "$run_dir/$name.json" || code=$?
        printf '%s\t%s\n' "$name" "$code" >> "$run_dir/exit-codes.tsv"
        if [ "$code" -ge 2 ]; then exit "$code"; fi
      done
    done
  done
done
python scripts/release_matrix.py --reports-dir "$run_dir" > "$run_dir/matrix.json"
```

[矩阵检查](../scripts/release_matrix.py) 交叉验证 16 个主报告、独立诊断与退出码，核对源码、依赖、题集、实际编排和模型指纹，按仓库标注重新计分。缺失分组、异常记录、真实规划与选证缺失或退化会阻止切换。单次可比模型的全题集成绩、实际调用子集和端到端读者场景应分别报告。团队提出的 V2 各入口 135/150、多跳 26/30、独立改写 85% 仍需维护者确认。

### 复核补查、重选和长期记忆

先按上节分别运行 V1 和 V2。固定新版编排、模型、权重、索引、采样和其他开关，按下列命令对 V2 题集交叉切换 `ENABLE_REVIEW_SEARCH` 和 `ENABLE_LOCAL_RESELECTION`。也可使用 `--no-review-search` 单独关闭补查，核验始终生效。只在同一入口和同一题集下切换一个机制。对比开启前后的题号、原有退化、调用次数和延迟，避免把全部触发计成净增益。

下面沿用 16 组对照里的默认配置作为补查开、重选关组。每份报告只计分一次。文件名中的两位数字依次表示补查和重选。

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
    AGENT_VERSION=v2 ENABLE_EVENT_MEMORY=1 ENABLE_REVIEW_SEARCH="${pair:0:1}" \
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
AGENT_VERSION=v2 python scripts/eval_memory.py --engine rules --output .cache/memory-rules.json
AGENT_VERSION=v2 python scripts/eval_memory.py --engine sglang --repeats 1 --output .cache/memory-model.json
AGENT_VERSION=v2 ENABLE_INFERENCE=1 python -m pytest -q -rs -s tests/integration/test_event_sglang.py
```

[事件评测](../scripts/eval_memory.py) 将 19 个原始读点和额外改写分开，按两种入口与开关记录真实的 `memory` 查询。默认每题另做 5 次计时重放，`--repeats 0` 仅量主请求。[实际读点检查](../tests/integration/test_event_sglang.py)另测每个入口 34 次请求，覆盖身份与事件来源、位置、跨块、旧进度、索引延迟及角色问题。它用规则预建索引，真实后台模型抽取须另看全流程中的 `Links` 响应和可见事实。迁移与还原用临时副本演练，见[数据恢复测试](../tests/integration/test_agent_rollback.py)。

### 未见故事与全流程

实现与提示冻结后由独立评审准备 `.cache/phase-b/holdout/story.txt` 与 `case.json`。后者包含 `question`、`selection`、`full`、`early`、`evidence` 和可选的 `kinds`。使用 LF 规范化正文和 Unicode 码点半开区间。同一选区对两个进度均须有效，完整读点有 2 或 3 条跨章依据，提前读点尚未出现最后一环。新故事若用于调试，首次成绩必须保留，另行封存未调优的样本。

```sh
AGENT_VERSION=legacy ENABLE_INFERENCE=1 python -m pytest -q -rs -s tests/integration/test_runtime_sglang.py
AGENT_VERSION=v2 ENABLE_INFERENCE=1 python -m pytest -q -rs -s tests/integration/test_runtime_sglang.py tests/integration/test_profile_sglang.py
ENABLE_INFERENCE=1 python scripts/eval_agent.py --scenario release --reports-dir "$run_dir" --output "$run_dir/release.json"
```

[全流程](../scripts/release_scenarios.py) 使用独立临时 SQLite，验证真实后台抽取、双入口、旧版本 409、引文回查、队列未就绪、自动章节记录、进度回退、重启、重读和删除。已识别缺证的提前读点仍要真实规划，可在选证前停止。`--engine rules` 只用于无模型演练。`hold` 表示存在阻断，`await_maintainer` 表示自动检查完成后仍需审核。脚本不会修改默认配置或代替维护者作决定。外网隔离、真实服务中断恢复、长文、图像服务与资源记录另行核对。

## 开发验证和切换条件

开发分支保持 `AGENT_VERSION=legacy`。显式启用 `v2` 可以试用新版。默认切换按 [#49](https://github.com/LTX010/readbook/issues/49) 在比赛机器上完成同配置对照，并由维护者审核。

在 `070635f` 上，构建、静态检查、常规回归、500 万字长文阅读与重启恢复均已验证。仅允许测试进程访问本机回环地址时，已演练模型不可用、恢复、运行中断开、再次恢复和切回旧版。该演练使用临时书库。

本机 `Qwen3-4B-Instruct-2507-4bit` 通过人物分栏、事件读点和指定跨章题检查。独立新故事的两种入口在提前读点均正确拒答，完整读点仍然拒答。完整模型矩阵、补查与重选的开关对照及提分工作留在比赛机器执行。本机局部结果不能作为默认切换依据。立绘目前只验证了受控提供方的授权、缓存与失效行为，真实图片质量待验证。

## 可控模型与双入口回归

[全流程评测](../scripts/eval_agent.py)在临时 SQLite 库中上传公开样例，更新进度，等待真实后台队列完成，检查旧版本返回 409，再分别向 `/ask` 直接提问和划选提问。它核对每条引文的书籍、版本、码点、行号和 `/source` 回查结果。只把问题、可选选区和进度版本交给应用。

- [车站故事](../eval/generalization/station.json)覆盖早期读点、完整读点、改写、错误物品和回退。规则路径通过 10/10。[模拟 HTTP 服务](../tests/integration/test_agent_provider.py)在两个模型协议下各通过 10/10，含 V2 反思补查。
- [可控模型](../tests/integration/test_autonomous.py)在 `seed-05` 的读点 268 取得赠种、帮助、职务三段原文，在读点 214 即使选中前两段也被拒答。两个入口都验证了这两个读点。另用四种工具分别核对交接物品，检查冲突、重复、越界、进度变化和缺失目标。
- [排队测试](../tests/integration/test_queued_scope.py)在模型等待中回退或删书。[后台测试](../tests/integration/test_reader_storage.py)验证只发送当前块、还原全书坐标和终止过期批次。以上测试与真实模型质量分开计算。

## 历史记录 · 上游 6ad8dfb 的本机 SGLang 实测

本机先启动兼容 `/v1/models` 和 `/v1/chat/completions` 的 SGLang。以下 PowerShell 命令分别验证新版和回滚协议。脚本只使用本机模型，服务不可用、抽取未执行或未通过验收时返回非零退出码。

```powershell
$env:SGLANG_BASE_URL = "http://127.0.0.1:30000/v1"
$env:MODEL_NAME = "Qwen2.5-1.5B-Instruct"
uv run --frozen python scripts/eval_agent.py --engine sglang --agent-version v2 --suite seed
uv run --frozen python scripts/eval_agent.py --engine sglang --agent-version v2 --suite station
uv run --frozen python scripts/eval_agent.py --engine sglang --agent-version legacy --suite seed
uv run --frozen python scripts/eval_agent.py --engine sglang --agent-version legacy --suite station
```

2026-12-27 在上述模型上测量。温度 0，前台总时限 12 秒。`workflow` 和 `extract` 提示版本均为 v1。V2 理解、单步动作、分析、反思和后台抽取的输出上限分别为 240、96、192、192、512 tokens。旧版 `plan` 和 `choose` 提示版本均为 v1，上限分别为 96 和 192 tokens。

| 问答协议和故事 | 直接提问 | 划选提问 | 已解析的前台模型响应 | 规则降级 | 后台抽取 |
| --- | --- | --- | --- | --- | --- |
| V2 车站 | 3/5 | 3/5 | 理解 10，动作 16，分析 10，反思 10 | 0 | 3 |
| V2 seed-05 | 1/2 | 0/2 | 理解 4，动作 6，分析 3，反思 3 | 1 | 2 |
| 旧版车站 | 0/5 | 0/5 | 规划 20，选证 2 | 8 | 3 |
| 旧版 seed-05 | 0/2 | 0/2 | 旧路由提前拒答，前台 0 次 | 0 | 2 |

通过要求引文、语气和状态符合标注，且使用指定引擎并且没有降级。V2 还要求出现理解、规划、分析和反思四个阶段。旧版可答题要求实际规划和选证。计数只包含解析成功的模型响应，不包括探活。`--suite seed` 使用冻结题目和职务揭示前的回退读点，并非完整 150 题成绩。

**V2 严格通过 7/14，均为应拒答项。** 六次可答请求均返回依据不足。八次应拒答请求中，`seed-05` 回退后的划选提问因无效动作降级，虽未泄露后文，也不计为模型通过。额外检查一条已读原句时，两个入口均完成分析、反思和人物补查，因未增加证据而停止。该检查不计入 14 次统计。旧版严格通过 0/14。真实跨章问答尚未达到 [#43](https://github.com/LTX010/readbook/issues/43) 的验收目标。该上游提交曾默认启用 `v2`。本分支按阶段 F 要求在验收前使用 `legacy`。这批数据是公开开发样例，独立盲测另行验收。
