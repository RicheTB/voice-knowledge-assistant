# DEV014 UI F1/F2 定点返工回执

状态：**源码已冻结；作者验证完成，待原 reviewer 独立复验及主协调者最终签收。**

冻结时间：2026-11-05T05:56:27.485334+00:00。repo：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。本上下文为限定前端返工实现者；未派生子 Agent，未调用 thread messaging 或通知其他成员。

## 范围与修复

先读 AGENTS v0.3.0、CONTRIBUTING v0.5.0、README、ARCHITECTURE、docs/tasks/DEV-014.md v0.4.0、原 REVIEW 和作者 RECEIPT。用户本次白名单优先，实际源码写集仅 SourcePanel.tsx、api.ts、source.test.tsx、api.test.ts；其他文件只读。未执行 Git、BM、全局配置、依赖安装、后端/浏览器启动。证据与构建产物均在本临时目录。

- **F1**：Api 私有内存按 topic/key 绑定 task UUID 与 cancelRequested。发送 cancel POST 前同步置位，true、false、未知/无效回执均不会释放；按钮和调用入口同时保护。跨主题/卸载保留；只在相同 key 且 UUID 匹配的明确采集/索引终态释放取消标记。dispose（含现有401退出路径）清空全部状态且禁止重新写入。未知取消仍停止自动查询，须显式 GET 原任务；确认 true/false 后沿用现有轮询，不改变请求协议。
- **F2**：已知 UUID 按 topic/key 保存在 Api，终态后仍保留身份直到 dispose。submit/recover/poll 的统一 accept 在展示、解锁和 factsChanged 前核对已知身份；轮询还核对 URL 对应 UUID。错误历史合法终态不清 key、不释放取消标记、不触发 factsChanged。recover 清空当前 job 不影响身份。完全未知首提交仍可按原 key GET 恢复并首次绑定 UUID。
- 聊天/导入的 Requests、transport、timeout 和业务代码未修改；原 source/api 测试内容逐字保留，仅追加 11 项（UI 8、Api 3），现 source 43、Api 15。

## 验证与原失败

环境：现有 Node v24.22.2 / npm 11.19.1 / macOS arm64；PATH 前置 `/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin`，使用现有 node_modules。

| 运行 | 结果 | 日志 |
|---|---|---|
| 修复前源码副本 + 独立原34探针 | exit 1；31通过/3失败，原 R1/R2/R3 | adversarial-original-baseline.log |
| 修复前源码副本 + 新增6条核心行为回归 | exit 1；6条均失败，37项未选 | regressions-original-baseline.log |
| 修复后 source/api 定向 | exit 0；58/58 | source-api-first.log |
| 最终 npm test | exit 0；11文件/125测试全部通过 | npm-test-final.log |
| 最终 npm run build（含 tsc --noEmit） | exit 0；34 modules | npm-build-final.log |
| 最终独立34项作者重放 | exit 0；34/34 | adversarial-final.log |

原 R1/R2 为重复取消 POST 数 `expected 2 to be 1`；原 R3 为错误历史终态删除原 pending key，`expected undefined to be source-…`。干净旧基线重放使用 baseline-repo 中原始 SourcePanel/api 快照，其他必要源码复制只读原件；baseline-probe 原探针只替换 ROOT 路径，没有修改断言。新六条回归在旧实现直接观察取消按钮错误可用、错误历史终态被接受，未依赖缺失新方法制造失败。

新增覆盖：取消 true/false/unknown 后重复点击、GET恢复清空job、跨主题/重挂；另一主题同UUID独立取消；取消在途卸载/迟到回执；已知任务重复错UUID终态在当前面板/切主题/重挂均拒绝，正确终态才解锁；终态后保留身份；未知首提交学习UUID后拒绝错UUID轮询；topic/key隔离；dispose/401清空、迟到响应不复活、新会话无旧状态。

首次原探针复制运行时，临时备份命名意外匹配 `*.test.tsx`，因此除了真实三条产品失败还有一个备份文件 import suite 错误（adversarial-before.log）；将备份移入 original/ 后消除。紧接着一次探针已读到修复，日志明确命名 adversarial-first-after.log，未冒称红基线。随后独立 baseline-repo/probe 得到上述无 harness 错误的31/3结果。第一次 typecheck 报新增测试的三处 RequestInfo 路径类型问题，已用 String(path) 修正，最终完整 build 通过；原失败日志保留。

