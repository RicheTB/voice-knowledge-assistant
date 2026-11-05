# 本机授权对话与费用恢复

版本v1.4.0；2026-11-05。实现/验收真源[DEV013](tasks/DEV-013.md)，本地工程验证已通过，已通过PR11发布，真实供应商质量仍待验证。此模块覆盖文本对话；双向语音使用后续独立协议，不使用SSE传输音频。

## 启动与授权

先准备项目专用PG17/pgvector、现有TXT导入与搜索，显式执行迁移。不要把测试指向个人已有数据库。停止旧API/Worker后执行以下命令；每次output使用一个新的绝对路径，回执独占创建、权限0600。

```sh
uv sync --locked --group embedding
uv run --locked vka-chat migrate --output /absolute/new-chat-migration.json
uv run --locked vka-billing migrate --output /absolute/new-billing-migration.json
```

在项目.env中开启VKA_API_CHAT_ENABLED=true，搜索开关/固定本地模型路径/专用DB/本机token必须配置。VKA_TEXT_MODEL_ID必须明确选择；目前已核验profile为deepseek-flash与deepseek-v4-pro。VKA_TEXT_API_KEY只放服务端，端点固定https://api.deepseek.com；默认输出1024 token、模型超时60秒，可配置上限分别8192/120秒。没有key时历史、显式记忆和授权查看仍可用，不能调用模型；没有模型名时不代为选择。API启动不执行迁移、不联网探测、不创建授权或预算。

重新构建apps/client并配置VKA_WEB_DIST，开启现有workspace开关。浏览器只从本机API的/app/访问。在“模型与授权”中查看明确模型/端点/计价版本，填写月度（跨主题）、主题累计和单次USD上限、到期时间及允许外发的数据类别。默认预算空、数据类别未勾；个人记忆必须单独同意。多轮追问和较早对话摘录均要授权history（近期history数组为空也不豁免），引用原文要授权evidence，未授权类别实际出现在请求时整次拒绝，不偷偷删数据或换模型继续。

本阶段使用供应商已公布1M context的保守输入上界2**20，再加显式输出上限预留。flash默认1024输出时预留315802 microUSD（0.315802 USD）；这通常远大于一次短问题的结算估算，单次/月度/主题剩余额度必须覆盖它。未实现可靠tokenizer前不把猜测当硬上界。价格版本deepseek-usd-2026-11-05-peak，flash输入/输出分别300000/1200000 microUSD每百万token，pro为1320000/3960000。政策有效期最多31天，不自动延长/换价；后续价格变化需要重新核验profile和授权。

每次收到合法usage，按该operation冻结价格分别向上取整计算输入、输出费用。页面“费用上界估算”不是供应商实际账单：峰值/cache-miss价格没有扣除低谷或缓存折扣。超过预留token边界的合法usage仍记账并冻结账户。不能声称本机预算能控制供应商异常账单。极端金额超出JS安全整数时页面显示不可用，应读CLI精确整数回执，不能显示舍入金额。

## 一次请求与恢复

```mermaid
sequenceDiagram
    participant UI as 本机Web
    participant API as 鉴权API/Agents SDK
    participant PG as PostgreSQL
    participant DS as 明确配置的DeepSeek
    UI->>API: 原key + 问题
    API->>PG: 创建running响应 + user消息（同事务）
    API->>PG: 当前有效历史/记忆/证据快照
    API->>PG: 锁owner、scope；核对授权/三层余额；预留+dispatch意图
    alt 不满足授权或预算
        PG-->>API: 拒绝，零供应商调用
    else 首次原子准入
        API->>DS: 一次有界非流式调用；零重试/无工具/禁trace
        DS-->>API: 内容与usage，或结果未知
        alt 已知合法usage
            API->>PG: 原月/原价格结算，超界冻结；即使内容错误也记账
            API->>PG: 验证引用、资料/记忆版本、当前授权；保存全文+assistant消息+事件
        else usage缺失或不合法
            API->>PG: unknown并保留全部预留
        end
    end
    UI->>API: 原key查询 / snapshot / events(after=cursor)
    API->>PG: 重验当前授权及版本，读持久结果
    API-->>UI: 已保存正文/静态失败；禁止把unknown重发为新请求
```

