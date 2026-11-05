# DEV034 独立产品审查

结论：**暂不签收**。发现一项历史恢复缺陷；以下只针对冻结的两份源码和列出的独立反例，不代表全产品验收。

## P2：首屏历史刷新失败后可用旧游标绕过恢复门禁

位置：`apps/client/src/ChatPanel.tsx` 的 `loadHistory`。无 cursor 刷新时清空 history 并将 historyReady 置 false，但没有清空旧的 `after`。如果该次首屏回执无效或读取失败，旧的“加载更多历史”仍可点击；后续页有效时，代码把该页追加到空列表并把 historyReady 设为 true。

独立 UI 反例：先返回合法首屏 50 条、游标 50；点击“刷新历史”，返回 `messages: null`，页面提示格式错误；再点残留的“加载更多历史”，服务端返回 seq 51、无后续页。界面仅显示第 51 条、缺少第 1～50 条，但输入问题后发送按钮重新启用。此结论只证明界面历史缺页与客户端门禁可绕过，未证明服务端上下文缺失或发生外发。建议在首屏刷新开始时清掉游标，且仅在有效首屏已建立时允许后续页恢复；补回归覆盖失败后不得以旧游标解锁、有效首屏恢复后正常翻页。

## 执行与证据

- 独立测试：`reviewer-independent.test.tsx`，配置 `reviewer-vitest.config.mjs`；`reviewer-run-03.log` 记录 **4 passed / 1 failed**。失败项是上述门禁断言；另一个通过项明确复现仅剩第 51 条且发送按钮启用。
- 其余独立检查通过：契约层 null、跨 topic、错 conversation、目录/历史后退；UI 合法 50 条目录和 50 条历史翻页至第 51 条；创建回执身份错误后保留原 ID，刷新不自动重发 POST。回执与请求均为内存模拟，未连接真实服务。
- 对照 `chat_models.py`、`chat_routes.py`、`chat_store.py`：目录上限 50、以第 51 条决定下一页；HTTP 历史不接 limit 参数，store 默认 50，下一页序号取本页末项。模型中 History 最大 100 不改变此 HTTP 入口固定默认 50。
- 执行方式：在 `evals/chat-read-recovery-v1` 目录，用现有 Node 24.22.2 加 `../../apps/client/node_modules/.bin/vitest run --config reviewer-vitest.config.mjs --maxWorkers=1 --no-file-parallelism`，输出见 `reviewer-run-03.log`。最初四项执行见 `reviewer-run-01.log`；`reviewer-run-02.log` 为追加观察用例时路径写错后的旧四项重跑，不代表五项执行。
- 原相关日志 `main-related-01.log` 显示 58 pass / 1 fail，失败文件是 `chat.test.tsx`；用户说明主已将其旧分页 fixture 改为真实满 50。未复跑主测试、未验证主修复或最终全量。

## 冻结对象与限制

本次测试前后 SHA-256 一致：

- `apps/client/src/ChatPanel.tsx`: `aac8acffbc3721621db590cdbafa65ecc9e1dbe20a8c63329417e8e35aa55ab2`
- `apps/client/src/conversation-contracts.ts`: `6d67399701759b02a24e5fa3945dea6c7f307497beaeb35c5bddd97fba0368e9`

未修改产品实现或主测试；未运行 PG、浏览器、网络、安装、构建、Git、BM 或 DEV015 探针。未运行 tsc 或完整套件。复核者非实现者；身份以实际调度记录为准。
