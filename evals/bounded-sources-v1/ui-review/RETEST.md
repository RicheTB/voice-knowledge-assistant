# DEV014 UI F1/F2 独立定点复验

**结论：F1/F2 在 Dewey 冻结快照上独立复验通过，可关闭这两项 P2。** 不替代主协调者对最终代码的真实浏览器和整体集成签收。原 REVIEW.md 保留为原快照的有效失败记录，本文件单独记录修复后结论。

时间：2026-11-05T05:59:33Z（末次执行/快照核对）。独立复核上下文 Planck；返工作者 Dewey，任务票登记调用 `01a1aa42-11d5-7d31-bb2b-8b738eed2276`。未派生、未用 thread messaging。

已读返工回执 `/private/tmp/vka-dev014-ui-fixes/RECEIPT.md`（冻结时间 05:56:27Z），重新核对 AGENTS/CONTRIBUTING 与 DEV014 v0.5.0 进展。只在原两项 P2 和用户指定的 Api 生命周期、cancel false、完全未知首次恢复边界内复验，未作广泛扩展。没有修改 repo 源码、依赖、原红报告、原探针或原结果；无 git/BM/PG/供应商/真实外网/浏览器操作。

## 精确快照

4 个返工文件 SHA 与 Dewey 清单一致，并与其 frozen/ 副本逐字一致；另 4 个只读前端文件与初审及作者清单一致。复验前后 8 文件 SHA 均一致。

|repo 相对路径|复验 SHA-256|
|---|---|
|apps/client/src/SourcePanel.tsx|a464dd610ebd1dc503d47d1dfe7fac903bde7d413b9009c67f3a84b374de26d7|
|apps/client/src/api.ts|a36361584fa313e62bbf5605a5453c85f53dffb76b592a12428be28cd74737cb|
|apps/client/src/source.test.tsx|cd24d5927009d219cad8af22a3e9e0f419e8bdcee53c6a405990c42822d0ec44|
|apps/client/src/api.test.ts|89e3fac28617757f6bbb1500619878be80df8fed91803f0b65bfc22429595b55|
|apps/client/src/source-contracts.ts|0b99a8d1b249dffa60a26d4c467a67678c88932fda7cb7024de920925bf7050a|
|apps/client/src/Workspace.tsx|b3c2307933d134eb7400c2697670f469263e513f184d3bbfd3db2e129aee6284|
|apps/client/src/App.tsx|454bbfe49b9ecea610cfdcfbc20a142bccebf5c30778f7d0442ec6d9b9566b4d|
|apps/client/src/styles.css|53d0f236e9c911ab1cff0ffcdc862ee85f8d5b32b5c9d14e7dfde204489f6e97|

证据统一在 `/private/tmp/vka-dev014-review-ui/retest-f1f2/`：source-sha256-before/after.json、snapshot-checks.json、final-checks.json、author-RECEIPT.md；client-inputs-sha256.json 记录结束时全部 client/src、package/lock、构建配置输入；build-output-sha256.json 记录本次 dist。客户端输入的全量结束清单是快照索引，不冒称对这轮范围以外的输入作了全量变更审计。

源码差异也独立核对：作者 original/ 的 4 份旧文件哈希与初审清单相同；新 source.test/api.test 保留原全文前缀，仅追加用例，没有削弱既有断言。对应 *.review.diff 存在本次临时目录。

## 原红证据保全

复验前/后核验初审 evidence-sha256.json 的 15 项，加 manifest 自身共 16 个原证据文件，全部未变。含 REVIEW.md、FIRST-FINDINGS.md、原 adversarial.test.tsx/config、原 4 个探针启动/失败日志、原 npm 日志、R1/R2/R3.json 和前后源码 SHA 清单。证据见 original-evidence-before/after.json、final-checks.json。

原探针 SHA：`210b3aaf5afcb84c00fb0da93eaea24b9ae0fabf43a08670c34c8312a8eefc00`。

原探针运行时会主动写绝对路径 R1/R2/R3.json，因此没有直接在原目录运行。复制到 retest-f1f2，仅替换证据输出目录前缀；所有测试代码、输入与断言保持不变，反向替换逐字相等已验证。配置复制后只改 root/allow/cache 路径，继续使用原现有依赖与 setup。原红日志没有覆盖或改绿；本次绿色日志为 original34.log。本轮未重新执行旧源码红基线；Dewey 提交的旧源码复现是作者证据，与本轮独立结果明确分开。

## 实际独立执行

环境仍为现有 macOS arm64 / Node v24.22.2 / npm 11.19.1，未安装依赖。

|执行|独立结果|本次证据|
|---|---|---|
|原 34 项断言重放|exit 0，34/34，0 失败|original34.log|
|全量 npm test|exit 0，11 文件 / 125 项通过|npm-test.log|
|build，含 tsc --noEmit|exit 0，34 modules|npm-build.log、dist/|
|限定生命周期独立探针|exit 0，7/7，0 失败|lifecycle.test.tsx、lifecycle.log|

