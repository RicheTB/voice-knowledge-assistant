# 知序 · 本机知识工作区（DEV-011 / DEV-013）

React + TypeScript + Vite 的中文优先页面，完成主题目录、TXT / Markdown 完整批次导入（含受限 Obsidian vault 文件夹选择）、任务状态/取消/原 key 恢复、候选检索和证据重验。DEV013 增加明确授权后的中文会话、持久响应恢复、模型与费用配置、显式记忆管理。DEV014已接网页/PDF采集，DEV019增加指定网址问题补采；语音尚未实现。产品页面没有默认 mock 或演示答案。

## DEV-080：Obsidian Markdown 批次

高级完整快照支持 `.txt`、`.md` 与 `.markdown`。文件夹选择只保留Markdown笔记，并忽略 `.obsidian`、`.trash` 和非Markdown附件。vault 来源ID为相对路径（去掉vault根目录）的SHA-256，不暴露可读路径片段；同名异目录可区分、根目录改名不改变ID，服务端不接收路径。既有快照语义与容量不变：每批最多16个来源、原始/归一化各64KiB、总计64块，不能拆成增量批次，且须携带当前全部未删除来源。双链、Frontmatter、附件和任意规模整库同步不在此切片范围。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.22.0|2026-11-28|Codex · gpt-6-luna|支持有界Obsidian vault Markdown批次，复用完整快照/API key恢复，不新增服务或存储结构。|
|v0.23.0|2026-11-28|Codex · gpt-6-luna|vault ID改为SHA-256不透明标识，修正超限提示并拒绝文件名控制字符；定向API/UI、TypeScript、Ruff与diff验证记录见DEV-080。|
|v0.24.0|2026-11-28|Codex · gpt-6-luna；Kierkegaard · gpt-6.2-astra（二轮只读复核）|直接选中 `.trash/.obsidian` 时同样过滤；拒绝C1控制字符；成功提交/恢复清空忽略数，并补充身份/恢复回归。DEV-080最终独立复核待回。|
|v0.25.0|2026-11-28|Codex · gpt-6-luna；Halley · gpt-6.2-astra（最终只读复核）|修复恢复GET与迟到文件读取竞态；文件读取与SHA-256 digest受控的最终9项回归、TypeScript/diff通过；DEV-080终审P0–P3=0。真实浏览器选择器仍待用户验收。|
|v0.26.0|2026-11-28|Codex · gpt-6-luna|DEV-080实现提交e753880已推送Draft PR #42并确认远端head一致；仅交付记录更新，不重跑测试。|

## 安装与构建

Node 精确版本为 **24.22.2**（`.node-version`）；不修改系统 Node。依赖精确版本写入 `package.json`，传递依赖由 `package-lock.json` 锁定。已有官方 Node 放在临时目录时，仅对命令设置 PATH：

```sh
cd /absolute/voice-knowledge-assistant/apps/client
VKA_NODE_BIN=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin
PATH="$VKA_NODE_BIN:$PATH" npm ci --cache /private/tmp/vka-npm-cache --ignore-scripts --no-audit --no-fund
PATH="$VKA_NODE_BIN:$PATH" npm test --cache /private/tmp/vka-npm-cache
PATH="$VKA_NODE_BIN:$PATH" npm run build --cache /private/tmp/vka-npm-cache
```

`build` 先执行严格 TypeScript 检查（包含行为测试），再生成 `dist/index.html` 与 `dist/assets/*.js|css`。Vite `base=/app/`，无远程字体、分析脚本、内联样式或内联脚本；资料以 React 文本节点展示，无 HTML 注入入口。构建不启动服务，不下载模型。`dist/`、`node_modules/` 不进入版本库。

## 同源启动

从仓库根目录，按 [API 说明](../api/README.md) 准备专用 PG、显式迁移、强 token 和已验证的固定模型；API 不自动构建、迁移或启动 Worker。已有配置中加入：

