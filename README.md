# 前情 · ChapterWise

支持离线阅读的 TXT 阅读器和可回退的前情查询 Agent。**所有问答统一使用 V2 工作流，默认连接本机 SGLang**。连接未就绪或中断时，问答自动使用本地规则。外部模型仅在显式[配置并启用外部 API](docs/EXTERNAL_LLM.md) 后接收问题、选区和相关已读片段。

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
3. 在“原文”或“关系”栏输入“那封信当时交给了谁？”，回车即可查看带行号的已读原文。输入人名则查找原文提及。短语被识别为查找词时，可在末尾加问号。“问前文”也支持独立提问。先划选或查找“陆桥”，再点“问前文”，试试“和谁有来往？对方第一次出现在哪？”。展开回答下方的查找记录可查看每一步的来源，有引文时可点击返回原句。
4. 划选姓名后点“形象”，或在“形象”栏直接输入姓名。遇到同名人物，先按身份和原句选人。卡片显示基本身份、AI 人物立绘和最多三条代表性言行。展开“立绘依据”可核对外貌描写。点引文或“身份关联”查看出处，按 `Esc` 返回。
5. 回到已读段落，划选文字并点“回退到选区”，检查之后的关系和引文不再可见。点“重置”可清空已读范围。回退到身份揭示或外貌描写之前，依赖这些内容的旧图也会失效。

**文字整理和立绘分别授权。** 本机文字模型可用时会按栏选证，服务故障或返回无效时改用本地规则。开发环境启用外部文字模型后，只有点击“使用外部模型整理”才会为人物卡发送姓名和相关已读原句。

**本机立绘默认关闭。** 打开卡片不会生成图片。有可核实的外貌依据且本机服务已启用时，点击“生成立绘”才会把核实过的外貌特征交给本机服务，不发送书名、姓名或原文。有效缓存可直接复用。AI 示意图仅供参考。缺少依据、服务未启用或生成失败时，仍可查看文字和出处。

开发者可按 [PortraitProvider 接口](backend/portrait.py) 接入可信的本机服务，在应用入口调用 `create_app(portrait_provider=provider)` 并重启。适配器的异步 `render(descriptions)` 返回静态 PNG 字节，服务、模型或画风变化时需更新 `version`。移除适配器并重启即可关闭立绘。若还要撤回“形象”入口，设置 `ENABLE_PROFILE=0` 后重启并刷新页面，无需清空书库。

点章号左侧或章末导航栏中间的“目录”查看全部章名，输入章号或章名可跳转，点“定位当前章”返回正在阅读的条目。

每章按字符数计算所需时间，每 500 个字符计 1 秒（不足 500 按 500 计），再加 1 秒，上限 10 秒。浏览器按书籍、进度版本和章节累计有效时长，在同一浏览器刷新或切书后可继续计时。切到后台、窗口失焦或打开目录时暂停。快速切章和跳章都不会被拦住。若中间有遗漏，点“继续读第 N 章”可回到首个未读位置，助手只使用连续读完的内容。

### 连续阅读和沉浸模式

- 章内连续滚动，超长章按需接续，章末用“上一章”“目录”“下一章”导航。无章节标题的 TXT 沿用导入时生成的节序号。
- 顶部细线表示本章浏览位置，剩余分钟按每分钟约 500 个字符估算。书架显示上次浏览的章节和全书连续已读比例。跳读只改变浏览位置，助手仍只使用连续已读内容。
- 点击顶部四角图标或按 `I` 进入沉浸阅读。下滑收起阅读工具，上滑或轻点正文恢复。宽屏默认在右侧显示助手。普通和沉浸模式共用顶部的“前情助手”开关，收起后正文居中，浏览器记住展开状态。窄屏顶部保留“前情助手”入口。划词、查看来源或收起助手都不会退出沉浸模式。按 `Esc` 先关闭浮层或离开助手输入框，再退出沉浸。点击 `Aa` 设置主题、字体、字号、行距、段距和行宽。排版偏好与沉浸开关保留在当前浏览器。
- 桌面端用 `←` / `→` 切章，`C` 打开目录，`A` 聚焦右侧助手输入框或打开窄屏助手。输入文字、中文输入法组词或弹窗打开时不触发切章快捷键。

