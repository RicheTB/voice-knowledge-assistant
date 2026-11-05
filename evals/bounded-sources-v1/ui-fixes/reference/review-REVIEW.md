# DEV014 UI 独立复核原生回执

结论：**暂不签收；两项 P2 缺陷已实际复现，等待作者返工后按原探针复验。**

复核完成时间：2026-11-05T05:47:46Z。仓库 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。任务票最新登记本复核为 Planck / gpt-6.1-sol high / `01a1aa3b-c67f-7a90-8bb8-4a0186ceca4c`，作者为 Confucius / gpt-6.1-sol high；该信息来自主维护任务票，不伪造工具级模型身份证明。复核为独立上下文，未承担实现，未自行派生或使用 thread messaging。

已读 AGENTS v0.3.0、CONTRIBUTING v0.5.0、README、ARCHITECTURE、DEV-014、作者 `/private/tmp/vka-dev014-ui/RECEIPT.md`，只读复核指定 8 前端文件；只读核对 source_routes/source_jobs 和必要 import receipt、请求生命周期与测试 helper 契约。用户本次约束优先：没有 git、BM、供应商、PG、真实外网、依赖安装/变更，也没有修改 repo 源码。自主创建的配置、测试、证据和构建产物均在本临时目录；测试使用作者现有 Node24 与 node_modules。

## 发现与复现证据

### F1 / P2：取消未知或已确认但待终态时，按钮允许重复 POST

定位：`apps/client/src/SourcePanel.tsx:198–209`、`:242`。

`cancel()` 只用 `inFlight` 保护当前请求；请求完成（成功/失败）后设置 `inFlight=false,busy=false`，按钮只按 `busy` 禁用，没有取消已请求或结果未知的状态锁。未知时文案要求“请仅查询原任务”，按钮却仍能执行第二次 cancel POST；返回 cancelled:true、尚未轮询到终态时也可重复发出。

- R1：上传得到 queued → 点击取消 → fetch 拒绝、显示“取消结果未知” → 再点取消。期望只保留 GET 恢复路径；实际两个相同 task 的空 body POST。
- R2：上传得到 queued → 取消返回 `{cancelled:true}` → 尚未终态 GET 再点取消。实际也为两个 POST。
- 同步连点在首次请求未完成时已有保护，独立检查通过；没有观察到计时器自动重发。问题是首个请求结束后允许用户再次发送。
- 原始数据：`R1.json` 的 cancelRequests 长度 2、buttonEnabled=true、原 key 仍保留；`R2.json` 的 cancelCount=2、buttonEnabled=true。
- 独立断言 R1/R2 失败原文：`expected 2 to be 1`，`adversarial-final.log`。

影响：违背本票“一次取消、未知后仅查询”的明确恢复约束；会重复 mutation，也让界面说明与实际动作不一致。后台实际级联/幂等行为不由此模拟测试证明，不推断重复收费或数据破坏。

建议返工目标：按任务记录取消已发出/结果未知状态，后续交互只能查询，在明确终态前保持保护；主题切换回来也应保持对应任务的约束。复核者未改实现。

### F2 / P2：原 key 恢复不核对已知 task_id，错误历史终态可解锁当前任务

定位：`apps/client/src/SourcePanel.tsx:184–191`，关联 `:111–120`。轮询在 `:139` 调用 accept 时传 expectedId，但 recover 没有传。

R3：当前 topic/source 上传已得到 queued task A（`1111…`），原 key 仍 pending；点击“仅查询原采集任务”，在正确的原 by-key URL 注入结构完全合法、同 topic/source 的历史 complete task B（`2222…`）。recover 在发 GET 前清空 job，没有保留并核对已有 A 身份，随后 accept 删除该 key、显示可检索、触发事实变更，并允许下一次新提交。

`R3.json` 实际证据：

- knownTask=A，responseTask=B；originalKey 非空，retainedKey=null。
- factsChanged=1，searchableHeading=true，newSubmitEnabled=true。
- 原断言：`expected undefined to be 'source-…'`，`adversarial-final.log`。

影响：对语法合法但任务身份错误/陈旧的响应未拒绝，已知在途任务被无关终态解除锁。这里不声称真实后端会把 by-key 映射错；这是用户指定“旧结果不得解锁 / 无效响应拒绝”的故障注入边界。完全未知的首次提交本就没有可核对 UUID；发现仅适用于本会话已经获得任务身份的情况。正常跨 topic/unmount/取消后的迟到响应已有 Requests/stop 防护，独立探针通过，没有把本项误称为已证实跨租户泄漏。

