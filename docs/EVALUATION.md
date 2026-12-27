# 阅读助手评测与复现

## 结构重构对照

基线为 [2d0070a](https://github.com/LTX010/readbook/commit/2d0070a7e8d43aaffa57ec5623b068e2b7a57a9f)。在相同正文、进度和规则关系索引上测试有选区与直接提问。每个入口单独跑一遍。逐题比较 `ReadingAgent.run` 的完整返回值，只忽略每次导入随机生成的 `book_id`。旧版规划、选证和后台抽取提示以及 `Action` 和 `Answer` 的 JSON Schema 均与基线相同。

| 规则题集 | 有选区 | 直接提问 | 每个入口的未读后文替换 | 与主线返回一致 |
| --- | --- | --- | --- | --- |
| [V1](../eval/semantic/README.md) | 45/45 | 38/45 | 18/18 | 126/126 |
| [V2](../eval/semantic_v2/README.md) | 106/150 | 90/150 | 150/150 | 600/600 |

726 次一致性对照包括原题和后文替换。题集分数按原题计算。两个入口合计有 390 次原题请求，另有 336 次后文替换请求。答题错误仍算错误，安全检查未发现越界或后文替换造成的差异。

## 本地运行

从仓库根目录执行，先安装前端依赖再构建。前端回归由 pytest 启动临时 HTTP 服务，在 jsdom 中加载构建产物。当前测试环境会出现一条 Starlette 对 TestClient 使用 httpx 的弃用提示。

```sh
npm ci --prefix frontend
npm run build --prefix frontend
uv run --frozen ruff check backend tests scripts
uv run --frozen python -m pytest -q -rs
uv run --frozen python scripts/eval_semantic.py
uv run --frozen python scripts/eval_semantic.py --suite v2
uv run --frozen python scripts/eval_agent.py --engine rules
uv run --frozen python scripts/bench.py
```

冻结评测器的默认入口使用标注选区。以下代码可在项目 Python 环境中复现直接提问对照，原题及其未读后文替换都省略选区。

```python
import asyncio
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.agent import ReadingAgent
from backend.storage import Store
from scripts import eval_semantic

class Direct(ReadingAgent):
    async def run(self, key, revision, selection, question):
        return await super().run(key, revision, None, question)

for suite in ("v1", "v2"):
    with TemporaryDirectory() as folder, patch.object(eval_semantic, "ReadingAgent", Direct):
        store = Store(Path(folder), "eval-rules")
        with closing(store.db):
            rows = asyncio.run(eval_semantic.evaluate(store, suite=suite))
        print(suite, eval_semantic.summarize(rows))
```

`eval_semantic.py` 在前台问答前用规则预建关系索引。`--engine sglang` 测量前台模型路径。`eval_doupo.py` 需要与[长篇标注](../eval/doupo/README.md)一致的本地书籍版本，正文不入库。`bench.py` 测量 500 万字后端导入与检索，完整浏览器长文测试另见 [README](../README.md#长文性能测试)。

## 可控模型与双入口回归

[全流程评测](../scripts/eval_agent.py)在临时 SQLite 库中上传公开样例，更新进度，等待真实后台队列完成，检查旧版本返回 409，再分别向 `/ask` 直接提问和划选提问。它核对每条引文的书籍、版本、码点、行号和 `/source` 回查结果。只把问题、可选选区和进度版本交给应用。

- [车站故事](../eval/generalization/station.json)覆盖早期读点、完整读点、改写、错误物品和回退。规则路径通过 10/10。[模拟 HTTP 服务](../tests/integration/test_agent_provider.py)在两个模型协议下各通过 10/10，含 V2 反思补查。
- [可控模型](../tests/integration/test_autonomous.py)在 `seed-05` 的读点 268 取得赠种、帮助、职务三段原文，在读点 214 即使选中前两段也被拒答。两个入口都验证了这两个读点。另用四种工具分别核对交接物品，检查冲突、重复、越界、进度变化和缺失目标。
- [排队测试](../tests/integration/test_queued_scope.py)在模型等待中回退或删书。[后台测试](../tests/integration/test_reader_storage.py)验证只发送当前块、还原全书坐标和终止过期批次。以上测试与真实模型质量分开计算。

## 本机 SGLang 实测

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

**V2 严格通过 7/14，均为应拒答项。** 六次可答请求均返回依据不足。八次应拒答请求中，`seed-05` 回退后的划选提问因无效动作降级，虽未泄露后文，也不计为模型通过。额外检查一条已读原句时，两个入口均完成分析、反思和人物补查，因未增加证据而停止。该检查不计入 14 次统计。旧版严格通过 0/14。真实跨章问答尚未达到 [#43](https://github.com/LTX010/readbook/issues/43) 的验收目标。当前默认编排已切换到 `v2`，以上结果仍使用表中指定的版本。这批数据是公开开发样例，独立盲测另行验收。
