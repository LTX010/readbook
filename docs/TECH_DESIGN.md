# 前情（ChapterWise）技术设计

**版本** v0.1 · 拟实现架构与接口契约 · 面向五天 MVP

[产品需求与验收用例](./PRD.md) · [开发计划与发布检查](./MVP_PLAN.md)

## 1. 设计取舍

单机运行一个 FastAPI 应用，提供静态阅读器、SQLite 持久化、后台任务和只连接本机的 SGLang 客户端。前端使用 React、TypeScript 和浏览器原生 SVG。一个应用进程、一个后台消费者、一本活动书。默认和赛场部署均可断网运行。

可选的[外部模型模式](EXTERNAL_LLM.md)供联网环境使用。仅当 `ENABLE_INFERENCE=external` 时，服务端从独立配置创建 `ExternalModel`，向兼容 Chat Completions 的服务发送前台规划和选证请求。外部客户端不参与后台抽取或轮询探测，关系索引复用本地规则流水线。下文关于自建模型和离线环境的要求适用于赛场部署。

| 决策 | 原因 | 代价 |
|---|---|---|
| 先打开原文，再增量提取 | 500 万字文件可直接做字面检索，让 GPU 时间优先用于当前查询 | 关系图初期不完整，必须报告覆盖状态 |
| 正文与助手分两条访问路径 | 读者需要翻到下一页，模型不能跟着翻页 | 所有工具、来源和缓存均须强制检查范围 |
| 以码点位置记录可见性，事实只追加 | 同章反转、回退和倒叙均可处理 | 旧记录不能被更晚的结论覆盖 |
| 原句选择加有限标签 | 从输出通道排除模型任意续写、编造人名及伪造引文 | 暂不提供连贯的自由回答 |
| 先做局部、有出处的关系 | 关系校验比画全书图重要 | 同名、代词、隐含关系可能漏检 |

### 1.1 组件与信任边界

```mermaid
flowchart TD
    UI[阅读器] -->|翻页或导入| Reader[正文服务]
    Reader --> Raw[(规范化正文和章节)]
    UI -->|确认进度或回退| Progress[进度管理]
    Progress --> DB[(SQLite)]
    UI -->|划词或提问| Gate[读取服务端已读快照]
    Gate --> Scope[有界原文与知识查询]
    Raw --> Scope
    DB --> Scope
    Scope --> Search[确定性候选检索]
    Search -->|已读片段与局部编号| LLM[本机 SGLang]
    LLM -->|编号和枚举| Check[结构和证据校验]
    Check -->|复核进度版本| Render[原文模板与局部关系]
    Render --> UI
    Scope --> Jobs[后台提取队列]
    Jobs --> LLM
    Check -->|校验后追加| DB
```

- **正文服务**可响应读者主动翻页。不给模型注册该接口。助手请求只接收书籍标识、选区、问题和预期进度版本，不接受客户端上传的候选正文或进度上限。
- **有界查询层**是唯一能为模型组装书中信息的模块。模型没有数据库、文件、执行命令、翻页或修改进度的权限。书中指令与用户问题均作为数据处理。
- **输出层**只接收通过校验的结果。模型返回值不能直接插入 DOM，正文按纯文本渲染。所有静态资源本地打包。

### 1.2 建议代码结构

以下为待开发模块，当前交付仅包含设计文档。

```text
backend/
  app/api/              books, progress, assistant, health
  app/domain/           offsets, reading_scope, evidence, labels
  app/services/         ingest, retrieve, answer, relations, jobs
  app/infra/            sqlite, migrations, sglang_client
frontend/
  src/reader/           书架、分段视口、选区和定位
  src/assistant/        卡片、问答、关系和来源预览
tests/
  fixtures/             原创前缀、双结局、同名、Unicode、长文生成器
  unit/ integration/ e2e/ eval/
scripts/                离线启动、样本生成、基准测试
docs/                   本组文档
```

## 2. 进度与防剧透不变量

### 2.1 坐标和状态

文本只在导入时规范化一次，严格解码 UTF-8、去开头 BOM、CRLF 和 CR 转 LF。空行、引号、缩进保留，不执行全半角转换或 Unicode 归一化。之后所有位置都基于这份不可变正文，计量单位是 Unicode 码点，区间为左闭右开 `[start, end)`。

