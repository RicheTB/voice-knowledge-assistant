# DEV-023 独立修复复验

结论：**本次限定工程范围通过；原两项阻断已关闭。** 基线 HEAD `6bbe36bfb14717f48482de4e855fb8bd0b696b42`，复验对象为未提交工作树；精确源码与新探针 SHA-256 见 `reviewer-fix-sha-final.txt`。原始复核和反例保存在 `reviewer-report.md` 与 `reviewer-boundary.test.tsx`，未以本报告覆盖。

## 原阻断复验

- 空主题：`_empty_topic` 现还排除已持久化来源原件和仍有导入 payload 的任务；当自动研究关闭时不使用空主题入口及其附加 finish guard。真实 PG 新探针检查首次上传使空判定失效；模拟顺序交错：空判定后上传、再 finish 时拒绝且不建研究决定；空回答 finish 后实际自动采集入队仍可读取原回答，随后首次上传使旧回答 delivery guard 拒绝。该顺序交错不是穷举并发调度。尚未独立运行真实浏览器或外网/模型。
- 前端：研究回执现要求非空 supplement 与 missing_evidence，四个生产读取/取消调用均传当前 topic。新前端探针确认跨 topic 子索引完成回执在原响应与列表校验均被拒、界面不展示“索引可用”；缺失/null/错误 gap_kind 被拒；有效同 topic 回执被接受。

## 实际测试

- `PYTEST_ADDOPTS='evals/automatic-research-v1/reviewer-fix-pg.py -k "automatic_research or first_upload or auto_collection_itself"' PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py`：14 passed、449 deselected；含独立新探针 3 项、既有研究 PG 测试 11 项；临时 PG 17.11 使用私有 Unix socket，脚本重启持久性通过并正常停止清理。原始 `reviewer-fix-pg.log`。
- 独立首次复验 `reviewer-pg-recheck.log` 为 11 passed、1 failed、2 setup errors；三项均因复核探针误用不完整迁移顺序，在被测行为前出现，后改为项目标准 `PrivacyRepository.migrate()` 后以上 14 项通过；原日志保留。
- 在 apps/client 中 `./node_modules/.bin/vitest run --config ../../evals/automatic-research-v1/reviewer-vite.config.mts evals/automatic-research-v1/reviewer-fix-boundary.test.tsx`：3 passed；`reviewer-fix-frontend.log`。
- 在 apps/client 中 `./node_modules/.bin/vitest run --config vite.config.ts src/research.test.tsx`：104 passed；`reviewer-fix-existing-frontend.log`。
- `.venv/bin/python -m pytest tests/test_research_routes.py -q`：32 passed；`reviewer-fix-http.log`。HTTP 仓储为合成替身。

## 复核范围与限制

审读 research/SQL006、授权/预算/幂等、实际任务绑定、owner/scope 锁、取消和只读恢复、来源与索引到期、privacy 删除、chat 完成/交付 guard、sources gate、LocalHTTP PUT、前端生命周期和回执边界；PG 原测试包含同问题/预算并发、重配仅取消绑定子索引、过期、跨 owner/scope 和 purge 后迟到 finish。静态审读和有限合成测试不能证明所有并发或停机调度；本复核不代表真实供应商、真实网络、模型质量、完整 MVP 或浏览器端到端验收。未运行全套，未安装，未探测 DEV015 异常信号，未提交。
