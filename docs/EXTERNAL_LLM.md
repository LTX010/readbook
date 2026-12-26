# 通过 API 让阅读 Agent 调用外部大模型

外部服务需要支持 OpenAI 兼容的 `POST /chat/completions`、Bearer 鉴权和 `response_format={"type":"json_object"}`。服务商由你指定。模型负责决定下一步工具和选择引文，阅读器仍展示经服务端校验的原句。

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
2. 在样书《斗破苍穹（剧情导读）》中读到第一章末尾，待进度自动记录后，在“问前文”里问“萧炎的测验结果是什么？”。简单的首次、上次位置查询和未来剧情拦截可以直接在本机完成。
3. 查看回答下方的工具记录或 `POST /api/books/{id}/ask` 的返回。`engine=model` 且 `fallback=null` 表示模型完成了决策。证据不足时仍可能返回 `INSUFFICIENT`。
4. `fallback=unavailable` 时检查地址、密钥、模型权限、限流和 JSON 模式支持。遇到 `invalid_response` 时核对模型是否返回规范的 JSON 对象。`timeout` 表示超时，规划与选择合计限时 12 秒。失败时重新在本机查询，不会切换至其他服务商。配置缺失或格式无效时，应用在启动阶段报错。

## 发送内容与费用

外部模式可能发送用户问题、选中的词、已读候选原文、关系线索和本轮工具结果。每次问答最多四次规划和一次选证，同一段原文可能重复发送，费用按服务商计费规则计算。“原文”“关系”“问前文”三个入口中的提问都能发起多轮规划，即使没有选中文字。服务端先在已读范围内定位问题中的目标词。模型可以根据每轮返回的证据选择下一步工具，最后从候选中选证。每次规划和选证都可能产生 API 费用。普通查词、后台关系提取、索引、进度和书架仍在本机处理。回退进度会限制后续查询，无法撤回之前已经发送的数据。请只使用允许发送给相应服务商的内容。

在「形象」栏打开人物卡时，默认只在本机检索。点击「用外部模型整理」后，可能向服务商发送所查人名、已读候选原句和已核验的别名线索。每次最多一次补查规划和一次分栏选证。模型按栏返回原文编号，不能直接提交立绘提示词。「生成立绘」单独使用[图像服务配置](../README.md#可选图像服务)，复用已经核验的立绘依据，不会重复请求文字模型。

要恢复离线模式，将 `ENABLE_INFERENCE` 设为 `0` 并重启。设为 `1` 会使用原有的本机 SGLang 配置。外部服务只在显式选择 `external` 时启用。