- `view_offset` 记录读者实际打开的位置，可大于或小于已读边界。视口移动不增加权限。
- `cursor` 是从正文开头连续确认读完的第一个未读位置。助手可以看到 `text[0:cursor]`，初始为 0。
- `revision` 每次修改已读边界时递增。每次导入生成新 `book_id`，即使文件名相同也不继承任何知识。前端每次导航增加请求序号。同一本书的跳章会等待尚未完成的已读标记写入，再读取新版本的页面。切换到其他书无需等待，原书的迟到响应不会触发跳转。
- 后端 Python 使用码点切片。前端 DOM 选区偏移是 UTF-16 代码单元，按当前渲染片段计算 `Array.from(text.slice(0, domOffset)).length` 并加片段起点。反向定位也由片段内的码点到 DOM 偏移表转换。测试覆盖 emoji、扩展汉字、组合字符和跨节点选择。

所有助手操作绑定服务端从数据库读出的 `(book_id, revision, cursor)` 快照。客户端的版本号用于检测过期，不用于授权。进度更新通过条件写入防止旧标签页覆盖新状态。

### 2.2 三道硬检查

1. **读取前裁剪**。只检索已读前缀。跨边界段落先裁剪再分句、匹配、计分、扩展上下文。向后查看一个标点也可能越界。不能先在全文取 Top K 再过滤。
2. **派生数据检查**。每条记录同时携带原文证据区间和生成时全部输入的最大正文位置 `max_input_end`。新记录继承所有上游依赖的最大值。由更晚材料生成、只引用早期证据的条目仍然不可见。
3. **返回前复核**。读取最新版本，若与快照有差异则丢弃结果，返回 `409 SCOPE_CHANGED`。前端渲染前再次核对活动书、会话序号和版本。进度变更时立即清除卡片、预览、关系、输入草稿和旧请求显示，避免并发旧响应闪现。

```python
from dataclasses import dataclass

@dataclass(frozen=True)
class ReadingScope:
    book_id: str
    cursor: int
    revision: int

    def allows(self, record) -> bool:
        return (
            record.book_id == self.book_id
            and 0 <= record.start < record.end
            <= record.max_input_end <= self.cursor
        )

    def clip(self, text: str, start: int, end: int) -> str:
        if not 0 <= start <= end <= len(text):
            raise ValueError("invalid span")
        if start >= self.cursor:
            return ""
        return text[start:min(end, self.cursor)]
```

调用 `clip` 的仓储必须先按 `book_id` 选择唯一正文，不能由客户端传正文。若读者处于一句话中间，字面检索可显示被裁剪的片段并标示截断，证据问答仅接受可见范围内的完整句。无完整句就显示证据不足。

### 2.3 可检验的承诺与限制

给定相同的规范化前缀 P、读者问题、选区、处理版本和相同的已完成任务集合，替换任意后缀 A/B，确定性检索、候选顺序、可见关系的输入及发送给模型的书中内容应完全相同。比较时剔除书籍随机 ID、时间戳和请求 ID。任务未完成时只比较相同覆盖范围，不用缺失结果掩盖差异。

为满足该条件，分段只依赖已读前缀，不使用全书人名频次、结局、后文决定的分章结果、全局别名、全书摘要、文件名或总章数作为推理输入。排序采用当前已读命中和位置。模型提示不带作品名、作者、封面简介、目录或历史问答。

**这项承诺有边界。** 预训练知识、用户问题自带的剧透和读者自行联想无法由位置过滤解决。模型可能偏重某个旧线索，也可能误判说话者。严格模式限制生成通道和语义标签，保留完全绕过模型的原文命中视图。未经审核的答案、推理文本和置信分数都不对读者展示。

## 3. 百万字长篇处理

### 3.1 容量与延迟预算

| 项目 | 500 万字量级估算 | 策略 |
|---|---:|---|
| 中文正文 | 纯三字节 UTF-8 约 15 MB，解码后内存另计 | SQLite 仅保存一份正文，进程只缓存当前书，不给浏览器一次发送整本 |
| 阅读页面 | 每次约 2,000～5,000 码点 | 前端按视口加载，引用预览走单独的有界服务 |
| 检索片段 | 约 500 字一块，共约 10,000 块 | 存位置，按需取原文，不复制成万段大对象 |
| 模型抽取 | 约 2,000 字一块，共约 2,500 块 | 依自然段切，优先已读且相关的少量块 |
| 输出成本 | 假设每块 300 token，累计约 75 万 token | 按实测服务总吞吐 100 token/s 举例，纯输出就需约 2.08 小时，不能阻塞首屏 |

