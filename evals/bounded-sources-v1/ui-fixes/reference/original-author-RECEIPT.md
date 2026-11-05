# DEV014-E UI 编码回执

状态：**已冻结写入，待独立复核**；不是独立签收、后端集成通过或整体 DEV014 done。

作者：本 DEV014-E 会话 Codex UI 实现上下文；未额外调度子 Agent，不虚构模型调用 ID。仓库：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。冻结记录时间：2026-11-05T05:38:35.157976+00:00。

## 范围与事实来源

已读取 AGENTS.md v0.3.0、CONTRIBUTING.md v0.5.0、README、ARCHITECTURE、docs/tasks/DEV-014.md、DEV-013 的 unknown 恢复要求及既有 ImportPanel、Jobs、Workspace、api、contracts、chat-contracts 和测试。只读核对了并行作者的 source_jobs.py 和 source_routes.py；后端实现与真实 PG/HTTP 测试不由本作者签收。用户本次文件白名单与禁令优先：未执行 Git 命令、未读写 BM、未改依赖/锁文件/任务票/其他后端或文档文件。App.tsx 只改登录介绍文案；styles.css 仅追加 .source-panel 范围规则。

实际源码写集恰为以下 8 文件；本表与 source-sha256.json 是冻结 SHA-256：

| 文件 | SHA-256 |
|---|---|
| `apps/client/src/SourcePanel.tsx` | `aad0dde21bc0006e8a319b186250b4c793ed136733d2bec4aaba22e03f18c19c` |
| `apps/client/src/source-contracts.ts` | `0b99a8d1b249dffa60a26d4c467a67678c88932fda7cb7024de920925bf7050a` |
| `apps/client/src/source.test.tsx` | `5c7125d78e20845a62021d41188e5d31f36a6e139847b7a3f930bf09170c72e2` |
| `apps/client/src/api.ts` | `0043aea54ec08b90e815d4b07655dde88a2478c819100fa6e6478023e81e26f8` |
| `apps/client/src/api.test.ts` | `735a76cfa4be3edc15a917791e25922f79d6c28682e8ffaaf6aa96adfd21de9a` |
| `apps/client/src/Workspace.tsx` | `b3c2307933d134eb7400c2697670f469263e513f184d3bbfd3db2e129aee6284` |
| `apps/client/src/App.tsx` | `454bbfe49b9ecea610cfdcfbc20a142bccebf5c30778f7d0442ec6d9b9566b4d` |
| `apps/client/src/styles.css` | `53d0f236e9c911ab1cff0ffcdc862ee85f8d5b32b5c9d14e7dfde204489f6e97` |

冻结前哈希：`/private/tmp/vka-dev014-ui/before.json`。源码哈希清单：`/private/tmp/vka-dev014-ui/source-sha256.json`。本清单描述本作者实际写集，不把并行后端作者的改动记为本作者贡献；未使用 Git 扫描仓库差异。

## 交付行为

- 资料页增加“采集资料”。本地用户选文件：TXT、Markdown、静态 HTML、文本 PDF，原 File 直接作为 fetch body，精确 Content-Type，不加 query/filename，不转 JSON/base64，不调用 file.text 或重编码。客户端和 Api 预检非空及 20 MiB；Api 会话最多一个二进制上传在途。
- 保留原 TXT 整批导入和 Jobs，改标题为“高级完整快照 · TXT”。聊天、记忆、模型授权视图与其实现文件未改。
- UI 说明 UTF-8、静态网页/不执行脚本、不登录/不读 cookie、PDF 无 OCR/200 页、整个主题合并后 64 KiB/64 块索引容量与原始资料累计容量可能拒绝；错误反馈为中文，不要求用户理解存储或进程实现。
- 网页每行由用户填写 source_id 和 HTTPS URL，共 1–5 行；ID 去重，保留用户指定的 URL/query，不派生搜索查询。客户端拒绝 userinfo、片段、显式端口（含 :443）、IP/localhost、反斜线及畸形基本语法，后端仍负责 DNS/SSRF 等最终校验。
- 授权表单默认 local_only。没有预勾外发、没有自动主机补齐、没有自动授权/搜索/换供应商。精确主机每行一个，1–20 个；progressive 必须显式输入 1–86400 秒并勾选同意。local_only POST 始终 []/0。显示当前版本和到期时间；自然到期会关闭网址提交。GET404 显示静态未配置且不写。政策 POST 结果未知后停用提交，必须显式 GET 核对。
- 二进制上传复用 Api.transport 的内存凭据、dispose、abort、超时、401 全会话清理、credentials omit、cache no-store、redirect error；上传超时 35 秒，JSON 默认 45 秒。collectionKeys 仅存当前 Api 会话内存，dispose 清空，不落 storage/cookie。
- 网络 I/O 前保存 source-UUID 恢复 key。每 topic 独立；切换主题/视图卸载后保留 key 并停止旧请求。新提交收到失败/未知也保留 key，不自动重发 POST；恢复只 GET 原 by-key 路径，404 仍锁定。手动粘贴 key 可恢复；pending 时粘贴/旧成功不能替代当前 key。只有对应 key 的明确采集/索引终态解除锁。
- 已知任务按 UUID 串行 GET，前一个完成后再设下一次 timer；正常 2 秒、失败后 4/8/16/30 秒有界退避，连续 5 次失败停止；非终态最多 300 次自动查询。404、无效响应或错 task_id 立即停查，保留原 key 供手动恢复。不用 setInterval，不重复 POST。取消发一次 collection UUID/cancel 空 body POST，等待后端级联及明确终态；取消未知不重发。
- runtime 校验 policy、collection、ImportJobReceipt、inputs、provenance 与 cancelled 响应的精确字段、枚举、类型、数值边界、ID/hash/时间；核对索引 topic、轮询 task_id、提交 source_ids、provenance version。原始来源只展示 metadata，不取原文 blob；标题作为 React 文本转义，外链只作文本，不打开/执行；切换来源取消前一次查询，旧版本 404 清空已展示数据。
- 采集 succeeded + index_queued/index_running 仍明确“尚不可检索”；只有完整验证的 phase complete 且子索引 succeeded/result_current 才 onFactsChanged。索引 failed/cancelled/stale 明确展示，不提前通知成功。
- 已纳入用户追加契约：采集 error_code 显式允许 cancelled、lease_expired（不是任意字符串放行）。cancelled/state cancelled/phase cancelled 与 lease_expired/state failed/phase failed 均按正常终态展示；原 key 恢复后解除该 key 的锁，不触发成功通知。已新增这两种 SQL 终态的参数化展示/恢复/解锁测试。

