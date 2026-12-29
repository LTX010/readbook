# 通过 API 让阅读 Agent 调用外部大模型

外部服务需要支持 OpenAI 兼容的 `POST /chat/completions`、Bearer 鉴权和 `response_format={"type":"json_object"}`。服务商由你指定。外部模型与本机 SGLang 共用 V2 的问题理解、单步动作、证据分析和反思流程。每次请求的系统提示都附带当前阶段的 JSON Schema，服务端校验返回的 JSON 和引用原文。

## 方式一 · 配置文件

在项目根目录复制 [llm.example.toml](../llm.example.toml) 为 `llm.local.toml`。如果本地文件已存在，直接编辑它。三个值都必填。

```toml
base_url = "https://你的服务商域名/v1"
api_key = "替换为服务商提供的密钥"
model = "替换为服务商提供的模型 ID"
```

使用服务商给出的 API 根地址，包括必要的路径前缀。客户端会在末尾追加 `/chat/completions`。远程地址要求 HTTPS，回环地址可用 HTTP。地址不能含账号密码、查询参数或片段。密钥只填原始值，客户端会添加 `Bearer ` 前缀。

在项目根目录通过 PowerShell 启动。已构建最新前端时可跳过第一行。

```powershell
npm.cmd run build --prefix frontend
$env:ENABLE_INFERENCE = "external"
.\scripts\start.ps1
```

Linux 可运行 `ENABLE_INFERENCE=external sh scripts/start.sh`。修改配置后重启服务。仅创建文件不会启用外部推理。`llm.local.toml` 已加入 Git 忽略规则，仍应妥善保管其中的明文密钥。

## 方式二 · 进程环境变量

也可通过部署环境注入 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`。只要其中一个已设置，就必须同时提供全部三个，防止本地文件的密钥被发给另一个环境指定的地址。若要切回文件配置，请先清除三个环境变量。

```powershell
$env:ENABLE_INFERENCE = "external"
$env:LLM_BASE_URL = "https://你的服务商域名/v1"
$env:LLM_MODEL = "替换为模型 ID"
$env:LLM_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "API Key" -AsSecureString)).Password
.\scripts\start.ps1
```

## 验证和排查

1. 打开 [健康检查](http://127.0.0.1:8765/api/health)。`external: true` 表示已加载配置。启动时不会发起付费试问，也不依赖 `GET /models`。健康检查不能验证额度、鉴权或模型权限。
2. 在样书《雾港来信》中读到第一章末尾，待进度自动记录后，选中“陆桥”，在“问前文”里问“陆桥把信交给谁？”。首次、上次提及也可能触发模型调用。明确询问后文的请求在本机拦截。
3. 查看回答下方的工具记录或 `POST /api/books/{id}/ask` 的返回。`engine=model` 且 `fallback=null` 表示模型完成了决策。证据不足时仍可能返回 `INSUFFICIENT`。
4. `fallback=unavailable` 时检查地址、密钥、模型权限、限流和 JSON 模式支持。遇到 `invalid_response` 时核对模型是否返回规范的 JSON 对象。`timeout` 表示超时，排队、理解、动作、分析、反思和补查合计限时 12 秒。传输、超时或普通格式错误时最多重新在本机查询一次。越权动作、伪造编号和明确拒答均直接停止。不会切换至其他服务商。配置缺失或格式无效时，应用在启动阶段报错。

## 发送内容与费用

“原文”“关系”“问前文”中的直接提问和划选提问都可能向服务商发送问题、选中的词、已读候选原文、关系线索和本轮工具结果。后续规划请求还可能带上该服务商在本轮生成的检索短词。补查或修正计划时，核验条件、原计划和外部模型生成的待核实事项也可传回同一服务商，供本轮规划和复核使用。短词与待核实文本均不进入公开响应或评测诊断。请只使用允许发送给该服务商的内容。回退进度会限制后续查询，无法撤回之前已经发送的数据。

**一次问答最多发起 9 次外部请求。** 理解问题 1 次，初次查找最多请求 3 个动作，分析和反思各 1 次。模型可在查找动作中直接给出检索短词。改写空结果查询、补查和修正计划共用 1 次额外请求。计划更新、找到新原句或新增有效位置证明时，可再次分析和反思。流程可能提前停止。同一段原文可能重复发送，每次调用均可能产生费用，具体按服务商规则计算。

普通查词、后台关系提取、索引、进度和书架仍在本机处理。人物卡需单独授权才能使用外部文字模型。外部模型不参与分析重提交或漏选重选。即使两个本机开关都开启，外部调用上限也保持不变。

要恢复默认的本机 SGLang 模式，取消 `ENABLE_INFERENCE` 的设置或设为 `1` 并重启。设为 `0` 可完全关闭推理客户端。外部服务只在显式选择 `external` 时启用。
