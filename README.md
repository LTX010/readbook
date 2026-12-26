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

1. 首次使用默认打开[《斗破苍穹（剧情导读）》](samples/0-斗破苍穹（剧情导读）.txt)。这份导读用 18 章概述前期情节，章号与原著不同。也可在右上角导入本地 UTF-8 TXT，单文件上限 50 MiB。用书架切书或删除应用副本。
2. 顺着读到第一章末尾，前台阅读时间达标后自动记录已读，无需点击或确认。页面保留当前阅读位置。
3. 在“原文”或“关系”栏输入“萧炎的测验结果是什么？”，回车即可查看带行号的已读原文。也可以在“问前文”独立提问。阅读导读时，选中第一章末尾的“萧炎”，试试“和谁有来往？对方第一次出现在哪？”。展开“本地规则检索”即可查看助手沿同行关系查找萧薰儿的过程。
4. 回到已读段落，划选文字并点“回退到选区”，检查之后的关系和引文不再可见。点“重置”可清空已读范围。

点章号左侧或底部翻页栏中间的“目录”查看全部章名，输入章号或章名可跳转，点“定位当前章”返回正在阅读的条目。桌面端可通过顶栏的“前情助手”收起或展开右侧栏，浏览器会记住这一设置。手机端用右下角按钮打开助手。

每章按字符数计算所需时间，每 500 个字符计 1 秒（不足 500 按 500 计），再加 1 秒，上限 10 秒。长章分页累计。切到后台、窗口失焦或打开目录时暂停。快速翻页和跳章都不会被拦住。若中间有遗漏，点“继续读第 N 章”可回到首个未读位置，助手只使用连续读完的内容。

### 人物形象

在已读正文中选中人名后点「形象」，或在该栏直接输入人名。在未读页划选时，只用选词在本机查找已读范围内的同名记录，未读页内容不会作为证据。点身份、立绘依据或代表性言行可以回查原句。出现不同身份的同名记录时，先按带出处的片段选择。展开卡片下方的查找记录，可查看身份、外貌、言行三类证据的检索情况和别名补查。

在《斗破苍穹（剧情导读）》中读完第一章，可查「萧薰儿」与萧炎同行的记录。该章没有足够的外貌描写，不会请求立绘。要试用立绘，可以把下面两行保存为 UTF-8 TXT，导入后读到章末。

```text
第一章 雨夜
医师林安左眉有一道浅疤，穿青色长衫。医师林安救下阿兰。
```

#### 人物形象如何使用 Agent

