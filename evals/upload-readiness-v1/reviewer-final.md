# DEV-026 独立复核最终回执

## 结论和发现

限定签收上传前后状态分界与所提供单次正常上传证据；**15 秒硬墙钟上限不签收**，任务票的硬等待要求及相关产品说明需主线程处理。除以下计时限制外，针对本次范围未发现其他可确认缺陷。此回执不代替主线程最终集成、Git/BM 流程或 DEV015 验收。

**P2 — 15 秒仅是安排的定时器，无法保证严格墙钟上限或阻止超时后发送。** `apps/client/src/upload-file.ts:41-51` 使用 `setTimeout` 并在 `onload` 直接成功，没有比较实际经过时间。浏览器后台节流、页面冻结或事件循环繁忙可能使定时回调迟执行；如果读取完成回调先于延迟的超时回调执行，即使实际已经超过 15 秒仍可成功并触发 POST。页面被冻结时也不能保证用户在第 15 秒看到提示。受控假时钟测试证明定时回调执行后的结果，不证明严格墙钟保证。建议主线程决定：若保留“超时后不发送”要求，使用可用的单调时钟在读取完成前补做截止检查，并给出相应离线测试；仍须承认页面挂起时 UI 无法按墙钟保证及时更新。否则明确调整契约为尽力计时及其局限。`docs/tasks/DEV-026.md:9` 的“15秒硬等待”、`docs/FIRST-TRIAL.md:24` 的“最多15秒”、`CHANGELOG.md:5` 的“15秒以内”及 `SourcePanel.tsx:302` 的“最多 15 秒”均比浏览器计时能力更强；README 的“15秒超时”和 ARCHITECTURE 的“15秒”也应视最终契约明确为定时器目标。

## 独立检查与主回执

本复核只读核对 `SourcePanel`、上传 helper、请求层、契约、相关测试与文档；静态判断显式提交才读取，读取成功且当前 controller 有效才生成 key 并走上传；取消、切主题及卸载有迟到栅栏；同步 inFlight 拦重复提交；读取失败不登记 key；请求后错误与恢复 404 保留未知锁；字节通过 ArrayBuffer/Blob 传递而不转文本。原任务展示保留至读取成功。详细初审见 `reviewer-static.md`。

本复核实际读取主线程指定的八份交接文件并重算源码 hash；五个源码/测试 hash 与 main-receipt.json 一致。`main-final-readiness.txt` 直接记载 16 项通过，`main-build.txt` 直接记载 typecheck 和 Vite build 成功，构建有输出目录不自动清空的提示。11 项、152 项结果、首次 parse 失败与首次类型构建失败、以及改用 String(path) 后修复均为主线程会话/交接回执；本复核未重跑或独立观察原 152 项 session 输出，不能与 11 项相加。实际浏览器观察器记录一次 94B text/plain Blob POST；页面最终文本记录索引完成；PG 回执记录同 key 和 task、source/index succeeded、原字节逐一比较一致和相同 SHA。停止回执记录正常 stdin stop exit 0、临时根已删除、Ego 19 正常 finish、0 calls、0 spent/reserved；PG 记录 request_count 0。以上为主线程采集的证据，由本复核读取和交叉核对，不冒称亲自操作浏览器或 PG。

该次没有复现 Desktop 文件原挂起，不证明 Ego/OS 根因已修复；真实浏览器没有故障注入，超时/迟到/取消、各种媒体和二进制以源码与受控测试覆盖为限。请求前状态提示未被该次浏览器快照捕获。后端为版本号更新前的 0.23 运行实例、无业务改动；不能宣称已运行 0.24 wheel。未验证异常信号、真实外站、真实付费模型、全套测试或真实用户文件。无网络、服务、PG、浏览器、模型、依赖安装或信号探针由本复核启动。未对原始单次浏览器输入文件重新读取核比；依据 PG 回执。

本 Agent 的调用 ID 为 01a1ad1e-90ec-7e70-bfb1-f7f5afe22540；主线程提供实际派发参数 gpt-6.1-terra / high，本 Agent 不能自行读取宿主模型。只写 reviewer-*；未改源码、共享文档、Git 或 BM。实际命令为 cat/sed/rg、git status/diff/rev-parse、ls、shasum；本轮只读命令退出 0，无自行执行的测试/失败。此前输出截断及完整审查边界见 reviewer-static.md。

## 复核时 SHA-256

```
2673a05e0d0855cd276ee42fefc10e5719173be4351b9192892171a0355aec11  apps/client/src/SourcePanel.tsx
890cf80e162d5196daa714d75fbd642a92c7d6f2cc4ebdc682928ff00e5e7f3e  apps/client/src/upload-file.ts
8a22805540edd4b60050fdf76541b9f34e9d9e85712ca885e4242c3f1e4a2d8d  apps/client/src/upload-file.test.ts
c1792e735c5ddc3f72dd47603b68f188a82165741a52e5d0d95fce1e25f25652  apps/client/src/upload-readiness.test.tsx
41b5943276a5f32adc49dc89efd72fb0102cb6632e205ba26a658015bf5ec035  apps/client/src/source.test.tsx
a36361584fa313e62bbf5605a5453c85f53dffb76b592a12428be28cd74737cb  apps/client/src/api.ts
5ffee5d79a39196b91fe88130475840043a5827c445b6fa23079aa67fc59fbbd  apps/client/src/source-contracts.ts
a10b213b36d40d4b65ec5f6afef3381e70bcd0913a79f3f0b48f105279ad7298  README.md
2d8ed18e90bca5239075b5ea48875cbfe0e6d1a7a0aaacc5d083835cf338c83b  ARCHITECTURE.md
1991e59ee557c0e0d31c76e10732655450a451567d97e01cd38e8a9104f9119b  CHANGELOG.md
9d1da7253a8582cc654cbf10d21a6e81b5dd27e532680d67d68496b1d3054332  docs/FIRST-TRIAL.md
bf1916a7d31919741c046a30928188bc41abae74631c1a59ebeef7815cc8b200  docs/tasks/DEV-026.md
276a5d7be282f3ef8423525068249f577da6c3c6af16eee1b258e14602d5e755  evals/upload-readiness-v1/main-handoff.md
f95856ac50cd49e51032578dfd815eaa43951b3711c71232260caccedaa6216a  evals/upload-readiness-v1/main-receipt.json
f3acc310c905c4c42291a54fdb3d79fdc9347c203fa0b96699a21b9a5d9446bc  evals/upload-readiness-v1/main-build.txt
abab014526bbd2513f1c1552f0aedf078a874212976597b45ba0fe01e5c1cc58  evals/upload-readiness-v1/main-final-readiness.txt
7bd4cda1a1e966b4cdf62273c93956da1b81cf27793c9b2c849b35fcc0c09d75  evals/upload-readiness-v1/main-browser-observed.json
bf1d229f30ed78ab162ff00938ca129ce8947fe59882c1eddc11896cfccf1b17  evals/upload-readiness-v1/main-browser-final.txt
dcf85b6d23baca184945e44c3206990f14ce0a96d40c8016318e7b8847448638  evals/upload-readiness-v1/main-pg-receipt.json
832e2f7b8b6b262311dab64818916ff164a55bfbb0f3d048d277253cdd049137  evals/upload-readiness-v1/main-stop.json
```