本地 SQLite 位于 `.data/reader.sqlite`。文本、进度和分析任务保留在本机。可在启动前设置 `DATA_DIR` 更换目录、`APP_PORT` 更换端口。`SEED_SAMPLES=0` 使新数据目录保持空书架。示例仅在初始化时导入一次。

## Agent 运行方式

查看[模块依赖和问答流程](docs/AGENT_ARCHITECTURE.md)、[能力与验证进度](docs/FEATURE_MATRIX.md)和[评测复现说明](docs/EVALUATION.md)。

按 [#43](https://github.com/LTX010/readbook/issues/43) 的设计，直接提问和划选提问先检查书籍、进度版本和已读范围。本机模型就绪后，V2 使用 SGLang 拆解任务，自主选择原文检索、人物查询、关系查询或长期记忆。模型复核时可要求规划器修正对原问题的理解，也可沿可靠线索补查一次。服务端验证选择、原文和进度，再返回可回查的引文。

### 默认启动与回退

按上面的启动命令运行即可，无需设置环境变量。阅读器默认使用 `ENABLE_INFERENCE=1`，通过 `http://127.0.0.1:30000/v1` 探测已启动的本机 SGLang。若未指定 `MODEL_NAME`，使用服务返回的首个模型。启动脚本只启动阅读器。

访问[本机健康检查](http://127.0.0.1:8765/api/health) 查看 `agent_version` 和 `model_state`。`agent_version` 固定为 `v2`。模型状态为 `ready` 时使用模型问答。`connecting` 和 `unavailable` 期间使用本地规则，服务恢复后自动重新启用模型。

| 需要的行为 | 在启动前配置 |
| --- | --- |
| 关闭推理客户端，前台和后台均使用本地规则 | `ENABLE_INFERENCE=0` |
| 关闭本机模型的重复编号、重复方案重提交，默认开启 | `ENABLE_ANALYSIS_REPAIR=0` |
| 仅关闭原计划修正，保留补查与核验反馈 | `ENABLE_PLAN_REVISION=0` |
| 关闭核验反馈、缺口说明及依赖反馈的计划修正 | `ENABLE_REPLAN_FEEDBACK=0` |
| V2 允许一次本机漏选重选，默认关闭 | `ENABLE_LOCAL_RESELECTION=1` |
| 关闭事件记忆，或关闭空结果重试与复核补查 | `ENABLE_EVENT_MEMORY=0` 或 `ENABLE_REVIEW_SEARCH=0` |
| 连接其他本机端口或指定模型 | 设置 `SGLANG_BASE_URL` 或 `MODEL_NAME` |

已有环境变量优先于默认值。修改后重启阅读器生效。首次使用本版本前，停写并备份书库或使用 SQLite 在线备份。首次打开会迁移到数据库版本 3，已完成的关系抽取保留，事件索引在后台补建。详见[迁移与回退](docs/AGENT_ARCHITECTURE.md#兼容与回滚)。

### 运行边界

- [运行器](backend/reading_agent/runtime/orchestrator.py) 在本机问答中为模型排队、规划、分析、反思和补查共用 12 秒。请求期间进度变化会终止问答。明确拒答、冲突或校验不完整时显示依据不足。
- [工具规划](backend/reading_agent/runtime/planner.py) 由模型决定查询起点、工具和追查对象。直接提问可以不指定人名，划选时以读者选中的实际位置为准。服务端校验读点、原文来源和工具权限。首次和上次提及还会核对原词的真实位置。
- [模型原文检索](backend/reading_agent/tools/search.py) 保留原问题检索，允许模型在同一动作中补充最多 3 个短词。例如问“交给谁”时，还能查“托付”“递给”。没有选区也能按物品、地点或动作查找。需要换人追查时，必须从已返回的原句定位这个人。首轮没找到原文时可以换词一次，与分析重提交、计划修正、反思补查和本机重选共用一次修正机会。
- [模型分析与反思](backend/reading_agent/runtime/reflection.py) 负责判断原句是否回答了每一问，核对同名、时间、归属和冲突。本机模型提交的已知编号或等价方案重复时，可用原候选重新分析。已有原句却因计划理解有误而无法选证时，模型可在同一批原句上修正目标。缺证时可以请求补查。两种情况都需要重新分析并明确选证。服务端验证编号、整组选择、来源与读点，按原文生成引文。模型可能选错真实存在的句子，请通过出处核对。
- [离线证据筛选](backend/reading_agent/evidence/checks/support.py) 用于规则问答和服务故障后的独立规则会话。模型明确拒答、出现越权或伪造引用时直接停止。
- [多段取证](backend/reading_agent/evidence/checks/joins.py) 支持部分需要联合核对的问法，如转交同一件物品、核对报价与出价人、沿别名查找后续行动。规则路径检查各段是否能连成完整证据。见[离线推理复评](eval/doupo/agent.md)。
- [时间对照](backend/reading_agent/evidence/checks/comparison.py) 支持部分明确点出两份来源的问法。例如选中“列车”后问“车票和时刻表上列车到站时间一致吗？”。助手按事件查找两方记录，必要时沿已有引文补查一次，再展示原句供读者核对。
- [多步查找](backend/reading_agent/runtime/state.py) 只在当前问题内保存证据与工具结果。每个模型会话合计最多执行 4 次查找，证据表最多 8 段、合计 2200 字符，最终引用最多 3 段。离线策略支持从明确关系追查对方的首次或上次提及、部分对白或另一条关系。遇到没有后续证据的分支会在预算内换人继续查找。
- [BM25 全文检索](backend/bm25.py) 检索全部已读章节，结合问题关键词、同章对白和独立记录排序。索引仅驻留内存，进度前进时按需补扫，回退时按缩短的已读范围重建。规则问答和模型共用已读索引，无需额外安装依赖。
- [文本工具](backend/text.py) 负责码点切片、检索和取证。[规则](backend/reading_agent/memory/extract.py) 提取有限的显式交付、帮助、同行和自称关系。对同名、隐含关系、复杂指代、长引语和多义问题可能漏检或误判，请核对原句。
- [后台任务](backend/jobs.py) 按已读块处理，回退后按原文范围和使用过的最远输入位置过滤。[存储](backend/storage.py) 负责进度版本、队列恢复与删除联动。
- [接口](backend/main.py) 提供 `/api/books` 和 `/api/health`。模型选证通过后返回 `engine=model` 和 `EVIDENCE`。本地规则找到原句时返回 `engine=rules` 和 `RAW_ONLY`。依据不足时返回 `INSUFFICIENT`。没有自动剧情摘要或自由对话。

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

本机模型验收可用 `uv run --frozen python scripts/eval_agent.py --engine sglang --suite seed` 复现 #43 的跨章与回退场景，换成 `--suite station` 可运行新故事。脚本会独立报告模型和规则降级，当前实测限制见[评测记录](docs/EVALUATION.md)。

`eval_semantic.py` 支持 `--direct` 省略选区和 `--diagnose-evidence` 另存逐题脱敏诊断。默认运行 [V1 的 45 道题](eval/semantic/README.md)，使用 `--suite v2` 运行 [V2 的 150 道独立评测题](eval/semantic_v2/README.md)。本地规则的逐题结果分别写入 `.cache/semantic-rules.json` 和 `.cache/semantic-v2-rules.json`。可加 `--strict` 在出现错题时返回非零退出码。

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