```sh
VKA_API_IMPORTS_ENABLED=true VKA_API_SEARCH_ENABLED=true \
  VKA_API_WORKSPACE_ENABLED=true \
  VKA_WEB_DIST=/absolute/voice-knowledge-assistant/apps/client/dist \
  uv run --locked vka-api
```

浏览器打开配置的精确地址（默认 `http://127.0.0.1:8000/app/`），输入不含 `Bearer ` 前缀的 token。Host/Origin/loopback 限制不因页面开放而改变，不配置 CORS 或跨域代理。静态壳无需 token；所有 `/v1/` 请求仅在 `Authorization` 中带凭据，`credentials: omit`、`cache: no-store`、禁止重定向。

`npm run dev` 仅提供 Vite 本机界面开发入口，不代理业务 API；实际业务闭环须使用 API 同源的生产构建，Vite HMR 不用于生产 CSP 验收。本实现阶段未自行启动浏览器或服务器。

## 操作与恢复边界

- 创建主题默认仅用本机资料，也可选渐进式网页授权；渐进模式要求 1–20 个规范化后唯一的精确主机、1–86400 秒期限和显式同意。创建只保存主题/范围，不抓取、发现网址或入队。可选填写最多3个首采URL，主机须匹配本次精确授权；URL只在当前页面内存带入资料页，用户复核后点击“开始首次浅采集”，沿用现有来源任务额度与恢复 key。只有 ID 与规范化名称都匹配时，重放才打开已有主题，并展示服务端保存的有效授权；本次请求不会覆盖它。名称冲突时保留草稿并提示修改 ID；旧版未命名主题可在首次命名时补标签。主题 ID 默认 `topic-UUID`，高级选项可编辑、选取复制；更改 ID 会清除网页同意。名称 NFC/去首尾空白后 1–80 字，拒绝 Unicode `C` 类字符。历史策略按服务端IDNA2003往返规则读回并允许撤销；新输入的网址仍按浏览器可访问性和HTTPS边界校验。目录按 API 游标每页 50 条；创建未知时锁定原 ID，刷新目录确认，绝不自动换 ID/重发。
- 来源 ID 根据文件名稳定派生 ASCII 值，可编辑为已有 ID；Obsidian 文件夹导入使用去掉 vault 根目录的相对路径，因此 vault 改名后 ID 不变、同名异目录不冲突。相对路径仅在本机用于预览和生成 ID，绝对路径不上传。支持 `.txt`、`.md`、`.markdown`；Obsidian 文件夹选择只保留 Markdown，忽略 `.obsidian`、`.trash` 和附件，不解析双链/Frontmatter。每批完整快照须含当前全部未删来源，不能以遗漏删除；1–16 个文件、非空 UTF-8，原始与归一化各 ≤64 KiB、合计 ≤64 块；浏览器提前校验，服务端最终裁决。此限制不代表可导入任意规模的完整 vault。
- 现有来源目录仅显示元数据，最多 50 条。`has_more=true` 时禁止上传；超过 16 个现有来源也无法通过完整批次门禁。文件选择会替换当前待提交批次。
- 每次显式提交生成一个 key，发送前记入页面内存。网络失败、超时、5xx、损坏回执等结果未知时锁住新提交，只使用 `GET imports?key=原key` 查询。切换主题后仍可找回本次会话的待确认 key；**刷新会丢失内存 key，刷新前自行记下**，也可从服务端最近任务列表找回。404 恢复仍保留 key，不把“暂未找到”视为可以盲目换 key 的证明。
- 最近 20 条任务来自服务端。queued/running 每次请求完成后等 2 秒再查询，单一在途；隐藏页面暂停，重新显示恢复。发生错误后即使切回前台也不自动重试，须显式刷新。任务成功会刷新来源与主题目录。排队不代表 Worker 健康，无虚构百分比。
- 取消沿用 `POST /v1/topics/{topic}/imports/{UUID}/cancel`，无请求正文。取消回执未知时不自动重发，显式刷新任务确认状态。中止 fetch、退出或刷新都不等于服务端取消。
- query 归一化后 1–256 字，k 为 1–10。分数只是相关性。每次“核验并选用”都会 POST resolve，只发送 generation/index/data 三个快照字段与 chunk ID，剔除 profile_id；409 或 missing 清空旧候选和选用正文，提示重搜。成功核验只描述本次时点。
- token、待提交内容、查询与证据只保存在页面内存；没有 localStorage/sessionStorage/cookie、持久客户端历史或日志。退出会中止所有 fetch、清空 token 和页面状态；401 也会退出。主题/查询变更与退出均忽略迟到的请求/文件读取结果。普通 HTTP 超时为 45 秒；响应 POST 单独等待 130 秒，覆盖服务端最多 125 秒等待。无自动 POST 重试。

