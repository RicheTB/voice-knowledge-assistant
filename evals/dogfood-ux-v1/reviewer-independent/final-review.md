# DEV-031 最终独立复验签收

结论：当前六个产品 TSX 与 styles.css 的源码审查、授权范围内定向测试通过；原 DST P2 和新增 chat 提示测试的多 alert 歧义均已关闭，无未解决的独立审查发现。此签收不替代主的新构建浏览器验收与正常重开结果。

以当前工作区文件为准。测试前 final-before.sha256 与测试后 final-product.sha256 完全一致。主全前端 458 通过及真实基线流程属于主报告，未计入下列独立执行数量。

## 本轮精确结果

|实际执行|通过|失败|
|---|---:|---:|
|独立 expiry-fix1，America/New_York|7|0|
|同一独立 expiry-fix1，Asia/Shanghai|7|0|
|独立 research-fix2，Asia/Shanghai|15|0|
|当前 research.test.tsx|106|0|
|当前 chat.test.tsx|13|0|
|当前 workspace-experience.test.tsx|3|0|

共 151 次测试执行全部通过、三个命令退出码均 0；去除时区重复后 144 个不同用例，其中 reviewer 独立 22 个、现有/主测试 122 个。不重复累加之前轮次或主 458 项。本轮无失败尝试。

DST 独立复验覆盖实际保存 payload 与可用性：1h/24h/7d 绝对 minute instant，纽约回拨重复小时正确保存 06:30:00Z；实际到期说明含时区，快捷零自动 POST，不改预算/数据勾选/同意；手工修改替换旧 instant，清空或过去时间既禁用保存也阻止直接 form submit。

Research/Chat 独立 15 项覆盖：pending→complete 通知；最新 callback 与同挂载周期 run 去重；解码在途跨 topic 取消及迟到通知过滤；非法/错 topic/错 response/queued/stale 不通知；取消与完成竞争；真实 Workspace research/chat 接线刷新 sources、30 秒无读取循环及额外付费回答；精确 grant_scope_denied 固定引导及未知码通用失败、不扩大授权、不自动重发。

当前 chat 新用例已经改为按目标提示文本定位，实际 13/13 通过；原多 alert 测试门禁失败关闭。原始失败日志与 fixture 原件保留，未改写为成功。去重仍是当前组件挂载周期内按 run_id；重新进入视图的有限刷新不算循环，不宣称 session 永久去重。

## 实际命令与日志

工作目录 /Users/zyb/Desktop/mcp/voice-knowledge-assistant；Node 24.22.2 / Vitest 5.1.0 / jsdom / mock fetch / 定向 fake timers。

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=America/New_York node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/vitest.config.mts --configLoader runner evals/dogfood-ux-v1/reviewer-independent/expiry-fix1.test.tsx --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/final-dst-new-york.log 2>&1
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=Asia/Shanghai node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/vitest.config.mts --configLoader runner evals/dogfood-ux-v1/reviewer-independent/expiry-fix1.test.tsx --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/final-dst-shanghai.log 2>&1
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=Asia/Shanghai node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/fix2.config.mts --configLoader runner --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/final-research-chat.log 2>&1
```

## 当前产品 SHA256

|文件（apps/client/src/）|SHA256|
|---|---|
|App.tsx|7e791cf363b121e6f7c84f2a4cd3c1d9a1e4ea7afafd221532450c3c01414b67|
|ChatSettings.tsx|f9546b0dd680b1f908d7d368f1a298b99be1ef43b5f0a5a72c626d4baccf3211|
|SourcePanel.tsx|500dca6fdfe5188c524d72f46fcbca5edeca0c8642e38fba149e999be56d0687|
|Workspace.tsx|cafd9e80c7ae2b1d0b1cc5443fd56c0f9a38318b7fd26d5402e6e4efe43c412a|
|ChatPanel.tsx|e089ac0cdb37c789c81a1e0c7d0414c73e680618a9b046f43885bc45812655a9|
|ResearchPanel.tsx|42a211cefb45f3508900199cac5a9b559116c3cd623c26c6aadc461311e72799|
|styles.css|d0ac3b6ad7a61bca3748511f67f12ca249efe8397d6768053be14550d10c1789|

机器可核对清单 final-product.sha256，实际测试文件摘要 final-test.sha256。产品 hash 与 fix2 相同；当前 chat 测试修改另有摘要。既有轮询/高级折叠/旧检索清除/上传跳转源码审查结论沿用相同 hash 证据，不声称本轮重跑全部测试。

本轮只写 reviewer-independent 证据；未修改产品、主测试、Git 或 BM；未 build、联网、后端大套、浏览器、PG 或执行/转派 DEV015 探针。正常重开、最终新构建视觉/操作验收由主提供，不作未观察的完成声明。