建议返工目标：按 topic/key 保留已知 task_id，所有恢复/轮询入口一致核对，身份错配应保留原锁并明确拒绝。复核者未改实现。

## 实际执行结果

环境 macOS arm64，Node v24.22.2，npm 11.19.1；未安装任何依赖。

|执行|结果|证据|
|---|---|---|
|作者全量 npm test|exit 0，11 文件 / 114 测试通过|npm-test.log|
|作者 build（含 tsc --noEmit）|exit 0，Vite 34 modules，产物在本临时目录 dist|npm-build.log|
|独立攻击性测试最终运行|exit 1，34 项：31 通过、3 失败；R1/R2 为同一缺陷两种路径，R3 为第二缺陷|adversarial-final.log、adversarial.test.tsx|
|独立攻击性第一次有效运行|exit 1，30 项：27 通过、3 失败，同样 R1/R2/R3|adversarial-third.log|
|独立 harness 前两次启动|exit 1，0 断言执行；setup 路径/文件允许列表问题|adversarial-first.log、adversarial-second.log|

不把 harness 失败算作产品缺陷。第一次 mergeConfig 把原相对 setupFiles 与临时绝对 setupFiles 数组合并，找不到临时 src/test-setup；第二次改为覆盖后外部 repo 路径仍被 FS 约束；最终仅在独立配置加入两个明确目录的 server.fs.allow 后正常运行。Vite 的临时配置 CJS/未来 native loader 提示保留，未抑制。构建 outDir 在 project root 外的提示保留，预期行为。独立失败测试没有改成“观察到缺陷即通过”，保留应满足的断言及失败退出码。

精确运行命令：

```sh
# cwd /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH npm test > /private/tmp/vka-dev014-review-ui/npm-test.log 2>&1
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH npm run build -- --outDir /private/tmp/vka-dev014-review-ui/dist > /private/tmp/vka-dev014-review-ui/npm-build.log 2>&1

# cwd /private/tmp/vka-dev014-review-ui
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/node_modules/.bin/vitest run --config /private/tmp/vka-dev014-review-ui/vitest.config.ts > /private/tmp/vka-dev014-review-ui/adversarial-final.log 2>&1
```

前三次探针使用相同 Vitest 命令，日志依次为 adversarial-first/second/third.log；临时配置的前两次修正已说明。可直接用最终配置复现。临时 node_modules 是指向 repo 现有 apps/client/node_modules 的符号链接；setupFiles 为 repo 既有 test-setup.ts；React 插件/依赖与作者一致。所有 fetch 为 jsdom stub，未发起真实业务 HTTP。

## 重点边界核对

|重点|结论与证据|
|---|---|
|默认 local_only，精确 host、TTL、明确同意|源码与作者用例通过；未发现自动授权/追加子域/自动搜索。自然到期、显式端口、IP/userinfo/片段等拒绝已复跑。独立 false network_authorized + 未来期限仍不能提交。|
|授权写入 unknown 后必须 GET 核对|作者测试通过；独立 GET404 仍禁用提交且不重复 policy POST。|
|原始二进制与 auth/logout/Abort|作者 Api 12 项含四种媒体原 Blob 身份、0/255/CRLF 字节读取对比、头部/路径、timeout、401、single-inflight、20MiB 边界；独立 binary JSON decode 中 dispose 丢弃迟到数据通过。不把模拟传输称真实浏览器 HTTP。|
|原 key 锁与主题隔离|404 保留、禁用手工替换 pending key、跨主题迟到 complete 不清任一 topic key、卸载/切回保留 key 均通过；已知任务恢复身份缺口见 F2。|
|串行轮询、退避与取消|作者串行/退避/5失败停查通过；独立 300 次上限、同步重复提交/同步重复取消保护通过；取消 abort 在途 GET 后迟到 complete 不通知/不清锁通过；重复取消见 F1。|
|采集成功不等于可检索|作者 index_queued/running、failed/stale 与 cancelled/lease_expired 终态测试通过；独立四种非成功 index state 不通知通过。complete 须子索引 succeeded/result_current，且拒绝错误 scope。|
|溯源与旧版本|只请求指定 source/version 元数据、不取 blob，React 文本显示标题。作者与独立测试均证明先清元数据、404清空、错版本拒绝、恶意标题不生成 img；源切换 abort/迟到忽略见作者测试。|
|响应拒绝|精确 envelope/字段、数值/枚举/hash/ID检查通过；独立 NaN/Infinity/额外字段/空 inputs/矛盾 phase/初始 POST 错 source list 均保留锁。合法结构的旧 task 身份例外见 F2。不宣称已穷尽所有畸形输入。|
|中文小屏 UX|只完成 JSX/CSS 静态检查：中文限制/恢复/取消/索引反馈、标签关联、details、flex-wrap、min-width:0、长 hash/URL/key 折行、小屏单列规则存在。jsdom 无布局，不能签收触控、焦点、裁切、换行或视觉可用性；真实浏览器最终由主协调者做。|

