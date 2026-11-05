# DEV-031 独立复核

结论：发现 1 项 P2（快捷到期时间在 DST 回拨重复小时解析错误），建议修复后复核。不宣称全票验收通过。其余本次实际覆盖路径未发现新增阻断问题。

审查基线：用户指定 task/DEV-031-dogfood-ux / 0450c6523f84d8dd81e37b9973094b92d447ddbd；审查当前文件和 `git diff 0450c652 -- apps/client/src`，不是已构建浏览器版本。已读 AGENTS、CONTRIBUTING、README、ARCHITECTURE、docs/tasks/DEV-031。未使用原有未跟踪 pytest 目录。未运行 PG、浏览器、build、后端、联网、DEV015 探针，未修改产品源码、Git 状态或 BM。所有交付文件在 reviewer-independent 下；本目录 node_modules 是指向已有前端依赖的链接，不安装依赖。

## P2：重复本地小时丢失时区偏移，“1 小时”可产生过去时间

位置：apps/client/src/ChatSettings.tsx:82–85；相关解析在 79、91 行。
源码 SHA256：20366a0a1f5786c7f204aed36c58fba4faf8ac71b4a5ed011afb57cdd6564adb。

复现：进程 TZ=America/New_York，时钟固定 2026-11-01T05:30:32Z（回拨前 01:30:32 EDT）。点击“1 小时”计算出 06:30:32Z（回拨后 01:30:32 EST），但格式化只保留 `2026-11-01T01:30`。`new Date(expires)`选择重复时刻的较早偏移，得到 05:30:00Z，距现在 -32000ms，未来时间校验失败。该时区回拨附近实际影响快捷期限；Asia/Shanghai 不受此反例影响。无隐式 POST，属于可用性/期限准确性问题，非越权授权。

建议：快捷选择保存对应的绝对时间，并让校验与最终提交使用同一 instant；手动编辑时重新处理本地时间歧义。或明确检测不等价的本地时间往返，要求用户选择无歧义时刻。保留显式保存、预算、数据勾选与同意门禁。不直接修改产品。

独立反例 `expiry-dst.test.tsx` 实际失败，完整日志 dst.log。该测试在上海时区通过，作为时区对照；失败没有被隐藏或改成通过。

## 实际命令与结果

全部从 /Users/zyb/Desktop/mcp/voice-knowledge-assistant 运行，已有 Node v24.22.2 / Vitest 5.1.0 / jsdom，mock fetch、fake timers。没有真实网络或浏览器交互。

首次（增加 DST 反例之前）：

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=Asia/Shanghai node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/vitest.config.mts > evals/dogfood-ux-v1/reviewer-independent/run.log 2>&1
```

退出码 0：9 文件、105 tests passed = 独立 9 + 现有 96。

DST 定向反例：

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=America/New_York node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/vitest.config.mts evals/dogfood-ux-v1/reviewer-independent/expiry-dst.test.tsx --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/dst.log 2>&1
```

退出码 1：1 test failed，实际 -32000，断言至少 3540000ms（允许分钟精度截断）。没有其他测试基础设施失败。

增加 DST 时区对照后的最终运行：

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=Asia/Shanghai node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/vitest.config.mts --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/final-shanghai.log 2>&1
```

退出码 0：10 文件、106 tests passed = 独立 10 + 现有 96。重复运行不累加覆盖数；另列纽约 1 次失败。既有 source、source-visibility、workspace-experience、chat-settings、import、search、jobs、session 共 8 文件；日志逐项保留名称。不借用主 Agent 99 项或作者 51 项计数。

## 独立覆盖边界

adversarial.test.tsx 新增 9 例：

- 响应头已到、JSON 解码未完成时反复 hidden/visible：不重叠请求，旧完成不发布，原 key 保留。
- 空 envelope、跨 topic 索引回执两例：invalid_response 永久停止本次自动查询，visibility 不复活，原 key 不释放。
- 解码期间取消回执丢失，再卸载/重挂载：迟到成功不通知，cancelRequested 和原 key 保留，只有一次取消 POST。
- 使用真实 SourcePanel + Workspace + Jobs（不 mock 子组件）：完成使 jobs GET 从 1 到 2，迟到解码 search 不恢复旧原文或 query，20 秒无刷新循环。外层事实回调为 2 次，分别来自 SourcePanel 完成和 Jobs 首见成功；有限、不是循环。唯一 POST 是用户显式搜索。
- 完整 TXT 提交在途时折叠，503 unknown 后重新展开：同一文件控件节点仍挂载、原 key 保留、提交禁用、只有原始一次 POST。
- 1h/24h/7d 三例：预算、数据类别、同意已填时点击快捷按钮仍零 POST；年末跨日/年目标与本地分钟转换匹配，预算不变、个人记忆未被选中。

expiry-dst.test.tsx 新增第 10 例：DST 重复小时反例，上海通过、纽约失败。

现有测试复跑补充验证首 500ms/后续 2s、300 次上限、5 次失败与 backoff、terminal/错误 task/404、取消 unknown、import/search/session 等；这些是既有覆盖，未包装成独立新用例。没有新增独立穷举所有 terminal phase、所有 HTTP 错误和所有 visibility 排列的保证。

静态检查：SourcePanel effect 依赖不含回调，receive/callback ref 避免 parent 刷新重建轮询；requests generation 与 transport abort 检查过滤迟到响应；Workspace key 重挂载 SearchPanel 并取消旧 requests。快捷按钮 type=button，chooseExpiry 不写预算、allowed、consent。窄屏 CSS 使用 display:contents 将 search-slot 排第二、source-panel 排第一；仅代码检查，没有浏览器布局、键盘焦点顺序或无障碍签收。

完整源码/现有测试 SHA256 见 source-sha256.txt；reviewed.diff 仅记录 tracked 前端差异（新测试通过直接读文件审查）。主要产品文件末尾 hash 与首轮结束读取值一致。真实旧 dist 基线、构建后浏览器复验、最终文档和发布由主负责。