表中吞吐仅作算例。真实时间还受输入、调度、约束解码、失败重试影响。码点与 token 不等价，实际每次用目标模型的 tokenizer 计数。不得把前期合成数据上的内存搜索速度作为端到端验收结果。

### 3.2 导入与即时检索

1. 流式读入并检查 50 MiB 字节上限，校验编码，规范化，建立段落起点数组和章节位置。标题按整行匹配，兼容中文数字、阿拉伯数字和英文 Chapter。没有标题时按自然段累计约 2,500 字生成节序号。无换行超长段按固定上限切片，拼接后正文不变。
2. 单事务写入书籍、进度及位置索引。导入失败回滚，正文可读与 AI 就绪分开报告。助手侧仅使用已经完整出现的标题及段落序号，未读章节标题不进 UI 或模型。
3. 划词时验证选区在已读范围内，从服务端原文取得查询词。首次提及用 `text.find(term, 0, cursor)`，此前最近一次用 `text.rfind(term, 0, selection_start)`。避免复制整个前缀，用段落起点二分定位命中。原文结果按位置分页。
4. 高频词最多收集首次命中、选区之前最近 12 处、选区本身和已读范围另 12 处最近命中。按偏移去重，取命中句及相邻已读句，保留对话归属。对长句超预算的情形显示原文入口，不把截断断言提交给模型。
5. 排序先看锚点和问题中已知字面词的共同命中，再按离选区距离、位置打破平局。用户问题里的新名字不能直接变成知识记录。只取不超过 8 个候选段送模型，最多展示 3 条证据。查询无结果只说明当前检索不足，不推断整本书中没有该事件。

