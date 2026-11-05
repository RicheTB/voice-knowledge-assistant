# DEV032 独立复核补充签收

2026-11-06：**原 P1 已关闭，签收本报告列出的 Memory 与此前 Jobs 产品 hash。** 原 `REPORT.md` 与 `memory-before.log` 原件保留；本报告更新最终结论，不覆盖历史失败。

主将 MemoryScope 的个人 key 改为 `profile`，主题 key 改为带 `topic:` 前缀的主题 ID。两者不相交；主题 `personal` 切个人范围会卸载旧状态、取消旧请求并读取 profile。原两条反例现均通过：旧主题正文不展示，旧删除确认不再产生个人范围 POST。

未修改原 reviewer 测试。复跑原 **9 项 Memory：9 passed / 0 failed / 0 skipped，exit 0，无未处理异常**，日志 `memory-fix2.log`。reviewer 测试及导入产品 typecheck 再次 exit 0，日志 `typecheck-fix2.log`。Jobs 与相关共享实现 hash 均未变化，沿用此前 7 项通过，本轮未重跑。独立唯一场景总计仍为 **16 项通过**，不累加重跑次数，不纳入作者测试或主真实浏览器/PG结果。

|签收文件|SHA-256|
|---|---|
|apps/client/src/MemoryPanel.tsx|805d736e34402b144f08e32279b16514f74e71b1902e70b74dd6f5b3fd91c200|
|apps/client/src/Jobs.tsx|5f1fb07be9be61995f3c12dee59aeab33eb936ff099b215e4f1ae698086a65d5|

分支 `task/DEV-032-recovery-bugs`，HEAD/基线仍为 `537c8a47de6802f52e0caf07cf1dd3a17c2f1ad0`；签收针对工作树文件 hash。完整文件与日志摘要见 `fix2-sha256.txt`。原测试 hash 和失败日志 hash 与首次 `evidence-sha256.txt` 一致。

执行环境 Node v24.22.2 / Vitest 5.1.0 / jsdom，cwd `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`：

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH apps/client/node_modules/.bin/vitest run --config evals/recovery-bugs-v1/reviewer-independent/vitest.config.ts evals/recovery-bugs-v1/reviewer-independent/memory-independent.test.tsx > evals/recovery-bugs-v1/reviewer-independent/memory-fix2.log 2>&1
# exit 0; 9 passed
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH apps/client/node_modules/.bin/tsc --noEmit -p evals/recovery-bugs-v1/reviewer-independent/tsconfig.json > evals/recovery-bugs-v1/reviewer-independent/typecheck-fix2.log 2>&1
# exit 0
```

本轮仅写 reviewer 新日志、摘要与补充报告；未改产品/作者测试/Git/BM，未运行 PG/browser/build/安装/联网/DEV015 探针。`node_modules` symlink 与 `cache/` 继续排除提交。独立复核在上述 hash 范围无剩余阻断；主最终实际页面验证及整票发布验收仍由主记录。
