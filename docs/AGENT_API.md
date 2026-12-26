# 从本机程序调用阅读 Agent

启动阅读器后，向 `http://127.0.0.1:8765/api/agent/ask` 发送 JSON 格式的 POST 请求。服务和阅读器共用本机书架与阅读进度。接口没有用户认证，请仅监听回环地址。字段定义可从 [OpenAPI](http://127.0.0.1:8765/openapi.json) 导入开发工具。

## 试一次完整问答

在阅读器里打开样书《雾港来信》，确认第一章已读。然后在项目虚拟环境中运行以下示例。它只读书架和已读引文，不修改进度。

```python
import httpx

with httpx.Client(base_url="http://127.0.0.1:8765/api/", timeout=20, trust_env=False) as client:
    books = client.get("books").raise_for_status().json()
    book = next(b for b in books if b["filename"] == "雾港来信.txt")
    response = client.post("agent/ask", json={
        "book_id": book["id"],
        "revision": book["revision"],
        "term": "陆桥",
        "question": "陆桥把信交给谁？",
    })
    response.raise_for_status()
    result = response.json()
    print(result["status"], result["selection"])
    for item in result["items"]:
        print(item["kind"], item["start"], item["end"], item["text"])
```

默认规则模式下，示例会返回 `RAW_ONLY` 和包含交信动作的原句。对自己的书，可先用 `GET /api/books` 查看各书的 `id`、`filename`、`revision` 和 `cursor`。若 `cursor` 为 0，需要先在阅读器里确认已读范围。

## 请求

必填字段为 `book_id`、`revision`、`question` 以及下表中的一项。问题最多 200 个字符，不能全是空白。服务端只接受当前进度版本，不能通过请求指定 `cursor`、模型或自定义工具。

| 定位方式 | 示例 | 适用情形 |
|---|---|---|
| 关键词 | `"term": "陆桥"` | 自动定位到已读正文中最后一次完全匹配。问“上一次”时从该位置往前查 |
| 精确选区 | `"selection": {"start": 0, "end": 2}` | 指定某次出现，适合同名人物或从阅读器划词提问 |

关键词和选区对应的原文均限 1 至 24 个字符，不能含空白。所有位置从 0 开始，按去掉 UTF-8 BOM、换行规范为 LF 的正文计算 Unicode 码点。区间左闭右开。JavaScript 可用 `Array.from(text)` 计算码点。选区的末端不能超过 `cursor`。

## 处理返回结果

- HTTP 200 时，`selection` 给出实际提问位置。`book_id`、`revision`、`cursor` 标明本次授权范围。客户端切书或修改进度后应丢弃旧结果。
- `status` 为 `RAW_ONLY` 时返回本地规则找到的原文，为 `EVIDENCE` 时返回模型选择并经服务端校验的原文。若为 `INSUFFICIENT`，显示“已读内容依据不足”，此时 `items` 为空。未来剧情问题也会拒答。
- `items` 最多三项。每项包含 `start`、`end`、`text` 和语气 `kind`。语气包括一般引文 `QUOTE`、自述 `SELF_REPORT`、转述 `REPORTED` 和猜测 `GUESS`。需要上下文时，用同一版本请求 `GET /api/books/{book_id}/source?revision=…&start=…&end=…`。
- `engine` 是 `rules` 或 `model`，`intent` 表示问题类型，`tools` 是调用记录。`steps` 中的 `source` 和 `ids` 只用于本次查找的步骤关联。模型执行失败后，`fallback` 记录回退原因，成功时为 `null`。

| HTTP 状态 | 错误 | 建议处理 |
|---|---|---|
| 404 | `BOOK_NOT_FOUND` | 刷新书架 |
| 404 | `TERM_NOT_FOUND` | 关键词在已读范围内未找到，检查拼写或改用选区。不会提示后文是否出现 |
| 409 | `SCOPE_CHANGED` | 请求开始前或执行期间进度已变化。清空旧结果，重新获取版本并让读者确认后再问 |
| 422 | `INVALID_RANGE` 或 FastAPI 的 `detail` | 检查必填字段、类型、选区边界以及两种定位方式是否互斥 |
| 503 | `STORAGE_UNAVAILABLE` | 检查本地数据库是否可用 |

业务错误使用 JSON 的 `code` 字段。原有的 `POST /api/books/{book_id}/ask` 保持按选区提问的请求与响应格式。
