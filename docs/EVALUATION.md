# 阅读助手评测与复现

## 结构重构对照

基线为 [2d0070a](https://github.com/LTX010/readbook/commit/2d0070a7e8d43aaffa57ec5623b068e2b7a57a9f)。在相同正文、进度和规则关系索引上测试有选区与直接提问。每个入口单独跑一遍。逐题比较 `ReadingAgent.run` 的完整返回值，只忽略每次导入随机生成的 `book_id`。模型提示和动作、选证的 JSON Schema 也与基线相同。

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

## 真实服务与双入口回归

本机先启动兼容 `/v1/models` 和 `/v1/chat/completions` 的 SGLang。以下为 PowerShell 示例。

```powershell
$env:SGLANG_BASE_URL = "http://127.0.0.1:30000/v1"
$env:MODEL_NAME = "Qwen2.5-1.5B-Instruct"
uv run --frozen python scripts/eval_agent.py --engine sglang
```

[全流程评测](../scripts/eval_agent.py)使用临时 SQLite 库，通过应用接口上传[原创车站故事](../eval/generalization/station.txt)，等候真实后台任务，再进行直接提问和划选提问。读点覆盖第一章、跨章、问题改写、错误物品和回退。脚本校验旧版本请求失效、实际引擎、引文区间、语气、原文回查及调用记录。输出只含样例编号、区间、动作、耗时、计数和状态等元数据。

- 规则模式不创建模型客户端。5 组共 10 个请求通过，两个入口的引文一致。
- [模拟 HTTP 测试](../tests/integration/test_agent_provider.py)验证适配器、规划、选证与后台任务集成。它不计入实机成绩。
- 实机基线使用本机 `Qwen2.5-1.5B-Instruct`，温度 0，规划、选证、抽取提示均为 v1，输出上限分别为 96、192、512 tokens。主线与结构重构各跑一次，去掉延迟后逐项一致。每轮有 3 次后台抽取、20 次规划、2 次选证通过响应格式校验。计数不包括探活，也不代表证据正确。

| 车站样例 | 实机基线结果（每种入口） |
| --- | --- |
| 第一章、完整读点、错误物品、回退 | 后续动作更换目标却缺少来源，触发 `invalid_action`，8 次规则降级 |
| 问题改写 | 只检索原文，缺少可验证的交接步骤，2 次依据不足 |

实机基线在要求模型独立完成且不降级的口径下为 0/10。该故事是公开开发回归样例。独立盲测需由评审者另提供未用于开发的故事。模型服务不可用、抽取失败或验收未通过时，脚本以非零状态退出。