取消是对结果发布的控制，不证明没有计费。每个response只允许一个operation；admit已提交即代表可能已派发，取消、撤权、进程崩溃、跨月均不能自动退款。供应商返回合法usage但格式、引用、finish reason、request-id不合格，SDK仍保留仅token计数的非秘密回执，先结算再拒绝内容。重复取消必须等生成子任务与账本清理收束后再释放本地并发槽。

HTTP POST等待最终结果，前端单次130秒等待；可并行用原key查询和取消。超时或404不证明写入没发生，页面锁住再次发送并提示核对。PG完整历史保留user/assistant文本，历史属于审计记录；当前回答和引用的重读需重新验证。资料变化、显式记忆纠错/忘记、授权改动或自然到期使旧正文重放失败409，不能从旧对话自动复活已忘记偏好。个人记忆不自动学习或晋升。

模型当前不是流式。等待期间显示“尚无已保存输出”；完整验证后，全文/消息及最多1KiB UTF-8文本事件在一个PG事务提交。stream_seq覆盖started/text/terminal，batch_seq仅数text，游标response_id:1:stream_seq。snapshot在同一数据库一致点给出全文与游标；SSE从其后查询持久事件，没有内存订阅空窗。HTTP预检只决定状态码，发送时重新读取；每次发送一条事件前在新PG事务核验授权、资料和记忆，不缓存整页跨网络背压，也不持数据库锁等待客户端。已经发出的字节无法收回；校验失效后丢弃尚未发送的正文，保持最后游标并以静态resnapshot提示结束。连接最多30秒，结束后用户显式重取快照；无自动重POST。事件缺口/越界游标409。001迁移之前的已完成响应通过snapshot读取全文，cursor为0，无伪造历史事件。

DEV018新增证据状态和规范拒答：无候选零外呼；模型拒答仍按usage结算。新拒答正文在持久化前统一，结果/历史/事件一致；旧分类字段缺省为null、不追溯修改。Web可显式回到当前主题补资料，不会自动发起采集或重试问题。字段、语义限制和0.15.x回退兼容要求见[核心契约](chat-core.md#证据状态与规范拒答dev018--0160)。

## 未知费用与运维

```sh
# 只处理已过deadline的dispatching，保留预留。另执行vka-chat recover处理过期对话。
uv run --locked vka-billing recover --owner-id local --output /absolute/new-recover.json
uv run --locked vka-billing operations --owner-id local --topic-id TOPIC --output /absolute/new-operations.json
uv run --locked vka-billing reconcile --owner-id local --operation-id UUID --input /absolute/audit.json --output /absolute/new-audit-receipt.json
```

audit.json精确字段为receipt_key、action、input_tokens、output_tokens、reason、actor。unknown只有两条人工路径：settle_usage使用可核验计数按原价格/原月结算；release_proven_unbilled必须有供应商未收费证据且usage两字段为null。超时/取消本身不构成未收费证据。操作与审计/余额同事务；同receipt准确重放幂等，内容冲突拒绝。原dispatch token的迟到usage可结算unknown；若已人工释放则拒绝另一笔结算，不能二次调整余额。命令不会调用供应商。

vka-billing另支持policy、policy-put、revoke；写入文件形状与HTTP一致，CLI同样核验配置模型/profile，无默认预算。命令错误不打印DSN、凭据、资料或供应商正文；输出写失败区分“写已提交但回执未写成”，必须先查询原状态。

升级先备份并停旧API/Worker；新增chat002事件表和独立billing001是显式迁移。回滚先关闭VKA_API_CHAT_ENABLED，保留账本/历史/预留，恢复旧配置与已签收构建；旧程序不应对带未知chat002迁移的库执行迁移。不要删除账本/事件来“回滚”；完整旧版本回退需要已验证备份恢复，由DEV015验收。前端dist另构建，Python wheel不捆绑它。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|记录DEV013配置/授权、费用语义、持久事件、恢复和回滚边界；当前验收读任务票|
|v1.1.0|2026-11-05|Codex|按独立R4细化逐事件交付前校验、背压边界及已发送字节不可撤回的限制|
|v1.2.0|2026-11-05|Codex|同步DEV013实际工程签收，区分发布与真实供应商质量|
|v1.3.0|2026-11-05|Codex|同步已发布状态；补规范拒答/费用不减免、持久一致性与兼容回退指引|
|v1.4.0|2026-11-05|Codex|DEV020摘录单独存在仍按history授权，单次调用与费用预留规则不变|
