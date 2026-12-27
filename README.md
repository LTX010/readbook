# 前情 · ChapterWise

离线 TXT 阅读器和可回退的前情查询 Agent。默认在本地按原文线索做多步查找，**不初始化推理客户端、不连接模型、不需要 GPU**。可启用本机 SGLang，或[配置外部大模型 API](docs/EXTERNAL_LLM.md) 用于规划和选证。外部模式会将问题、选区和相关已读片段发送给指定服务商。

## 在本机使用

本项目工作目录已经安装依赖并构建前端时，Windows 运行 `.\scripts\start.ps1`，Linux 运行 `sh scripts/start.sh`。打开 [本地阅读器](http://127.0.0.1:8765/)。按 Ctrl+C 停止。只运行一个服务进程。

新环境先安装 uv 和 Node.js 22.12+，建议 Node.js 24。在项目根目录运行一次以下命令准备依赖，初次安装需要网络或已有依赖缓存。

```sh
uv sync --frozen --python 3.12
npm ci --prefix frontend
npm run build --prefix frontend
```

PowerShell 若不允许运行脚本，可在根目录直接执行 `.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765 --no-access-log`。重新构建网页后刷新页面，修改 Python 后重启服务。开发时可以另开终端运行 `npm run dev --prefix frontend`，Vite 将 API 转发到本机 8765。

### 第一次体验

1. 首次使用会打开原创样书《雾港来信》。也可在右上角导入本地 UTF-8 TXT，单文件上限 50 MiB。用书架切书或删除应用副本。
2. 顺着读到第一章末尾，前台阅读时间达标后自动记录已读，无需点击或确认。页面保留当前阅读位置。
3. 在“原文”或“关系”栏输入“那封信当时交给了谁？”，回车即可查看带行号的已读原文。输入人名则查找原文提及。短语被识别为查找词时，可在末尾加问号。“问前文”也支持独立提问。先划选或查找“陆桥”，再点“问前文”，试试“和谁有来往？对方第一次出现在哪？”。助手先找到陆桥交信给苏禾，再追查苏禾第一次出现的段落。展开“本地规则检索”可查看每次查找的来源，点击引文返回原句。
4. 回到已读段落，划选文字并点“回退到选区”，检查之后的关系和引文不再可见。点“重置”可清空已读范围。

点章号左侧或章末导航栏中间的“目录”查看全部章名，输入章号或章名可跳转，点“定位当前章”返回正在阅读的条目。

每章按字符数计算所需时间，每 500 个字符计 1 秒（不足 500 按 500 计），再加 1 秒，上限 10 秒。浏览器按书籍、进度版本和章节累计有效时长，在同一浏览器刷新或切书后可继续计时。切到后台、窗口失焦或打开目录时暂停。快速切章和跳章都不会被拦住。若中间有遗漏，点“继续读第 N 章”可回到首个未读位置，助手只使用连续读完的内容。

### 连续阅读和沉浸模式

- 章内连续滚动，超长章按需接续，章末用“上一章”“目录”“下一章”导航。无章节标题的 TXT 沿用导入时生成的节序号。
- 顶部细线表示本章浏览位置，剩余分钟按每分钟约 500 个字符估算。书架显示上次浏览的章节和全书连续已读比例。跳读只改变浏览位置，助手仍只使用连续已读内容。
- 点击顶部四角图标或按 `I` 进入沉浸阅读。下滑收起阅读工具，上滑或轻点正文恢复。宽屏默认在右侧显示助手。普通和沉浸模式共用顶部的“前情助手”开关，收起后正文居中，浏览器记住展开状态。窄屏顶部保留“前情助手”入口。划词、查看来源或收起助手都不会退出沉浸模式。按 `Esc` 先关闭浮层或离开助手输入框，再退出沉浸。点击 `Aa` 设置主题、字体、字号、行距、段距和行宽。排版偏好与沉浸开关保留在当前浏览器。
- 桌面端用 `←` / `→` 切章，`C` 打开目录，`A` 聚焦右侧助手输入框或打开窄屏助手。输入文字、中文输入法组词或弹窗打开时不触发切章快捷键。

本地 SQLite 位于 `.data/reader.sqlite`。文本、进度和分析任务保留在本机。可在启动前设置 `DATA_DIR` 更换目录、`APP_PORT` 更换端口。`SEED_SAMPLES=0` 使新数据目录保持空书架。示例仅在初始化时导入一次。

## Agent 运行方式

查看[模块依赖和问答流程](docs/AGENT_ARCHITECTURE.md)、[能力与迁移进度](docs/FEATURE_MATRIX.md)和[评测复现说明](docs/EVALUATION.md)。

按 [#43](https://github.com/LTX010/readbook/issues/43) 的设计，直接提问和划选提问先检查书籍、进度版本和已读范围。启用 V2 后，本机 SGLang 拆解任务，自主选择原文检索、人物查询、关系查询或长期记忆。模型分析和复核证据后，缺证且有可靠线索时最多重新规划一次。服务端验证选择、原文和进度，再返回可回查的引文。

### 启动新版问答

在仓库根目录使用 PowerShell，先确保本机 SGLang 已启动。若服务仅提供一个模型，省略 `MODEL_NAME` 会使用探活返回的首个模型。

```powershell
$env:ENABLE_INFERENCE = "1"
$env:AGENT_VERSION = "v2"
$env:SGLANG_BASE_URL = "http://127.0.0.1:30000/v1"
.\scripts\start.ps1
```

访问 [本机健康检查](http://127.0.0.1:8765/api/health) 确认 `model_state` 为 `ready` 且 `agent_version` 为 `v2`。迁移期间默认使用 `legacy` 旧协议。要回滚，在启动前设置 `$env:AGENT_VERSION = "legacy"`。默认 `ENABLE_INFERENCE=0`，不连接模型服务。外部模型只在显式启用的[开发模式](docs/EXTERNAL_LLM.md)中使用。

### 运行边界

- [运行器](backend/reading_agent/runtime/orchestrator.py) 在本机问答中为模型排队、规划、分析、反思和补查共用 12 秒。请求期间进度变化会终止问答。明确拒答、冲突或校验不完整时显示依据不足。
- [证据筛选](backend/reading_agent/evidence/checks/support.py) 用于离线普通问答、模型选证和失败后的本地重试。先检查候选原文能否支持问题，再按相关性选句。例如问页数时，只有书名或其他单位的数字不足以作答。没有合适的证据时返回 `INSUFFICIENT`，仍可用人物卡查看字面命中。
- [多段取证](backend/reading_agent/evidence/checks/joins.py) 支持部分需要联合核对的问法，如转交同一件物品、核对报价与出价人、沿别名查找后续行动。模型漏选关键环节时返回依据不足。见[离线推理复评](eval/doupo/agent.md)。
- [时间对照](backend/reading_agent/evidence/checks/comparison.py) 支持部分明确点出两份来源的问法。例如选中“列车”后问“车票和时刻表上列车到站时间一致吗？”。助手按事件查找两方记录，必要时沿已有引文补查一次，再展示原句供读者核对。
- [多步查找](backend/reading_agent/runtime/state.py) 只在当前问题内保存证据与工具结果。每个模型会话合计最多执行 4 次查找，证据表最多 8 段、合计 2200 字符，最终引用最多 3 段。离线策略支持从明确关系追查对方的首次或上次提及、部分对白或另一条关系。遇到没有后续证据的分支会在预算内换人继续查找。
- [BM25 全文检索](backend/bm25.py) 检索全部已读章节，结合问题关键词、同章对白和独立记录排序。索引仅驻留内存，进度前进时按需补扫，回退时按缩短的已读范围重建。规则问答和模型的 `search` 共用此路径，无需额外安装依赖。
- [文本工具](backend/text.py) 负责码点切片、检索和取证。[规则](backend/reading_agent/memory/extract.py) 提取有限的显式交付、帮助、同行和自称关系。对同名、隐含关系、复杂指代、长引语和多义问题可能漏检或误判，请核对原句。
- [后台任务](backend/jobs.py) 按已读块处理，回退后按原文范围和使用过的最远输入位置过滤。[存储](backend/storage.py) 负责进度版本、队列恢复与删除联动。
- [接口](backend/main.py) 提供 `/api/books` 和 `/api/health`。默认问答返回 `engine=rules`，找到原文为 `RAW_ONLY`，无法取证为 `INSUFFICIENT`。不把匹配到的句子当作模型判断。没有自动剧情摘要或自由对话。

问答响应的 `steps` 记录查找类型、来源编号和本步命中编号。`source` 为空表示从问题或初始选区查起。`tools` 记录规划、分析、复核、选择、回退和校验等阶段。`fallback` 非空表示模型路径中断，`steps` 对应独立执行的本地查找。详细约束见[技术设计](docs/TECH_DESIGN.md#52-逐步规划与工具执行)。

### 模型不可用时

助手底部显示当前检索模式和已完成的片段数。未启用模型时，前台检索和后台整理都使用本地规则。启用后如果正在连接或模型暂不可用，仍可阅读、自动记录进度、检索和回查原文。后台暂缓领取模型任务，连接恢复后自动继续。单次问答超时、模型服务错误或模型响应违反协议时，回答上方会提示本次已改用本地规则。

后台任务连续两次处理失败后等待手动重试。点击「重试」只处理当前已读范围内的失败片段。模型暂不可用时可先点「重新排队」，恢复后继续处理。若显示「暂时无法获取分析状态」，请检查阅读器服务是否仍在运行，页面会自动重试状态查询。

### 直接调用 Agent

在项目根目录、Python 虚拟环境内运行下面的例子。该例使用临时库，读到第二段末再查询“信”，不会改变阅读器数据。

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from backend.agent import ReadingAgent, Span
from backend.main import Change
from backend.storage import Store

with TemporaryDirectory() as folder:
    store = Store(Path(folder), "local-rules")
    try:
        text = "陆桥把信交给苏禾。\n老裁缝说：“我猜是你姐姐写的。”\n陆桥说：“信是我写的。”"
        book = store.add("示例.txt", text.encode())
        state = store.progress(book["id"], Change(revision=0, cursor=26, confirm=True))
        result = asyncio.run(ReadingAgent(store).run(
            book["id"], state["revision"], Span(3, 4), "信是谁写的？"
        ))
        print(result)
    finally:
        store.db.close()
```

## 验证

```sh
uv run --frozen python -m pytest -q
uv run --frozen ruff check backend tests scripts
uv run --frozen python scripts/bench.py
uv run --frozen python scripts/eval_agent.py --engine rules
uv run --frozen python scripts/eval_semantic.py
uv run --frozen python scripts/eval_semantic.py --suite v2
```

本机模型验收可用 `uv run --frozen python scripts/eval_agent.py --engine sglang --agent-version v2 --suite seed` 复现 #43 的跨章与回退场景，换成 `--suite station` 可运行新故事。脚本会独立报告模型和规则降级，当前实测限制见[评测记录](docs/EVALUATION.md)。

`eval_semantic.py` 默认运行 [V1 的 45 道题](eval/semantic/README.md)，使用 `--suite v2` 运行 [V2 的 150 道独立评测题](eval/semantic_v2/README.md)。本地规则的逐题结果分别写入 `.cache/semantic-rules.json` 和 `.cache/semantic-v2-rules.json`。可加 `--strict` 在出现错题时返回非零退出码。

[《斗破苍穹》长篇独立评测](eval/doupo/README.md)使用本地小说文件，包含 50 组证据出现前后的配对问题和 32 次跨章回查。[BM25 复评](eval/doupo/bm25.md)分别统计候选是否找齐、最终引文是否命中以及误答和错误拒答。

### 前端回归测试

[前端测试](frontend/tests/)使用 jsdom 驱动编译后的 React 页面，由 `tests/test_ui.py` 启动临时 HTTP 服务和数据库。修改前端后先重新构建。缺少 Node.js、jsdom 或构建产物时，pytest 会跳过相关用例并显示原因。

```sh
npm run build --prefix frontend
uv run --frozen python -m pytest -q -rs tests/test_ui.py
```

### 长文性能测试

`scripts/bench.py` 测量后端存储和检索。要测试真实页面，构建前端后使用已安装的 Chrome 运行以下命令。

```sh
uv run --frozen --with playwright==1.56.0 python scripts/bench_long_text.py
```

脚本在临时目录生成 500 万字符的 TXT，执行 3 次独立导入和 100 次查询，验证首章自动记录和跳章保护，再预置前 1999 章已读，验证末章自动记录、重启恢复、删除及迟到任务写回。结果仅保存在本地 `.cache/bench_long_text.json`。

[产品需求](docs/PRD.md) · [技术设计](docs/TECH_DESIGN.md) · [MVP 计划](docs/MVP_PLAN.md)
