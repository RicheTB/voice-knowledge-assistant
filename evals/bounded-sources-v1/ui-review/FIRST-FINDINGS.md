# DEV014 UI 独立复核原生回执

结论：**暂不签收；已复现两项 P2 缺陷，源码未修改**。这是独立复核上下文，不是实现者；没有另派子 agent、没有使用 thread messaging。模型调用参数不可从本上下文核实，不虚构不同模型证明或调用 ID。

2026-11-05 首次缺陷报告；证据随后补齐。

1. **P2 取消结果未知或已确认但尚无终态时，可再次点击发出 cancel POST。** `SourcePanel.tsx` cancel 仅用 `inFlight` 阻止当次并发，完成后恢复 false，按钮仅按 busy 禁用。取消失败会提示“请仅查询原任务”，按钮仍能再次 POST；成功待终态同样如此。独立探针 R1/R2 均收到 2 次 POST，预期 1。并无自动重发；这是手动再次操作可重复发送，与冻结回执“一次 cancel / 取消未知仅查询”的约束不符。
2. **P2 已知任务按原 key 恢复时，不核对已有 task_id，历史终态可解锁该 key。** 首次提交获得 queued task A，原 key 保留；按原 key 查询返回格式合法、同 topic/source 的旧 complete task B，recover 调用 accept(value,key) 未传 expectedId，因此删除原 key、显示可检索并通知事实变更。轮询分支已有 expectedId 校验。探针 R3 观测 key 由原值变 undefined。此为合成错误响应防御缺口，不声称实际后端错误映射 key；完全未知提交无已知 UUID 可核对，不在本发现范围。

原始失败：`adversarial-third.log`（30 项：27 通过、3 失败，exit 1），失败探针保留在 `adversarial.test.tsx`。`adversarial-first.log` 和 `adversarial-second.log` 是临时目录 harness 启动失败，没有执行产品断言；修正了独立配置 setupFiles 合并与 server.fs.allow，无源码改动。

作者基线已实际复跑：`npm-test.log` 11 文件/114 全通过；`npm-build.log` typecheck + Vite build 通过。复核继续补充边界、精确命令和 SHA；这份回执不表示浏览器或后端验收。
