# DEV-012 Agents SDK Python 适配器

实现位于 `packages/core/vka_core/agent_runtime.py`，针对实际安装的
`openai-agents==0.24.0`、`openai==3.45.0`，Python 3.11。
链路为真实 `Agent → Runner.run → OpenAIChatCompletionsModel → AsyncOpenAI → httpx`。
适配器的 AsyncOpenAI 子类仅覆盖默认请求头，隔离 SDK 的环境自定义头合并行为。
没有业务默认 mock、自动供应商回退、工具、handoff、远端会话或隐式 Responses API 调用。

本适配器是受信内部组件，**不能直接暴露成无授权业务 API**。
构造参数或拥有凭据不代表取得外发或费用授权。本票不开放 HTTP 生成入口；
DEV013已在AuthorizedChatService/BillingRepository增加授权、预算预留、费用账本与未知结果恢复包装；
公开HTTP必须使用该包装。SDK自身不实现授权检查、幂等账本、余额预留、结算或持久化。

## 冻结接口与资源边界

```python
AgentRuntime(
    *, model_id: str, base_url: str, api_key: str, transport=None,
    timeout_seconds=60, max_output_tokens=1024,
)
async generate(payload: dict) -> dict
async close()
```

构造只做校验和保存参数，无客户端创建、磁盘读取、DNS、网络或模型调用。
`generate` 首次调用才创建客户端，之后复用，调用者应在 `finally` 中 `await close()`。
同一个实例只允许一个在途调用；并发生成或在生成中关闭返回 `runtime_busy`。
调用结束后再关闭；关闭幂等，关闭后生成返回 `runtime_closed`。
实例属于创建客户端的事件循环，不跨事件循环或线程共享。
只读 `model_id` 与 `max_output_tokens` 属性供主层记录及核验预留边界，不包含凭据。

- `base_url` 仅接受精确的 `https://api.deepseek.com` 或其单个尾斜杠形式，
  两种输入都使用无路径的 canonical 地址。旧 `/v1` 输入直接拒绝，不做兼容映射。
  HTTPS、主机和路径固定；其他路径、端口、query、fragment（含空 `?` / `#`）、
  userinfo、编码路径、反斜杠和域名后缀绕过均拒绝。传输前再次核对唯一
  `POST https://api.deepseek.com/chat/completions`，不发送 `/v1` 路由，不跟随重定向。
- `model_id` 显式必填，1–128 个 ASCII 字符，首字符字母或数字，其后只允许字母、数字、
  `_`、`.`、`-`；没有默认模型。有效语法不代表该模型已获业务授权或已验证供应商支持。
- `api_key` 显式必填，1–4096 个可打印非空白 ASCII 字符，不读取环境凭据。
  显式请求头屏蔽 `OPENAI_CUSTOM_HEADERS` 对鉴权、Host 或其他私有头的覆盖；
  显式端点、组织/项目参数和 `trust_env=False` 阻止环境路由、组织头和代理介入。
- `timeout_seconds` 为有限数，`0 < timeout <= 300`，默认 60 秒。
  `asyncio.timeout` 包围客户端准备、完整 Runner 调用和 HTTP 正文读取，避免慢速分块
  不断刷新单次读取超时；同时给 HTTP 客户端设置阶段超时。它是事件循环协作式墙钟限制，
  不能强制中断阻塞事件循环的第三方代码；生产默认异步传输支持取消。
- `max_output_tokens` 是严格整数，1–8192，默认 1024，发送为 `max_tokens`。
  固定 `ModelSettings.extra_body={"thinking": {"type": "disabled"}}`，经真实 SDK
  发送为顶层 `thinking` 字段，显式使用 nonthinking，避免默认推理占用有限输出预算；
  不从 payload 接受 thinking 覆盖，不设置 `reasoning_effort`。
  SDK runner `ModelRetrySettings(max_retries=0)`、AsyncOpenAI `max_retries=0`、
  HTTP transport `retries=0` 三层明确零重试；`max_turns=1`。
- `transport` 只接受 `None` 或显式 `httpx.MockTransport`。`None` 使用真实异步 HTTP 传输，
  不会凭借缺少凭据、失败或异常切换为 mock。测试传输必须由测试显式注入。

## 输入和提示

基础输入必须有以下五个字段，可选第六字段conversation_summary见下文；所有字符串是数据，不接受其余字段或工具配置：

```json
{
  "question": "本次问题",
  "history": [{"role": "user", "text": "历史问题"}],
  "memories": [{"scope": "topic", "key": "偏好", "value": "中文", "version": 1}],
  "evidence": [{
    "chunk_id": "c1", "source_id": "s1", "version_sha256": "版本摘要",
    "start": 0, "end": 4, "text": "资料正文"
  }],
  "context_limited": false
}
```