后端契约只读核对：policy 公开字段、固定预算、二进制上传路径/20MiB MIME、cancel 空 body、原 key/UUID 查询、provenance 必传 version 与 public projection 一致；source_jobs._public 把成功子索引映为 complete/index_stale，非成功映为 index_*，prepare_index 同事务绑定 result_import_id；来源查询当前未删版本且成功索引。SourceReceipt 的 Literal 仍宽列孤立 succeeded，UI 刻意拒绝；静态生产成功分支有子索引绑定，不将宽 Literal 独自记为已证实生产 bug。SQL事务/授权时钟/真实 PG 及 Worker 由其他独立复核者负责，本回执不替其签收。

## 冻结 SHA-256

8 个前端文件与作者回执哈希逐一相同，复核开始/结束一致；两个必要后端文件开始/结束也一致。清单在 source-sha256-before.json 与 source-sha256-after.json。

|文件（repo 相对路径）|SHA-256|
|---|---|
|apps/client/src/SourcePanel.tsx|aad0dde21bc0006e8a319b186250b4c793ed136733d2bec4aaba22e03f18c19c|
|apps/client/src/source-contracts.ts|0b99a8d1b249dffa60a26d4c467a67678c88932fda7cb7024de920925bf7050a|
|apps/client/src/source.test.tsx|5c7125d78e20845a62021d41188e5d31f36a6e139847b7a3f930bf09170c72e2|
|apps/client/src/api.ts|0043aea54ec08b90e815d4b07655dde88a2478c819100fa6e6478023e81e26f8|
|apps/client/src/api.test.ts|735a76cfa4be3edc15a917791e25922f79d6c28682e8ffaaf6aa96adfd21de9a|
|apps/client/src/Workspace.tsx|b3c2307933d134eb7400c2697670f469263e513f184d3bbfd3db2e129aee6284|
|apps/client/src/App.tsx|454bbfe49b9ecea610cfdcfbc20a142bccebf5c30778f7d0442ec6d9b9566b4d|
|apps/client/src/styles.css|53d0f236e9c911ab1cff0ffcdc862ee85f8d5b32b5c9d14e7dfde204489f6e97|
|apps/api/vka_api/source_routes.py|21954cc104ee46278178f0124c43368c13ede6a752b55e5f9bc5b201daa57e84|
|packages/core/vka_core/source_jobs.py|d05f9228ba770f3ed5cc547bbce67a9e698b8cd35f08715b9b133430c0e2df8a|

AGENTS/CONTRIBUTING 也稳定。共享 docs/tasks/DEV-014.md 在复核期间有外部更新（现已读 v0.4.0 集成进展与参与表），前/后 SHA 见 JSON；不是本复核写入，不声称整仓无人并行修改。

## 交接界限

独立新增探针 34 项均为合成 fixture + fetch stub + jsdom；fake timers 加速轮询。没有 PG、真实 DNS/公网抓取、PDF 实际解析、模型/供应商、浏览器截图、真移动端或真实 HTTP 上传；没有宣称完成这些验收。不修改来源任务票、BM 或依赖，也未替作者修代码。

初报 FIRST-FINDINGS.md、原始失败日志、最终失败探针、R1/R2/R3 JSON、前后 SHA、构建 dist 全部保留。下一步由作者修 F1/F2，提供新冻结 SHA/回执；复核应使用原探针验证转绿，再由主协调者完成真实浏览器与后端集成，不以 114 基线通过替代缺陷修复。