精确命令：

```sh
# cwd /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH npm test > /private/tmp/vka-dev014-review-ui/retest-f1f2/npm-test.log 2>&1
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH npm run build -- --outDir /private/tmp/vka-dev014-review-ui/retest-f1f2/dist > /private/tmp/vka-dev014-review-ui/retest-f1f2/npm-build.log 2>&1

# cwd /private/tmp/vka-dev014-review-ui/retest-f1f2
# 当时目录仅有复制的原34探针；之后才新增 lifecycle.test.tsx。
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/node_modules/.bin/vitest run --config /private/tmp/vka-dev014-review-ui/retest-f1f2/vitest.config.ts > /private/tmp/vka-dev014-review-ui/retest-f1f2/original34.log 2>&1
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/node_modules/.bin/vitest run lifecycle.test.tsx --config /private/tmp/vka-dev014-review-ui/retest-f1f2/vitest.config.ts > /private/tmp/vka-dev014-review-ui/retest-f1f2/lifecycle.log 2>&1
```

今后若只重放原34，在第三条 `vitest run` 后添加 `adversarial.test.tsx` 过滤；不要覆盖本轮日志。所有 4 个进程退出码均由执行工具观察为 0，记录于 execution-results.json。外部 outDir 与临时 Vite 配置的 CJS/native-loader 提示保留，无产品失败或被忽略的断言。

## F1/F2 修复判定及边界

- **F1 原探针 R1/R2 转绿**：未知取消和已确认待终态两条路径均只有 1 个 cancel POST，按钮 disabled；原 pending key 保留。新 R1/R2 JSON 在 retest-f1f2，与原红目录隔离。
- **F2 原探针 R3 转绿**：已知 A 的原 key GET 返回错误历史 B 后，原 key 仍保留、factsChanged=0、无可检索标题、新提交仍禁用。新 R3.json 可直接对照原红结果。
- 源码按 Api 会话内 topic→key 保存 UUID/cancelRequested，rememberCollectionTask 先核验身份再允许展示/解锁；终态调用 finish 保留 UUID、清除对应取消标记。不是依赖容易在 recover 清空的展示 job。
- cancel 请求发出前同步置位，入口和按钮均保护；响应 true/false/unknown 都不释放取消标记。仅匹配 key/UUID 的明确终态解除。已确认 true/false 仍可轮询 GET；unknown 停自动查询、供用户显式 GET 恢复。
- **新增独立 3 条参数探针**：true/false/unknown 取消后实际卸载/重挂，GET queued 后仍不能重取消；错误 UUID complete 不解锁、不释放标记；正确 UUID complete 才解锁并通知一次。false 路径另外推进 2 秒，证明实际有 GET task 轮询且保留取消标记。每条总共仅上传和取消 2 次 mutation。
- **新增独立 2 条参数探针**：cancel 在途时 dispose 或401，signal 已 abort、Api 身份/取消/key 清空；迟到 cancelled:false 不复活；关闭的 Api 三个新写方法均拒绝，新 Api 可独立建立状态。
- **新增独立 1 条完全未知探针**：首次上传丢回执未绑定 UUID；跨 remount 后 GET404 保留原 key，再 GET 同一原 key 才首次绑定 UUID，全程未重发上传。
- **新增独立 1 条隔离探针**：另一 topic/另一 key 即便同 UUID 也独立取消；错 UUID finish 拒绝；匹配终态只释放对应标记，其他两项保持；结束后身份仍不能换成旧任务。
- 本轮 125 全量实际包含作者追加的 11 项，覆盖 UI 跨主题/重挂、取消 false/true/unknown、取消在途卸载、错历史终态重复拒绝、未知首提交学习 UUID 后错轮询拒绝，以及 Api topic/key 隔离、dispose/401 清理。这些是本轮亲自执行的回归，不仅引用作者声称通过。

未发现本限定返工范围的剩余阻断。原 114 项到当前 125 项全量回归已执行；用户要求的会话状态跨 remount/dispose 一致性与 cancel false 恢复已独立补查。

## 签收界限

F1/F2 可按上述精确 SHA 关闭。34+125+7 都是合成 fixture / fetch stub / jsdom（部分 fake timers），不证明实际后端取消、真实 HTTP/PG、PDF、模型/外网或中文小屏布局。没有继续广搜；原报告保持不变。

主协调者应重建同一冻结源码并在真实浏览器验最终代码；本次产物 JS 为 `index-Dq3KG1pi.js`、CSS 为 `index-BREMtj6d.css`，实际字节 hash 见 build-output-sha256.json。主构建产物如不同，应以源码与构建输入/环境核验，不能沿用修复前页面的浏览器结论。