## 行为测试与验证范围

```sh
npm test --cache /private/tmp/vka-npm-cache
npm run typecheck --cache /private/tmp/vka-npm-cache
npm run build --cache /private/tmp/vka-npm-cache
```

Vitest + Testing Library + jsdom 使用合成响应/文件，验证凭据仅内存与退出、401、旧主题/查询/resolve/文件读取隔离、中文默认主题 ID 与未知创建、分页、完整批次限制、未知提交按原 key 恢复且不重复 POST、恢复 404、取消未知、轮询单在途/后台暂停/错误不自动恢复、目录同步、409/missing 清正文与 XSS 纯文本。

`api.test.ts` 与 `polling.test.tsx` 纳入独立复核者 Noether 的异步/轮询探针，并扩充显式刷新断言。上述测试均为 mock 行为证据；不代表真实 PG、模型质量、CSP 浏览器执行、移动设备/辅助技术已验收。真实 PG/固定 BGE-M3/同源 API/ego-browser 联调及独立签收由协调者完成。关闭 workspace 开关即可回退到既有 API/CLI，保留服务端资料与任务。


## DEV-013 会话、记忆、授权与费用

同一主题工作区可切换“资料与检索 / 会话与聊天 / 记忆管理 / 模型与授权”，沿用原有中文、窄屏与键盘交互样式。无需新增 npm 依赖。所有业务仍是同源 Bearer fetch，没有客户端持久化、跨域代理或外部脚本。