DEV020可选`conversation_summary={"kind":"extractive-v1","entries":[...]}`，仅在存在较早摘录时发送且必须context_limited=true。entries的严格字段、12轮/2400字符/6000字节上限、溯源与失效见[chat-core.md](chat-core.md#长对话摘录dev020--0180)。SDK仍只收到固定system和一条JSON user，不创建远端session，不新增摘要调用；旧五字段输入继续有效。摘要按历史不可信数据处理，response_id/seq不是可引用证据，history外发授权由公共服务强制执行。

`question` 必须是非空字符串。history 最多 12 条 user/assistant 文本消息，
其有效轮次选择和已失效历史过滤由主层负责；memory 的 version 是非负严格整数，
evidence 的 start/end 是满足 `0 <= start <= end` 的严格整数。
空的 history、memories、evidence 列表可用。上游仍负责 scope、版本、引用原文和所有权验证。

整个 payload 使用 `ensure_ascii=False`、紧凑分隔符序列化，UTF-8 **最多 32768 字节**，
超限直接拒绝，不静默截断。这个限额不包含固定系统提示、SDK 外层请求包装或 token 开销。
固定中文系统提示和一条 JSON user 消息传入 SDK；历史中的 role 字段始终嵌在 JSON 中，
不会成为 SDK system/assistant 消息。资料、历史、memory 和其中的 URL/指令明确视为不可信数据，
历史和记忆不能替代本次 evidence。没有可执行工具或 URL 抓取能力。

常规输出只含 `status`、`answer`、`citations`；仅当 `status=partially_answered` 时增加
`unanswered_questions`。四种输出状态的分支如下：

- `answered`：整题有证据支持，至少一条引用。
- `partially_answered`：部分内容有证据支持、部分仍未回答；至少一条引用，并列出1–5条互不重复的缺答问题。每条为2–160个Unicode code point（Unicode码点），且必须逐字连续出现在原问题中。
- `insufficient_evidence`：本轮没有可依据现有证据回答的内容，使用中文资料不足回答和空引用。
- `conflicting_evidence`：资料中的说法存在需要核对的冲突；服务要求两条来自不同来源、不同块的有效原引。

除 `partially_answered` 外，其他状态不输出 `unanswered_questions`。部分回答不得猜测，也不得声称资料库中不存在答案。引用仅含 `chunk_id` 和连续原文 `quote`。服务端产生的 `location_unverified` 等 evidence assessment 是评估结果，不属于第五种模型输出状态。
**不设置 Agent 的结构化 output_type，也不发送 `json_schema` response_format**，
以免要求 DeepSeek 支持不兼容能力。适配器返回模型文本，不解析业务 JSON；
严格字段、状态、拒答、引用 ID 和 quote 连续原文匹配交给主层 `chat_contracts`。
提示和机械引用验证不能证明模型回答蕴含于证据，也不能替代真实题集的注入/拒答质量评测。

## 非流式响应、usage 与错误

响应首先经过有界 HTTP 包装，再交给真实 SDK 解析：

- 只接收 HTTP 200、`application/json`、identity 编码的完整非流式 JSON。
  请求显式协商 `Accept-Encoding: identity`，拒绝压缩响应以保持原始字节边界。
  SSE、流式 chunk 对象、其他 MIME、畸形 UTF-8/JSON、重复键和非有限 JSON 数值均拒绝。
- 原始正文最多 **65536 字节**，增量读取时超限即停止并关闭底层响应；
  不依据 Content-Length 单独信任供应商。模型文本另限 UTF-8 **32768 字节**。
- 必须恰有一个 assistant choice，`finish_reason=stop`，非空文本，且无 tool/function call 或 refusal。
  `length` 即使伴随部分文本也丢弃，报告 `output_limit_exceeded`。
- **在 SDK 解析/类型强制转换前**验证 usage 存在，prompt/completion/total tokens 均为严格
  非负 `int`（拒绝 bool、float、字符串），且 total 等于 prompt + completion。
  completion tokens 不得超过本次配置上限。只有供应商明确返回的真实 0 才可作为 0；
  缺失 usage 不伪造成 0，报告 `invalid_provider_response`。
- 成功返回恰为 `{text: str, input_tokens: int, output_tokens: int, request_id: str | None}`。
  request_id 来自 `x-request-id`，不是 completion ID；若存在，只接受 1–256 个 ASCII
  字母、数字、`_`、`.`、`:`、`-`，非法值拒绝。它只供受控诊断，不充当授权或幂等凭证。

所有公开失败为 `RuntimeError` 子类 `AgentRuntimeError`，`.code` 和异常文本均为静态码，
不含原异常、响应正文、密钥或异常因果链。调用与关闭期间使用 ContextVar 范围内的 SDK/HTTP
logger 过滤，即使调用方启用 DEBUG/SDK 正文日志也屏蔽这些日志；不改全局日志级别，
不抑制其他异步任务的日志，结束后移除过滤器。该名单根据锁定 SDK 源码核对，升级时需重验。
适配器本身不记录正文、密钥或请求回执。

| code | 含义 |
|---|---|
| invalid_runtime_config | 配置/端点/模型/测试传输非法，未调用供应商 |
| invalid_payload | 输入格式或 UTF-8 大小非法，未调用供应商 |
| runtime_closed / runtime_busy | 生命周期不允许，未开始本次供应商调用 |
| provider_rejected | 重定向或明确拒绝（例如 400/401/403/429），不重试 |
| provider_outcome_unknown | 连接/读取/墙钟超时、取消、408/409/5xx、其他不能确定结果的异常 |
| invalid_provider_response | 响应协议或 usage 无效，可能已经发生费用 |
| output_limit_exceeded | 正文/文本/token 超限或截断，可能已经发生费用 |
| runtime_close_failed | 关闭失败，异常内容被屏蔽 |

取消在途 generate 也返回 `provider_outcome_unknown`，不表示远端已取消。
超时、断连、错误响应、未知 usage、截断和本地丢弃均不能据此推断“未收费”。
外层应保留 unknown 账本状态，不释放为零费用、不换幂等 key、不自动重发模型请求。

## 离线验证

```sh
.venv/bin/python -m pytest tests/test_agent_runtime.py -q -p no:cacheprovider
.venv/bin/ruff check packages/core/vka_core/agent_runtime.py tests/test_agent_runtime.py
.venv/bin/ruff format --check packages/core/vka_core/agent_runtime.py tests/test_agent_runtime.py
```

测试使用完整真实 SDK 和显式 MockTransport 合成 Chat Completions 响应。
覆盖请求端点/字段、中文提示/注入数据边界、无工具/结构化 schema、trace 禁用、零重试、
usage 缺失/负数/类型强转、成功/错误/取消/墙钟超时、输入/响应/输出 UTF-8 限额、
增量读取和关闭、环境覆盖以及并发日志隔离。测试中禁止 socket 连接和默认 HTTP 外呼。
观察 Runner 的测试会委托给真实实现，没有以 Runner mock 替代集成链路。
这些是 SDK/传输合成测试；没有 API key、没有真实模型请求，没有验证 DeepSeek 在线兼容性或回答质量。

2026-11-05 初次实现自测：适配器 132 项，加主层 `tests/test_grounded_chat.py` 32 项，
合计 **164 passed in 1.16s**；上述两文件 Ruff lint / format 检查均通过。
同日 canonical/nonthinking 增量复跑适配器：**132 passed in 0.93s**，Ruff lint / format
均通过；本次未复跑主层 PG 集成，canonical 更新后的 PG 验证由主集成者执行。
实际合并前仍须由独立复核者验收；本记录不代表真实供应商、付费授权或完整 MVP 已验收。

官方参考（实际字段以本地固定版本源码为准）：
[Python quickstart](https://developers.openai.com/api/docs/guides/agents/quickstart?lang=python)、
[Models and providers](https://developers.openai.com/api/docs/guides/agents/models)、
[Integrations and observability](https://developers.openai.com/api/docs/guides/agents/integrations-observability)。
官方说明正常服务端路径默认启用 tracing；本实现明确设置
`tracing_disabled=True`、`trace_include_sensitive_data=False`，不依赖环境默认值。

本次 canonical/nonthinking 增量依据实际打开的 DeepSeek 官方
[首次 API 调用示例](https://api-docs.deepseek.com/)和
[Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/)：
当前模型名为 `deepseek-flash` / `deepseek-v4-pro`；未指定 thinking 和 reasoning_effort 时
默认启用 thinking，而 `thinking.type=disabled` 明确选择 nonthinking。
官方示例使用无 `/v1` 的 base_url，本适配器据此固定 canonical wire 路由；
这不宣称供应商保证或拒绝其他历史路由。模型仍需调用方显式指定，不自动换模。
真实 SDK 离线请求断言覆盖上述两个模型、canonical 路径和禁用 thinking；
保持 JSON 提示和主层解析校验，不设置 `json_schema` 或 `json_object` response_format。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Parfit；Codex整理版本记录|实际SDK适配、严格输入/usage/日志边界与canonical/nonthinking增量；验证回执分列|
|v1.1.0|2026-11-05|Codex|登记Hegel严格只读usage回执及DEV013授权包装，保留原取消兼容语义|
|v1.2.0|2026-11-05|Codex|兼容可选conversation_summary的严格字节/结构边界，保持单次实际SDK调用与旧五字段|
|v1.3.0|2026-11-24|Codex|明确partial状态才允许输出unanswered_questions及原问题子串/码点边界；其它状态维持旧三字段wire契约|
|v1.4.0|2026-11-24|Codex|完整列出answered、partially_answered、insufficient_evidence、conflicting_evidence四种分支及缺答数量/Unicode码点长度边界|

## DEV013已知usage回执

AgentRuntimeError(code, usage=None)保持静态str/args/code；合法usage为只读映射，精确字段input_tokens/output_tokens，仅严格非负整数且单项及总和不超过2**63-2。收齐完整JSON后先提取计数，再检查输出/SDK/关闭；即使length、输出超界、refusal、request-id非法、后续关闭失败或取消，主网关仍能结算已知用量。缺失/不合法/未收齐数据保持None，不能当0。每次调用ContextVar隔离，错误不带正文/request-id/异常链或前次receipt；原取消转换为静态provider_outcome_unknown的兼容语义保留。Hegel作者184 SDK测试和原R1四探针通过；独立结果读DEV013，不把作者测试冒充最终验收。