独立原目录全程只读。scope-verification.json 的24项检查全部通过，包含原两份测试全文前缀保留、原 review 目录文件哈希不变、复制探针/配置仅 ROOT 路径替换、另外四个前端只读文件不变。reference/ 保存原 REVIEW、作者回执、原失败日志和原 R1/R2/R3；baseline-probe/R*.json 为本次旧实现复现，顶层 R*.json 为修复后重放。

## 复跑命令

以下命令均使用上述 PATH，不安装依赖。

```sh
# cwd /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client
npm test > /private/tmp/vka-dev014-ui-fixes/npm-test-final.log 2>&1
npm run build -- --outDir /private/tmp/vka-dev014-ui-fixes/dist > /private/tmp/vka-dev014-ui-fixes/npm-build-final.log 2>&1

# cwd /private/tmp/vka-dev014-ui-fixes
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/node_modules/.bin/vitest run --config /private/tmp/vka-dev014-ui-fixes/vitest.config.ts > /private/tmp/vka-dev014-ui-fixes/adversarial-final.log 2>&1

# cwd /private/tmp/vka-dev014-ui-fixes/baseline-probe（原源码红基线）
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/node_modules/.bin/vitest run --config /private/tmp/vka-dev014-ui-fixes/baseline-probe/vitest.config.ts > /private/tmp/vka-dev014-ui-fixes/adversarial-original-baseline.log 2>&1

# cwd /private/tmp/vka-dev014-ui-fixes/baseline-repo/apps/client（新增核心回归红基线）
npm test -- src/source.test.tsx -t 'cancel (true|false|unknown) stays|known UUID rejects' > /private/tmp/vka-dev014-ui-fixes/regressions-original-baseline.log 2>&1
```

Vite 外部 outDir 提示与临时独立配置的 CJS/native-loader 提示保留，未抑制。执行退出码见 execution-results.json。

## 冻结 SHA-256

前四行为本次写集，后四行只读且与原作者/复核 SHA 相同。source-sha256.json、frozen/精确源码、四份 .patch 和 original/ 原件可用于重验或由主协调者审核回退；不执行破坏性回滚。

| 文件 | SHA-256 |
|---|---|
| `apps/client/src/SourcePanel.tsx` | `a464dd610ebd1dc503d47d1dfe7fac903bde7d413b9009c67f3a84b374de26d7` |
| `apps/client/src/api.ts` | `a36361584fa313e62bbf5605a5453c85f53dffb76b592a12428be28cd74737cb` |
| `apps/client/src/source.test.tsx` | `cd24d5927009d219cad8af22a3e9e0f419e8bdcee53c6a405990c42822d0ec44` |
| `apps/client/src/api.test.ts` | `89e3fac28617757f6bbb1500619878be80df8fed91803f0b65bfc22429595b55` |
| `apps/client/src/source-contracts.ts` | `0b99a8d1b249dffa60a26d4c467a67678c88932fda7cb7024de920925bf7050a` |
| `apps/client/src/Workspace.tsx` | `b3c2307933d134eb7400c2697670f469263e513f184d3bbfd3db2e129aee6284` |
| `apps/client/src/App.tsx` | `454bbfe49b9ecea610cfdcfbc20a142bccebf5c30778f7d0442ec6d9b9566b4d` |
| `apps/client/src/styles.css` | `53d0f236e9c911ab1cff0ffcdc862ee85f8d5b32b5c9d14e7dfde204489f6e97` |

## 交接

125项及独立34项均为作者执行的合成 fixture/fetch stub/jsdom 验证；34项全绿不是原 reviewer 的独立签收。没有真实 HTTP/PG、外网、PDF解析、模型或浏览器布局验收。请主协调者对照本次冻结 SHA，请原 reviewer 使用原探针独立复验，再完成浏览器最终主验。此次无需后端/浏览器启动，未改共享任务票或通知其他成员。DEV014整体仍未由本回执标 done。