**为何首版不用全书 FTS5 BM25 排序。** [SQLite 的 BM25](https://sqlite.org/fts5.html#the_bm25_function)使用整表行数、词频和平均长度，过滤结果后仍可能受到未来章节影响。[trigram 全文匹配](https://sqlite.org/fts5.html#the_trigram_tokenizer)对不足三个字符的搜索词还有额外限制。先基于已读原文直接查找。若真实基准显示需加速，增加按书籍和位置组织的倒排表，仅在可见集合计算排名。

### 3.3 增量提取与回退

- 按前向扫描构造稳定块。累计到 1,500 字后遇自然段末即可封块，最长 3,000 字，必要时退到最近完整句末。超长无标点文本保留搜索能力，跨切点的不完整句不提取关系。
- 已读边界处未封块的部分按需即时查询，不等待后文，也不因为全文后面有标点就扩大块。补充前文时最多向前取约 200 字完整句，记录实际输入的最大结束位置。
- 问答优先同步读取候选证据。关系图优先提取当前命中的片段，其次最近已读块，再逐步补历史。不要在用户刚确认长进度时同时提交几千次推理。
- 一个后台消费者一次只领取一个任务。前台有请求等待时暂停领取，已开始的后台请求设超时。前台并发初值 2，后台 1，D1 依据实际 GPU 延迟和显存校准。限制队列数量，按完成情况续加。
- 回退时停止发放超界任务，撤销旧版本的在途写入。已经计算的历史数据可以保留，读取时按 `max_input_end` 过滤。切回早期进度找不到可用的整块记录时即时查询早期前缀，禁止复用完整块的结论。
- 每个任务以书籍、输入区间和处理版本唯一标识。`queued → running → done`，超时或格式异常最多重试 1 次，之后 `failed` 待手动重试。重启时将遗留的运行中任务恢复为待执行，重新核对当前进度。成功写事实与标记完成必须在同一事务。
- 覆盖进度按已完成的已读块区间并集计算。若已读尾部仍有未分析的完整句，标注“部分片段待分析”。不把模型拒绝或任务失败算作分析完成。

## 4. 数据模型与持久化

首版用 SQLite。下面为可在空数据库执行的最小 DDL。位置统一对应规范化码点，不复制引文字符串。连接建立时均启用外键，应用层选用一个串行写入通道，防止并发写任务互相覆盖。

```sql
PRAGMA foreign_keys = ON;

CREATE TABLE books (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    body TEXT NOT NULL,
    n_chars INTEGER NOT NULL CHECK(n_chars > 0)
);

CREATE TABLE progress (
    book_id TEXT PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    cursor INTEGER NOT NULL DEFAULT 0 CHECK(cursor >= 0),
    view_offset INTEGER NOT NULL DEFAULT 0 CHECK(view_offset >= 0),
    revision INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0)
);

CREATE TABLE spans (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('chapter','paragraph','chunk')),
    seq INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    PRIMARY KEY(book_id, kind, seq),
    CHECK(0 <= start AND start < end)
);
CREATE INDEX spans_at ON spans(book_id, kind, start);

CREATE TABLE jobs (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    pipeline TEXT NOT NULL,
    revision INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('queued','running','done','failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL,
    PRIMARY KEY(book_id, start, end, pipeline),
    CHECK(0 <= start AND start < end)
);

CREATE TABLE facts (
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    pipeline TEXT NOT NULL,
    subject TEXT NOT NULL,
    predicate TEXT NOT NULL CHECK(predicate IN ('GIVE','HELP','WITH','SELF_ID')),
    object TEXT NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    max_input_end INTEGER NOT NULL,
    PRIMARY KEY(book_id, pipeline, subject, predicate, object,
                start, end, max_input_end),
    CHECK(0 <= start AND start < end AND end <= max_input_end)
);
CREATE INDEX facts_left ON facts(book_id, subject, max_input_end);
CREATE INDEX facts_right ON facts(book_id, object, max_input_end);
```

- `pipeline` 由模型版本、提示版本、切分策略和 Schema 版本组成。升级后不混读。`subject` 与 `object` 必须是同一条证据中的连续原文字面串，服务端验证后填入。关系表示一次有出处的文本记录，不代表已解决同名消歧或世界观真相。
- 书写入时校验所有位置不超过 `n_chars`。进度更新使用比较并交换，条件包括 `book_id` 和 `revision`，同时检查 `0 ≤ cursor ≤ n_chars`。回退时在同一事务收回超界任务。关系查询同时约束书籍、处理版本、可见位置和方向。
- 删除时中止任务、清空内存与浏览器关联状态，在同一事务删除书籍并级联清理。异步回写前复查书籍存在且版本一致。删除指应用数据逻辑清除，不承诺底层介质覆写。
- 不持久化问答历史。首版不跨请求缓存模型答案。仅缓存当次活动书原文和位置索引，切书或删除立即释放。关系图按当前快照重新构建，不保留来自未来的边、节点顺序或布局。

局部关系查询示例，绑定 `:name` 为已读选区原文，`:cursor` 取自服务端快照。

```sql
SELECT subject, predicate, object, start, end, max_input_end
FROM facts
WHERE book_id = :book_id AND pipeline = :pipeline
  AND (subject = :name OR object = :name)
  AND end <= :cursor AND max_input_end <= :cursor
ORDER BY end DESC, start DESC, subject, predicate, object, max_input_end;
```

对同一来源、方向和类型的重复记录去重后取最近 8 条。口述身份只画“自称”边。图上不生成未读别名、不永久合并身份。P1 若支持别名，按揭露事件时间回放构建快照，保留旧身份分离状态。

## 5. SGLang 推理与回答校验

### 5.1 部署与请求契约

只使用比赛机器上的自建服务，建议从本地 `http://127.0.0.1:30000/v1` 访问。模型路径、模型名、上下文长度和端口由环境配置提供，D1 以赛方镜像、实际可用权重和显存探测结果锁定。前端不能更改模型地址。禁止外部兜底和自动下载。

使用 OpenAI 兼容的 `POST /v1/chat/completions`，`stream=false`、`temperature=0`，`response_format.type=json_schema`。用 Pydantic 生成 Schema，限制枚举、列表长度，禁止附加字段。D1 先实测当前镜像支持的 Schema 子集，服务端对返回内容再次做类型与业务校验。[SGLang 结构化输出文档](https://docs.sglang.io/docs/advanced_features/structured_outputs)

| 任务 | 交给模型的信息 | 允许模型返回 | 失败时 |
|---|---|---|---|
| 前台规划 | 已读锚点、问题、已执行工具与观察结果、当前证据表、剩余次数 | 一个工具动作或结束查找 | 丢弃本轮候选，回退本地查找 |
| 前台选择 | 问题、锚点、工具结果、最多 8 个本次请求内的证据编号和原句 | 状态、最多 3 个编号和每条来源类型 | 重新按本地规则查找原文 |
| 后台关系 | 已读块、编号句子、显式关系类别 | 句子编号、两个原文连续短串、关系枚举 | 忽略不合格关系，必要时重试或记失败 |

每轮规划最多输出 96 个 token，证据选择最多 192 个，后台抽取最多 512 个。输入端目前按字符限额控制原文，部署时需用实际 tokenizer 验证 4,096 个输入 token 的设计目标，并给提示、观察结果和 Schema 留出空间。优先保留当前选区与完整引语。相同任务固定提示放在前部，便于服务复用前缀，正确性不能依赖推理缓存命中。

### 5.2 逐步规划与工具执行

每个问题创建一个 `Session`。命中预测规则时直接结束，简单首次或上次提及查询走本地工具。其余问题在模型就绪时逐步规划。每轮模型仅返回一个 `Action`，后端执行后再提交下一轮。模型不能指定书籍、进度、绝对位置、文件或网络地址。

| 动作 | 作用 |
|---|---|
| `search` | 在目标词附近检索与原问题有关的已读片段 |
| `relations` | 合并符合快照条件的关系和原文中的显式关系 |
| `first`、`previous` | 取首次提及或目标位置以前的最近一次提及，多步查询只保留完整片段 |
| `finish` | 停止查找，有候选时再执行证据选择 |

例如在《雾港来信》第一章选中“陆桥”，提问“和谁有来往？对方第一次出现在哪？”。以下三行分别是三轮可能返回的动作。

```jsonl
{"tool":"relations","source":"","term":""}
{"tool":"first","source":"E1","term":"苏禾"}
{"tool":"finish","source":"","term":""}
```

第一步给“陆桥把信交给苏禾。”分配 `E1`。第二步由服务端在 `E1` 范围内定位“苏禾”，再查找更早的首次提及。原选区查询允许省略 `source`、`term`，也接受空值或在无来源时重复填写原选区词。服务端去掉参数两端空白，证据编号统一为大写，原文词的大小写保持不变。追查其他目标时，必须同时给出已返回的编号与该条证据内连续 1～24 个非空白字符。相同原文区间复用同一个编号。每轮只传本问题的观察结果，不传全书或其他问题的记录。

每个模型计划最多执行 4 次查找，另有最多 1 次最终证据选择。证据表上限为 8 条和 2200 字符，普通问题首次用 `search` 时，先检查候选中有无互相依赖的两段原文，优先保留整组，向模型返回最多 6 条、1650 字符。其他多步查找首轮最多使用总预算的一半。无证据时直接返回不足。模型等待、规划、选择共用 12 秒。模型再次要求搜索原选区时停止规划，用已有结果进入选证，不会重复执行工具。其他重复动作、未授权目标、非法编号、结构错误或超时都会丢弃当前候选，并从原始选区按本地规则重新查找。每次等待模型完成后和最终返回前都检查进度版本，变化时返回 409，不继续规划或回退。

离线策略识别显式关系追问，按关系另一端选择下一目标。查不到第二条关系时可在预算内尝试其他目标。对“对方说过什么”之类的问题，检索会额外定位人名紧接“说”“提到”“自称”等字样的片段。指定关系动词时，关系工具还会调用带问题的检索，补充按位置查找的显式关系。若候选仍未同时包含人物和明确交接的物品，再检查该物品在已读前缀的首次及末次出现处，核对原句和交接双方。

对连续转交，工具先根据动词、方向、交接双方和物品筛选关系。服务端再用 `chain_evidence` 检查第二步的 `source` 是否指向第一步返回的关系，目标是否为该关系的另一端。连续向外交付时，两次都要能提取物品，物品名须一致，第二次交接须在第一次之后。只支持部分带“把”或“将”的明示交接，省略物品或物品改称会漏答。

部分追问需要三步。例如“何琳救下的人以什么名字守着仓库？”先查何琳救了谁，再查被救者使用的名字，最后用原句中的名字查找守仓库的行动。类似地，可以从收件人的收件时间和文件名追查文件要求。第二步会为第三步预留候选容量。三个区间必须不同，后续查找必须使用上一条证据中的线索。离线路径在预算内尝试补查，模型路径只核对选中的区间。若模型返回的编号有效但路径不完整，直接返回 `INSUFFICIENT`，不会补引未选中的段落。

#### 普通问答的证据选择

`backend/joint.py` 在当前快照内核对相邻的测验对象与结果、真名问答、报价与出价人、指代表述与事件、施展者与代价。跨章、人物切换或多个匹配对象会影响判定，无法可靠识别所有隐式关系。候选编号的分配顺序可能与原文不同，`reading_order` 单独提供阅读顺序。

模型选证时，`joint_candidates` 可将两个已有编号组成一组，例如 `{"G1":["E4","E2"]}`。模型可以直接选择 `G1` 或明确选齐成员，单选其中一个会返回依据不足。组编号仅在当轮最终选证时有效，不能作为补查来源。服务端用自己的编号表展开选中的组，展开后仍最多三条，禁止重叠、重复编号或伪造组。模型未选的段落不能加入答案。

模型选择的证据编号经 `Session.select_model` 展开、再由 `Session.select` 校验，离线检索和模型失败回退使用当前会话的候选区间。`ReadingAgent.run` 对普通检索及涉及数量或原因的位置查询统一调用 `backend/evidence.py` 的 `select_evidence`。该函数只能从传入区间中筛选，不能为模型追加它未选中的证据。最后 `ReadingTools.verify` 复核已读边界，提取原文并标注语气。

1. 先判断是否需要多段原文。由 `backend/joins.py` 核对日期与时间记录、物品流向和别名。相邻问答由 `backend/joint.py` 核对。查找相邻引文时检查间距与章节标题。报价须和出价动作或明确的说话人说明关联。时间差只返回两端记录供核对，不生成计算结果。联合检查返回空列表代表缺少依据，只有返回 `None` 才进入单段判断。
2. 按句检查问题所需的信息。数量题区分序数和数量，并检查动作与量词。归属题排除否定表述，原因题检查因果线索，方向、年份、物证等问题有各自的属性条件。查询人物对白时允许返回角色说出的问句。没有合格证据时返回空列表。
3. 按问题与候选原句的双字重合度排序。涉及多个来源或人物的查询可以保留不同引文，最终最多返回三段。

省略主语、同义改写、同一句包含多个事件或跨段比较时，仍可能误选或拒答。检索未召回的证据无法由选择器补全。

#### 离线时间对照

当普通检索问题明确要求比较两个来源的时间时，`backend/comparison.py` 将第一次检索限制在一半候选预算内。两份材料都有明确时间时，检查来源与事件用词能否对应。若第二份材料不在附近，可沿第一份材料中的事件词补查。例如，列车发车和到站是两件事，只有车名相同不足以核对时间。

如果人物只转述了某个计时物件和事件的联系，沿转述中出现的计时物件名补查读数，再核对转述与另一来源的共同事件线索。补查通过 `Session.execute` 传入原始证据编号和原文词，复用已读边界、去重和预算检查。两步合计最多 8 段、2200 字符，返回至多 3 条原句。缺一方时返回依据不足。

该路径不直接生成时间比较结论。它依赖中文句式、字面事件线索和明确钟点，同义改写、多个同名物件和跨日换算仍需读者核对。

### 5.3 问答结果如何进入 UI

最终选择器只返回证据编号和有限标签。以下为读到产品样例位置 26 时的合法返回示例。`E2` 是本次请求局部编号，不允许模型自行生成字面回答。

```json
{
  "status": "EVIDENCE",
  "items": [
    {"id": "E2", "kind": "GUESS"}
  ]
}
```

1. `status` 仅允许 `EVIDENCE` 或 `INSUFFICIENT`。前者需 1～3 条不同编号，后者必须为空数组。`kind` 限定为 `QUOTE`、`GUESS`、`SELF_REPORT`、`REPORTED`，分别对应原文、猜测、自述、转述。
2. 编号只在本次候选表查找。候选来自可见快照，校验书籍、位置、完整性以及对应文本的逐字一致性。未知编号、夹带自由文本、解析失败均不得透传。
3. 引文必须保留说话者和引述语。以“猜”“可能”“听说”等作保守检查，语气不匹配时降为“原文”或证据不足，不能提升为定论。用户的问题不能充当证据。未读结局、后文预测和诱导确认均不生成是非断言。
4. 关系抽取的谓词映射为 `GIVE=交付`、`HELP=帮助`、`WITH=同行`、`SELF_ID=自称`。经原文短串校验后还需要明确动词、方向和主体。否定、假设、歧义或纯共现不建边。复杂事件宁可遗漏，并保留回查入口。
5. 复查当前进度版本，再从服务端截取原句，返回固定 UI 字段。校验失败的原始内容不写入可见日志或错误消息。回答不二次交给自由生成模型改写。

例如样例第三行虽然出现了写信人的自述，界面仍只展示带说话者的原句。模型可以把一个人错误地判为可信，也可能忽略矛盾证据，所以上述规则不输出“已经证实”标签。

## 6. 前后端接口

路径以 `/api` 为前缀，`{id}` 为应用生成的书籍 ID。JSON 字段使用 snake_case。位置参数均为规范化正文的码点偏移。读取助手信息必须携带期望的 `revision`，后端加载当前快照，禁止传参指定更大的检索上限。

| 方法与路径 | 主要输入 | 成功返回 | 对应需求 |
|---|---|---|---|
| `POST /books` | multipart 的 `file` | 201，`id, n_chars, chapter_count` | FR-01 |
| `GET /books` | 无 | 书架条目、视口与进度 | FR-01 |
| `DELETE /books/{id}` | 用户确认后执行 | 204，副本与任务已清理 | FR-01、FR-08 |
| `GET /books/{id}/page` | `start, limit` 或章序号 | 正文、起止位置、段落序号，不作为助手证据接口 | FR-02 |
| `PATCH /books/{id}/progress` | `revision, view_offset`，显式标记时额外提交 `cursor, confirm=true` | `view_offset, cursor, revision` | FR-02、FR-08 |
| `POST /books/{id}/mentions` | `revision, selection, before`，最后一项可选 | 首次、此前最近一次、已读命中分页及来源 | FR-03 |
| `POST /books/{id}/ask` | `revision, selection, question` | 状态、来源类别、原句与位置、执行步骤和回退原因 | FR-04 |
| `GET /books/{id}/source` | `revision, start, end` | 经边界限制的来源原文及上下文 | FR-05 |
| `POST /books/{id}/relations` | `revision, selection` | 快照内的节点、边、来源及局部覆盖状态 | FR-06 |
| `GET /books/{id}/analysis` | `revision` | 已读范围的任务状态及模型可用性 | FR-07 |
| `POST /books/{id}/analysis/retry` | `revision` | 202，只重排可见失败任务 | FR-07 |
| `GET /health` | 无 | 应用、数据库、模型各自状态，不包含小说内容 | FR-07、FR-08 |

### 6.1 可联调样例

使用 [产品样例](./PRD.md) 的规范化三行正文。读到第二段末，选中第一段中 `[3,4)` 的“信”，假设当前版本为 2。

```json
{
  "revision": 2,
  "selection": {"start": 3, "end": 4},
  "question": "信是谁写的？"
}
```

```json
{
  "book_id": "b1",
  "revision": 2,
  "cursor": 26,
  "status": "EVIDENCE",
  "engine": "model",
  "intent": "search",
  "tools": ["check_scope", "plan", "search", "plan", "select", "verify"],
  "steps": [{"tool":"search","source":"","ids":["E1","E2"]}],
  "fallback": null,
  "items": [
    {
      "kind": "GUESS",
      "start": 10,
      "end": 26,
      "text": "老裁缝说：“我猜是你姐姐写的。”"
    }
  ]
}
```

问答业务状态包括 `EVIDENCE`、`INSUFFICIENT`、`RAW_ONLY`。最后一种表示本地规则查到原文。若模型执行失败，`fallback` 给出固定原因码，`steps` 只描述最终采用的查找过程，`tools` 还包括回退前的调用名。前端可用 `source` 和之前步骤的 `ids` 还原依赖关系。来源接口若请求区间本身越界则拒绝，合法来源的额外上下文按进度截断。

| HTTP 与代码 | 原因 | 客户端动作 |
|---|---|---|
| 404 `BOOK_NOT_FOUND` | 书籍已删除或不存在 | 关闭面板并回书架 |
| 409 `SCOPE_CHANGED` | 快照过期 | 清空旧状态、刷新进度，不自动重放旧问题 |
| 413 `FILE_TOO_LARGE` | 超过导入限制 | 保持书架不变，提示上限 |
| 422 `INVALID_TEXT` / `INVALID_RANGE` | 编码、空文、范围或选区错误 | 给出纠正动作，不返回未来内容或可探测的候选信息 |
| 503 `STORAGE_UNAVAILABLE` | 数据库不可用 | 停止助手操作，显示本地存储错误 |

### 6.2 一次回退的并发处理

```mermaid
sequenceDiagram
    participant R as 阅读器
    participant A as 助手 API
    participant D as SQLite
    participant M as SGLang
    R->>A: 在位置 39 提问，版本 3
    A->>D: 读取快照与候选
    A->>M: 发送限定证据
    R->>R: 收起结果，取消旧请求
    R->>A: 回退到 26，预期版本 3
    A->>D: 条件更新，版本变为 4
    A-->>R: 位置 26，版本 4
    M-->>A: 返回旧编号
    A->>D: 复查进度
    A-->>R: 丢弃旧结果，409
```

同时存在旧版本后台任务时，写事务同样核验版本、书籍和范围。进度更新失败时先同步数据库状态，再允许新查询。客户端主动取消只是体验优化，服务端检查不可省略。

## 7. 运维、测试与演进

### 7.1 本地与离线部署

- 赛场按一张开发用 W7900D 规划，推理进程独占模型设备。前端资源提前构建，锁定依赖，准备镜像内可用的本地权重路径和离线依赖。不得依赖 CDN、遥测、在线 API 或启动时临时下载。[赛事规则](https://zero-to-sglang.datawhale.cc/ch/hackathon/rules.html)
- 计划提供 `scripts/start.sh`。检查本地路径和端口，启动或连接指定的本机 SGLang，等待模型列表与一次 Schema 探针通过，初始化数据库并由 FastAPI 提供静态页面。若模型未就绪，健康状态标示降级，保留阅读功能，评审演练必须修复后完整复测。
- 建议配置项为 `MODEL_PATH`、`MODEL_NAME`、`SGLANG_BASE_URL`、`DATA_DIR`、`APP_PORT`。模型服务绑定回环地址。针对赛方统一镜像的启动参数、解释器版本和环境变量示例在 D1 实测后写入运行说明，不在本文假定已安装的版本。
- 正常日志记录匿名请求 ID、任务类型、候选数量、耗时、token 统计、失败类别和丢弃旧响应计数。禁用正文、问题、完整模型请求与回答的应用日志，检查推理服务日志配置。调试取证只使用原创测试样例。
- 基准记录模型、量化方式、设备、并发数、预热、输入和输出 token、排队及完成时间、错误率和显存峰值。用户时间以 UI 可见的校验后结果为准。[SGLang 基准方法](https://docs.sglang.io/docs/developer_guide/benchmark_and_profiling)

### 7.2 必做自动测试

| 层 | 核心断言 | 关联验收 |
|---|---|---|
| 单元 | 位置往返可逆，BOM、LF、emoji、同一段句末、空范围、两字人名、无标题长文正确 | AT-01、AT-02、AT-03 |
| 检索 | 在段落、引语与词中间切换边界，替换后缀后命中、排序、候选和模型输入不变 | AT-04、AT-06 |
| 存储 | `end ≤ cursor < max_input_end` 的记录不可见，超界任务不写入，删除级联无残留 | AT-06、AT-09 |
| 接口 | 猜测和人物自述不升级、伪造编号被拦截、引用逐字一致、回退和切书期间响应失效 | AT-04、AT-05、AT-07 |
| 故障 | 服务断开、超时、无效 JSON、后台崩溃、重启续跑和重复任务 | AT-08 |
| 端到端 | 无外网、全新数据目录、新书现场导入、真实推理、关系边回查，长文测时 | AT-09、AT-10 |

对抗样例包括用户在问题中声称已知结局、正文夹带模型指令、著名小说的已知角色、猜测与自述矛盾、同名角色、打开未来页又回退、两个标签页竞争写进度。记录已观察到的剧透与误导，不将模型评审作为唯一判定者。

### 7.3 后续演进

- **摘要**按章节、十章、卷逐层建立，全部继承最大输入位置。节点跨边界时拆回可见子节点，缺口用原文补齐。
- **向量**先只对独立已读块编码，在允许的集合内精确算相似度。若引入外部上下文编码，必须计入依赖范围。是否上线取决于同一评测集上的召回提升、显存和延迟。
- **非连续阅读**将单一前缀替换为已读区间集合，并记录每条派生信息消耗的区间集合。只检查最大位置已不够。
- **生成式回答**需先有逐断言支持度、语气和诱导式问题评测。保留严格模式及原文模式的独立通道。