- 会话由 PG 保存，支持中文标题创建、目录分页、历史序号分页与按历史 response_id 核验。创建结果未知会保留原 UUID，只刷新目录核对，不自动再次创建。历史明确标注为审计记录，不把历史引用当作当前有效证据。
- 发问前生成原 key，只 POST `{key, question}` 一次。问题规范化后 1–2000 字。可在响应 POST 等待期间点击“按原 key 查询响应”定位运行中的 response；该查询会停止本页原 POST 等待，不取消服务端运行。网络断开、超时、404 或损坏回执不自动重发。未知 key 阻止新提交，查询终态后才解锁；查看另一条历史答案不会解锁未知提交。同主题切换视图/会话仅保留 key 与待核对标记，不保留旧响应正文；切换主题/退出清空并中止异步任务。
- 刷新会丢失内存 key，刷新前请记下；重新连接后从 PG 会话历史找到 response_id，或手动录入原 key 查询。取消使用空 JSON `{}`，收到取消不等于免收费；取消回执未知时只建议查询状态。退出、隐藏页面、关闭或中止 fetch 均不声称服务端已取消。
- 本阶段推理不是 token 流。等待明确显示“尚无已保存输出”，不画百分比、不伪造 token 进度。显式“重连 / 重取快照”先 GET 持久一致点 snapshot，再携带其 cursor 读取 SSE；UTF-8 分片、注释、CR/LF、多行 data 均由解码器处理。stream_seq 覆盖所有事件、batch_seq 只计 text，重复事件去重，缺口/错误 ID/409 停止并要求显式重取快照；断线不自动重连，更不会 POST 问题。SSE 文本先合并在内存，终态再 GET response 重新核验当前资料/授权后才展示全文与引用。完成快照可直接交付已核验结果，不模拟逐字动画。后台暂停会取消事件 reader 并清除当前答案，回前台须显式恢复。
- 成功回答展示全文、引用原文/来源/块 ID/版本/span、证据快照、上下文受限说明、模型与真实 usage（未知不是零）。全部为 React 文本节点，不执行 HTML 或资料 URL。409 会清掉旧答案/引用与当前审计正文，明确提示资料/记忆/授权已失效；再次使用应重新核验。
- 记忆可在个人/主题两个范围查看、明确新增、更正和确认忘记。写入携带当前 `expected_version`，新增为 0；ASCII 记忆键 1–128 位，中文内容最多 2000 字。冲突/未知回执后锁定写入，显式刷新核对。个人范围 GET 不带 topic_id，写入 topic_id=null；忘记不宣称物理清除历史审计。
- 模型配置只读 `/v1/chat/config`，明确展示未启用/未配置和服务端 `.env` 指引，网页不收模型 API key。未配置仍可查看历史/记忆；无替代供应商、默认 mock 或模拟产品回答。授权表单绑定服务端 provider/model/endpoint/价版本/token 边界，预算、期限与外发类别全部由用户明确填写/勾选，默认无正预算/个人记忆授权。金额输入严格十进制、最多六位小数，使用 BigInt 精确转整数 microUSD（不通过浮点相乘、不四舍五入；范围 >0 且 <=10^12 microUSD），到期时间转换为带时区 ISO，未来不超过 31 天。CAS 保存与撤权回执未知时要求刷新。
- 费用列表读取已冻结 operation 公开字段，只渲染明确白名单，不整块展开 JSON/spec/snapshot，永不渲染意外私密字段。月度账户跨主题共享；显示三层授权预算、UTC 月份、spent/reserved/冻结、真实 usage 与预留边界。`actual_microusd`/spent 统一称“费用上界估算”：按冻结峰值/cache-miss 价格乘真实 usage，**不是供应商实际账单**。unknown 保留原月预留，不因跨月/取消/撤权而释放。
- unknown 仅提供明确的本机人工核对表单：真实整数 usage 结算，或有明确未收费证据才释放；核对人、依据、确认勾选均必填。释放发送 usage=null；没有缺 usage 自动填 0。提交生成唯一 receipt_key，不触发模型，不自动重复核对。结果未知须刷新操作列表核对。

`ChatPanel/ChatResult` 管理会话与已核验输出，`chat-stream` 管理持久 SSE 协议，`ChatSettings/ModelOperations` 管理授权/账本，`MemoryPanel` 管理显式记忆；`api.ts` 复用会话凭据/AbortController/超时/401/迟到响应隔离。

新增 `chat.test.tsx`、`chat-stream.test.tsx`、`chat-settings.test.tsx`、`memory.test.tsx` 和 API 长等待探针。它们通过明确的合成 fetch JSON/SSE 验证原 key/404/取消/迟到响应、未配置门禁、分页、引用文本 XSS、409 清正文、UTF-8 逐字节拆包/重复/缺口/显式恢复/401/后台暂停、精确金额与空默认、CAS/撤权、unknown 保留预留/人工结算与释放、记忆两范围隔离及确认忘记。原有 24 项 TXT/检索/会话边界测试保留。所有这些都是前端行为证据，**不是接通真实后端、PG、供应商或浏览器的 E2E**；最终同源联调、CSP、真实 PG 和独立签收由主协调者及 Meitner 执行。


## 后端路由落盘后的契约核对（DEV013）

已只读核对 `chat_models.py` / `chat_routes.py` 和 `chat_stream.py`：聊天开关关闭时整个 router 不注册，`GET /v1/chat/config` 返回 404，页面明确显示“聊天接口尚未启用”，不再一直显示配置读取中；禁用创建/发送。显式刷新会话同时重读配置。聊天已启用但仅模型未配置时，仍可访问本地会话历史和显式记忆。

SSE 使用 `id:` / `data:`；无 ID 的 `: waiting for persisted output` / `: resnapshot required` 只是 comment，均不当作文本或事件、也不推进 cursor。服务端最长 30 秒关闭，终态也会关闭；没有 terminal 的 EOF 不代表回答完成，页面提示显式重取快照/重连，不自动 GET 重连或 POST 发问。客户端仍有 45 秒运输超时作为服务端未按时关闭时的界限。等待时间不对应 token 数或生成进度。持久 cursor 接受 `r:1:0..512` 的规范十进制，不接受前导零、超界或批次超前；text 单批 <=1024 UTF-8 字节。

