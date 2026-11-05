# DEV-026 Fix1 独立复核

结论：**限定通过**。原 P2 中“超时定时器尚未执行、读取回调先执行时仍接受已过期结果”的可复现路径已补截止检查；页面与文档也说明暂停可能延迟提示。本次未发现新的可确认阻塞性缺陷。原始发现及当时快照保留于 `reviewer-final.md`，不抹去历史。仅对下列 hash 代表的修复与证据签收，不代替主线程交付门禁。

`upload-file.ts:18-19,43-47` 在读开始时记录 performance 与 Date，并在接受 ArrayBuffer 前对两者任一达到 15 秒拒绝；`SourcePanel` 保留失败前无 key/POST、原主题及生命周期防护。新增 helper 测试分别模拟单调时钟、墙钟到期，组件测试模拟过期 load 先于 timeout 且无 POST、无 key；阅读相关测试，不把其当作本人运行。页面提示与 FIRST-TRIAL/ARCHITECTURE/任务票已澄清暂停时提示延后，CHANGELOG 描述完成时复查。

独立离线最小检查：`node evals/upload-readiness-v1/reviewer-fix1-check.cjs`，Node v23.11.0，最终退出 0；用 Node 内置 stripTypeScriptTypes 将实际 helper 源转译到独立 VM，模拟时钟、FileReader、计时器，不启动网络/服务。两钟均未到期成功；单调到期且墙钟回拨拒绝；单调时钟停止而墙钟到期拒绝；墙钟前跳保守拒绝；保存的迟到 load 和 timer 不改变最终结果。Node 报 stripTypeScriptTypes 实验性 warning。首次执行试图引入现有 TypeScript 包失败（MODULE_NOT_FOUND，该包不提供默认模块路径），第二次试图引入未安装 esbuild 失败（MODULE_NOT_FOUND）；未安装依赖，随后改为内置转换并成功。此检查在可控时钟下验证 helper，不是组件端或真实浏览器故障注入。

主线程提供的 `main-fix1-tests.txt` 原始输出为五文件 155 项通过，`main-fix1-build.txt` 显示 typecheck 和 Vite build 成功；后者提示输出目录不会自动清空。本复核读取日志但未重复运行主套件。原浏览器 94B 上传和 PG 原字节回执属于 **Fix1 之前的源码与构建**，不作为 Fix1 真实浏览器证据；本次按约定没有重跑浏览器或 PG。未测真实系统休眠、时钟变更、后台节流、异常信号、真实用户文件、外站或模型。

限界：JavaScript 不能在页面暂停时准时提示或中断，恢复后才能处理；两个时间源提供互补检测，但当单调时钟在休眠中停走且墙钟同时被向后调整，或时钟读数异常时，不能证明严格真实经过时间上限。墙钟向前跳会保守地提前超时。这里签收的是两读数截止检查及相应受控场景，不宣称所有系统条件下的硬实时保证。读取完成检查后的 Blob 构造和 POST 调度也不受此截止约束。

权限边界：只写 `reviewer-fix1-check.cjs` 和本报告；未修改源码、共享文档、Git、BM，未安装依赖或启动浏览器、网络、PG、模型、服务和信号探针。其他实际只读命令为 cat、rg、git diff/status/rev-parse、ls、shasum、node --version。模型身份按主线程派发记录 `01a1ad1e-90ec-7e70-bfb1-f7f5afe22540`、gpt-6.1-terra/high，本 Agent 无法独立读取宿主模型。

## SHA-256

```
8c4bb146ac0ba14eef10f8d5dcae5b256103bb4bcca19164aa74e68e34193a9e  apps/client/src/SourcePanel.tsx
0f1b0e79afeec75e3150237aa3941b1017cb6a13a48d566c65e74ff757ff9150  apps/client/src/upload-file.ts
be163de048e9bb02ca476485150cc775cf19b0286ea8782a7d1d82a6d731f34d  apps/client/src/upload-file.test.ts
cdfc7073551b2c511db851ef58fdcf0da81e491d1d63a4477ff1f493b3c851f0  apps/client/src/upload-readiness.test.tsx
41b5943276a5f32adc49dc89efd72fb0102cb6632e205ba26a658015bf5ec035  apps/client/src/source.test.tsx
a36361584fa313e62bbf5605a5453c85f53dffb76b592a12428be28cd74737cb  apps/client/src/api.ts
5ffee5d79a39196b91fe88130475840043a5827c445b6fa23079aa67fc59fbbd  apps/client/src/source-contracts.ts
c1645d573851d54f0e73d048dae85fd0887b9e3f4191f60248d2bb89487fd0be  evals/upload-readiness-v1/main-fix1-tests.txt
7b767e39633231ec08c00fc65cdcc3e6e03297244d906ae26c236573ef233705  evals/upload-readiness-v1/main-fix1-build.txt
0415cd6f9020fda2428587cc434b1bad60aa7e528b5b00fb7c7879ba7765743e  evals/upload-readiness-v1/reviewer-fix1-check.cjs
```