- **默认本地规则**。人物卡和问答均由 `ReadingAgent.run()` 处理。人物卡按已读范围调用 BM25 和具名原句匹配，从已明确揭示的别名补查一次，按来源核对身份、立绘特征和代表性言行。
- **本机 SGLang**。启用且模型就绪时，Agent 自动使用模型规划别名补查和选择各栏的原文编号。模型超时、返回无效编号或跨栏选证时，重新走本地规则。
- **外部文字模型**。启用外部模式时，打开卡片仍用本地规则。点击「用外部模型整理」才会向配置的服务商发送人名和已读候选原文，详见[发送内容与费用](docs/EXTERNAL_LLM.md#发送内容与费用)。

模型只能选择候选证据。身份、可视特征和言行都从原文提取，复杂指代、隐含身份和罕见服饰仍可能漏检。文字模型不生成图片。

#### 可选图像服务

图像服务与问答模型独立。默认关闭，无需密钥即可查看文字卡片。要启用，请在启动服务前设置以下环境变量并重启阅读器。

| 环境变量 | 用途 |
| --- | --- |
| `PORTRAIT_BASE_URL` | 图像服务的 API 根地址，例如 `http://127.0.0.1:9000/v1`。远程地址必须使用 HTTPS |
| `PORTRAIT_MODEL` | 服务端支持的图像模型名称 |
| `PORTRAIT_API_KEY` | 图像服务的 Bearer 密钥。回环地址允许省略，外部服务必填 |

服务需支持 `POST /images/generations`，接收 `model`、`prompt`、`n=1`，并在 `data[0].b64_json` 中返回不超过 8 MiB 的 PNG、JPEG 或 WebP。仅返回图片链接的服务不适用。

打开卡片不会调用图像服务。点击「生成立绘」时，图像服务接收按钮上方列出的可视特征和通用画风提示，不附带书名、人名或整段原文。使用外部服务可能产生费用。AI 示意图中的未说明细节属于艺术补充。立绘缓存在本地书库，回退到依据之前会移除对应缓存，删除书籍也会删除立绘。

### 使用本地全文

将有权使用的 UTF-8 全文放在 `.data/imports/斗破苍穹.txt`（若设置了 `DATA_DIR`，使用其下的 `imports` 目录）。新书库优先加载该文件，缺失或无法读取时使用导读。已有导读的书库也可在放好文件后重启，阅读器会保留有进度的导读并单独导入全文。两者进度不互通。删除后的样书不会在下次启动时重新出现。全文由读者本地提供，应用不会联网下载。

本地 SQLite 位于 `.data/reader.sqlite`。文本、进度和分析任务保留在本机。可在启动前设置 `DATA_DIR` 更换目录、`APP_PORT` 更换端口。`SEED_SAMPLES=0` 使新数据目录保持空书架。该设置也可关闭自动样书升级。

## Agent 运行方式

- [运行器](backend/agent.py) 每次读取服务端的书籍、进度版本与已读前缀。命中未来问题规则时停止，简单的位置查询直接查找。无选区时可以直接问“程青把木牌交给谁，对方又转交给谁？”。助手会在已读原文中定位程青，沿收件人查找第二次交接。启用模型后，三个提问入口都支持多轮工具规划和选证。
- [证据筛选](backend/evidence.py) 用于离线普通问答、模型选证和失败后的本地重试。先检查候选原文能否支持问题，再按相关性选句。例如问页数时，只有书名或其他单位的数字不足以作答。没有合适的证据时返回 `INSUFFICIENT`，仍可用人物卡查看字面命中。
- [多段取证](backend/joins.py) 支持部分需要联合核对的问法，如转交同一件物品、核对报价与出价人、沿别名查找后续行动。模型漏选关键环节时返回依据不足。见[离线推理复评](eval/doupo/agent.md)。
- [时间对照](backend/comparison.py) 支持部分明确点出两份来源的问法。例如选中“列车”后问“车票和时刻表上列车到站时间一致吗？”。助手按事件查找两方记录，必要时沿已有引文补查一次，再展示原句供读者核对。
- [多步查找](backend/planning.py) 只在当前问题内保存证据与工具结果。每次规划最多执行 4 次查找，证据表最多 8 段、合计 2200 字符，最终引用最多 3 段。离线策略支持从明确关系追查对方的首次或上次提及、部分对白或另一条关系。遇到没有后续证据的分支会在预算内换人继续查找。
- [BM25 全文检索](backend/bm25.py) 检索全部已读章节，结合问题关键词、同章对白和独立记录排序。索引仅驻留内存，进度前进时按需补扫，回退时按缩短的已读范围重建。规则问答和模型的 `search` 共用此路径，无需额外安装依赖。
- [文本工具](backend/text.py) 负责码点切片、检索和取证。[规则](backend/rules.py) 提取有限的显式交付、帮助、同行和自称关系。对同名、隐含关系、复杂指代、长引语和多义问题可能漏检或误判，请核对原句。
- [后台任务](backend/jobs.py) 按已读块处理，回退后按原文范围和使用过的最远输入位置过滤。[存储](backend/storage.py) 负责进度版本、队列恢复与删除联动。
- [接口](backend/main.py) 提供 `/api/books` 和 `/api/health`。默认问答返回 `engine=rules`，找到原文为 `RAW_ONLY`，无法取证为 `INSUFFICIENT`。不把匹配到的句子当作模型判断。没有自动剧情摘要或自由对话。
- [推理模块](backend/inference.py) 提供逐步决策、证据选择与后台关系抽取接口。将 `ENABLE_INFERENCE=1`、`SGLANG_BASE_URL=http://127.0.0.1:30000/v1`、`MODEL_NAME` 设置为对应本机服务的配置后重启应用。启动脚本仅启动阅读器。模型规划与选择共用 12 秒，失败后丢弃该轮候选，重新走本地查找。当前通过模拟 HTTP 响应验证了调用协议，真实模型表现待测。

问答响应的 `steps` 记录查找类型、上一步的证据编号和本步命中编号。`source` 为空表示从问题或初始选区查起。`tools` 保留底层调用记录，包括规划、选择、回退和核验。`fallback` 非空时表示模型路径中断，`steps` 对应重新执行的本地查找。详细约束见[技术设计](docs/TECH_DESIGN.md#52-逐步规划与工具执行)。

### 模型不可用时

助手底部显示当前检索模式和已完成的片段数。未启用模型时，前台检索和后台整理都使用本地规则。启用后如果正在连接或模型暂不可用，仍可阅读、自动记录进度、检索和回查原文。后台暂缓领取模型任务，连接恢复后自动继续。单次问答超时或模型结果未通过校验时，回答上方会提示本次已改用本地规则。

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
uv run --frozen python scripts/eval_semantic.py
uv run --frozen python scripts/eval_semantic.py --suite v2
```

默认运行 [V1 的 45 道题](eval/semantic/README.md)，使用 `--suite v2` 运行 [V2 的 150 道独立评测题](eval/semantic_v2/README.md)。本地规则的逐题结果分别写入 `.cache/semantic-rules.json` 和 `.cache/semantic-v2-rules.json`。可加 `--strict` 在出现错题时返回非零退出码。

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