连接中途资料/授权变化时，服务端只能 comment 后关闭；页面不会从 comment 推断具体原因。下一次显式 snapshot 如返回 409，就清掉旧答案、引用和本页审计正文。`authorization_changed` 明确提示“授权已变更或自然到期”；已显示成功结果的普通 GET/snapshot，以及收齐 text/terminal 后最后一次 GET，均以该错误阻止旧正文继续使用。授权设置在读取/渲染时区分已撤销与已到期；未来期限的有效性始终由服务端当前核验，页面不自行授予权限。旧迁移已完成回答若 snapshot 为全文且 cursor=0/batch_seq=0，可直接显示该核验快照，不伪造补写事件。

金额仍按普通 JSON number 接收；`microToUsd` 对非整数、负数、NaN/Infinity 和超过 `Number.MAX_SAFE_INTEGER` 的金额显示“不可用”，绝不把极端真实 overrun 舍入为看似精确的 USD。没有引入大整数 JSON 解析器，unsafe 金额无法在本页面恢复精确值，须核对服务端/供应商记录。所有费用标签仍是上界估算，不声称供应商账单。

新增有界合成测试覆盖：模拟 30 秒 comment-only EOF（虚拟时钟，无真实等待）、EOF 后不自动重连/重发、comment 失效关闭后 snapshot 409 清旧审计正文、events 预检 invalid_cursor 409 与旧 cursor0 快照恢复、终态 GET 碰到自然到期不显示事件正文、已显示成功回答在 GET/snapshot 自然到期后清除、router/config/policy 同时404、已到期 active grant、极端 unsafe 金额不可用。此次仅做源码契约对照与前端合成 fetch 行为验证；主报告的后端核心/PG测试不计入前端实跑证据，仍未执行真实后端 E2E 或浏览器/CSP验收。


## DEV019指定来源问题补采

来源面板提供补采问题、缺口类型、1–5个HTTPS网址、1–20次请求和30–600秒时限。复用精确主机授权、collection恢复key、未知提交锁、轮询与取消。没有变化时显示停止且不宣称可回答；只有索引完成才可返回聊天显式重新提问。所有页面测试使用合成fetch；真实PG/browser证据读DEV019任务票，产品不默认注入mock数据。

|版本|日期|执行者|内容|
|---|---|---|---|
|v0.17.0|2026-11-05|Codex|补DEV019使用与验证边界，修正首页网页/PDF状态；从本次建立本页版本记录|

## DEV022隐私清除与刷新恢复

主题视图增加明确预览/原ID确认/备份义务，发送清除后只按原key核对。开始时卸载资料/搜索/聊天，成功目录隐藏但回执保留；刷新后从全局“找回已清除主题的回执”输入原ID/key。下载清单核对原身份并复算SHA；token/恢复身份仍只存内存。完整范围见[操作契约](../../docs/topic-privacy.md)，不能混同普通移除或磁盘级擦除。

|版本|日期|执行者|内容|
|---|---|---|---|
|v0.20.0|2026-11-06|Codex|补主题隐私清除、全局原key恢复及清单核验边界|

## 自动补采（DEV023）

当前主题“自动补采”页先核对来源网络授权，再输入精确HTTPS网址和限额；确认新授权会更新revision并重新授予额度。页面展示原始安排/停止及真实子任务进度，保存未知只GET核对，不自动PUT重试；取消按实际run一次POST，未知按原response读取。聊天保存响应后只读其自动补采结果。回执必须带supplement且子索引属于当前topic，不接受普通采集或其他主题结果。

[完整流程和边界](../../docs/automatic-research.md)。界面“索引可用”只表示索引状态，不保证该问题已经得到回答。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.21.0|2026-11-06|Codex|补自动授权、原响应进度及严格回执/未知只读恢复|
