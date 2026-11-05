# DEV034 Fix2 独立复核

**限定签收通过**：原 P2 的独立门禁反例在下列冻结源码上通过。原报告与首轮失败日志保留；此结论不扩大为全产品或全部异常路径验收。

原门禁测试未修改：合法首屏 50 条、有游标后，刷新返回 `messages: null`，断言旧“加载更多历史”不可见；此次通过。原第五项是确认旧缺陷存在的诊断测试，完整原文件已另存 `reviewer-original.test.tsx`，其旧断言及 `reviewer-run-03.log` 保留。当前第五项改为验证修复后的完整路径：首屏失败时没有旧分页按钮、发送禁用、没有后续页请求；重新取得有效首屏后再加载第 51 条，同时保留第 1 条，且全程无 POST。没有放宽原门禁断言。

运行 `reviewer-vitest.config.mjs` 指定的独立测试，Node 24.22.2 / 现有 client node_modules：**5 passed / 5**，原始结果 `reviewer-fix2-run.log`。其余检查覆盖 null/跨主题/错误会话/后退游标、合法满 50 分页和创建未知结果不自动重放；均为模拟回执，未复跑主官方测试或全量套件。

冻结 SHA-256（测试前后相同）：

- `apps/client/src/ChatPanel.tsx`: `1e382175e579712626205480165cc8170b435296d3bf562f92a6b9bad6b6480e`
- `apps/client/src/conversation-contracts.ts`: `6d67399701759b02a24e5fa3945dea6c7f307497beaeb35c5bddd97fba0368e9`
- 保存的首轮独立测试 `reviewer-original.test.tsx`: `e2f7f67650320caeb00e4932285e2744f516d4e0884b7f32e28918b12ab061eb`
- 修复后独立测试 `reviewer-independent.test.tsx`: `53f537313a0a9c34a6892644a634e83ac825220f287755ab1b57729d542b83f1`

命令（工作目录 `evals/chat-read-recovery-v1`）：`PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH ../../apps/client/node_modules/.bin/vitest run --config reviewer-vitest.config.mjs --maxWorkers=1 --no-file-parallelism`。未运行 PG、浏览器、网络、安装、构建、Git、BM 或 DEV015 探针，未修改产品源码。