## 实际验证

运行环境：macOS arm64，本机现有依赖；Node **v24.22.2**，npm **11.19.1**。未安装依赖。

工作目录：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client`；以下命令 PATH 均前置 `/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin`。

1. `npm test`：**11 文件 / 114 测试全部通过，0 失败**。最终日志 `/private/tmp/vka-dev014-ui/npm-test-final.log`。包含新增 source.test.tsx 35 项以及 api.test.ts 12 项（其中既有 4 项），并覆盖原聊天/记忆/导入/检索/凭据测试。
2. `npm run build -- --outDir /private/tmp/vka-dev014-ui/dist`：**typecheck 与 Vite production build 全通过，exit 0**。最终日志 `/private/tmp/vka-dev014-ui/npm-build-final.log`。构建输出仅在临时目录，未写仓库 dist。Vite 关于外部 outDir 不自动清空的提示为预期；最终 index.html 指向当前构建产物。
3. 独立的 source/api 定向运行曾 **47/47 通过**，日志 `/private/tmp/vka-dev014-ui/source-api-tests-final.log`；其后收紧 runtime enum/时间/标题/解析器校验，以上最终全量测试重新验证了冻结版本。

测试证据覆盖：fetch 的原 File/Blob binary body 与精确头部/路径、含 0/255/CRLF 的原字节读取比对、四种媒体、20 MiB 上界、single upload、dispose/abort/timeout/未知/401、默认不授权、显式主机/期限/自然到期、不自动添加子域、topic 切换和卸载迟到数据、404 锁定、旧成功不能解锁新 key、串行轮询/退避停止、索引未完成不通知、索引失败/过期、取消空 body 与待终态锁、取消未知不重试、两种 SQL 终态恢复解锁、溯源来源切换取消/旧版本404清空/错版本拒绝/HTML标题转义。

开发中出现过并已修正的验证失败：初次 typecheck 发现测试内未用变量/过窄类型；后加自然到期测试时，Testing Library findBy 在 fake timers 下等待 drain timer 导致测试超时，测试 harness 改为 act 后同步断言。最终 114/114 及 build 均已重新通过，未忽略失败。

## 局限与独立复核入口

- 全部为合成 fixture + jsdom + fetch 替身；确实检查真实 Api 发往 fetch 的 RequestInit 与二进制 body，但不是浏览器到后端的真实 HTTP/PG 集成。没有真实外网、真实网站、真实 PDF 解析/模型/索引发布测试；PDF 上传 fixture 只证明原样传输，不证明 PDF 可解析。20 MiB 边界有客户端和真实分配 Blob 预检，未通过真实 HTTP 传完整 20 MiB。
- 未跑浏览器、布局截图、无障碍人工审查或手机宽度实测，按用户指示留主协调者后验；未启动本机服务或调用供应商。后端 DNS、原文持久化、任务/索引事务和取消级联由主及 HTTP 作者的真实测试和独立复核覆盖，本回执不冒称已验证。
- 依用户严格恢复规则，本 UI 对提交后的错误一律保留 key；即使查询 404，也必须继续保留或由用户新会话手动处理，不能在本会话擅自换 key 重发。
- 冻结公共 phase 不含独立 succeeded。并行 source_routes.py 的 SourceReceipt 当时还额外列了该 Literal；UI 有意拒绝无子索引的孤立 succeeded，避免误报可检索。持久 source_jobs 的成功分支绑定子索引并应返回 index_* / complete。独立复核请确认实际 HTTP 投影保持此行为。
- 当前仅冻结此 8 文件；未提交/合并/发布，未更新共享任务票或 BM，待主协调者记录参与、执行后端联调、安排独立上下文复核后集成。复核后若需返工，应重新生成文件 hash 与回执，不能沿用此冻结签名。
