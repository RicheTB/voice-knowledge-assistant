# DEV-023 独立复核：未通过，待修复和复验

复核身份：独立复核，不担任作者。基线 `6bbe36bfb14717f48482de4e855fb8bd0b696b42`；被审实现为未提交工作树，源码 SHA 分别见 `reviewer-sha-initial.txt` 与 `reviewer-sha-empty-patch.txt`。两份 SHA 表示采样时刻，不保证包含后续作者更改。本复核不使用真实网络、供应商、模型、安装或 DEV015 异常信号探针；未提交。

## 发现

1. **空主题误判待索引资料（阻断）**：`AuthorizedChatRepository._empty_topic` 只看 `vka_vector.sources`、两个零 revision 和 active generation；首次上传在 `SourceRepository._submit` 持久保存原件及 source_collect 后，首次采集结果写入 `vka_source.items`，导入正文在 `vka_queue.import_jobs.payload`，在 `ImportRepository.publish` 前均可能无 vector source、revision 仍为 0。因此新资料已经提交或提取但尚未索引时，谓词仍判空，服务可能将 index_not_ready 转为零候选，触发自动补采。`reviewer-empty-probe.py` 用 SQLite 执行实际谓词并加入合成 staged rows，复现误判；非 PG 或服务调用证据。`reviewer-empty-pg.py` 是期望首次上传立即排除空主题的 PG 探针，受系统共享内存耗尽阻塞，未运行。应同时覆盖检索前、finish 前和交付前变更，及在 after_finish 创建本次自动采集任务后原回答仍能交付的因果链；不能一概将本次自动任务自身等同为已有正文。

2. **前端信任伪造的研究子任务（阻断）**：`isResearchRun` 调用通用 `isCollectionJob`，后者允许 `supplement` 缺失/null；且 `researchOutcome`/`researchRuns` 没有传当前 topic 校验 `collection.index.scope_id`。合成回执中 response/run/task 等格式合法，但 index 属于 `other-topic` 且声称 complete 时，`ResearchOutcome` 在 `topic-a` 展示“索引可用”“资料索引已可用”；缺失 supplement 的 queued 回执同样被接受。`reviewer-boundary.test.tsx` 两项复现通过，原始输出 `reviewer-frontend4.log`。正常 API 的 `_call` 对 index owner/scope 有独立校验，所以此项是客户端抵抗错误或伪造回执的缺陷，不声称正常服务端跨主题泄漏。

## 已验证范围与限制

- `.venv/bin/python -m pytest tests/test_research_routes.py -q`：32 passed；真实 ASGI 边界，仓储为替身，原始输出 `reviewer-http.log`。
- 在 apps/client 中运行 `./node_modules/.bin/vitest run --config vite.config.ts src/research.test.tsx`：102 passed；原始输出 `reviewer-existing-frontend.log`。这不覆盖上述新增伪造回执。
- 在 apps/client 中运行 `./node_modules/.bin/vitest run --config ../../evals/automatic-research-v1/reviewer-vite.config.mts evals/automatic-research-v1/reviewer-boundary.test.tsx`：2 passed，表示成功复现缺陷，不是产品通过。
- `.venv/bin/python -m pytest -q evals/automatic-research-v1/reviewer-empty-probe.py`：1 passed，表示成功复现缺陷，不是产品通过。
- `PYTEST_ADDOPTS='-k automatic_research' PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py`：initdb 失败、未运行任何测试；原始输出 `reviewer-pg-initial.log` 和允许临时 PG 后 `reviewer-pg-escalated.log`。另行只读捕获 initdb stderr 为 SysV `shmget(..., size=56)` 共享内存段额度耗尽，非磁盘耗尽；未清理其他进程的 IPC，也未更改系统设置。作者 6 PG 回执可参考，但不替代独立 PG 因果验证。
- 静态审读 research/SQL006、锁顺序与 actual task_id 绑定、预占和去重、来源及索引期限/重配取消、privacy purge、after_finish、LocalHTTP PUT、ResearchPanel/contracts/ChatPanel。静态推论不是并发、停机或晚回调动态通过。空主题补丁与修复后的完整版本尚未复核，故不授予最终 pass。
