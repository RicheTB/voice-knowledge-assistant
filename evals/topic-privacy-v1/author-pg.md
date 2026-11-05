# DEV-022 PG测试作者回执

角色：PG测试作者，非独立复核/最终签收。共享工作树；本角色仅新增 `tests/integration/test_topic_privacy_extended_pg.py` 和 `evals/topic-privacy-v1/author-pg*.log`、本回执。未修改主基础测试、实现、任务票；未提交、切分支或安装。其他并行工作树变更不归本角色。

## 测试与证据

使用既有 `.venv`、PostgreSQL 17.11/pgvector，脚本创建私有 Unix socket 临时集群；所有资料、URL、token、模型、金额均为合成，无外部网络/供应商调用。命令：

```sh
env PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-k privacy_extended -p no:cacheprovider' .venv/bin/python scripts/test_pg_queue.py
.venv/bin/ruff check --no-cache tests/integration/test_topic_privacy_extended_pg.py
```

- `author-pg-first.log`：受限环境 initdb 退出，脚本捕获了子进程输出，原因未确定；未进入 pytest。临时目录由脚本正常清理。
- `author-pg-retry.log`：真实 PG 首次执行，1 通过、1 失败；失败为作者错误地将记忆列表当字典，已修正，原日志保留。
- `author-pg-retest.log`：2 通过；`author-pg-concurrency.log`：3 通过，脚本队列重启检查也通过。
- `author-pg-late-manual.log` 首次记录清除后人工核账写回问题：3 通过、1 失败；`author-pg-final.log` 和格式整理后的 `author-pg-formatted.log` 均为 4 通过、1 失败，442 deselected。失败的脚本在 pytest 后提前退出，正常停止并删除自有临时集群，不执行其后的队列重启检查。
- Ruff 检查通过。测试选择只匹配扩展测试，未运行 DEV015 平台曾拒信号探针。

## 通过的边界

构造来源原始字节、请求 URL、规范文本、物理向量表、主题记忆、对话问题/事件和在途来源与导入；清除后检查相关数据库行及物理表消失、响应取消、旧 lease 发布和存储拒绝、多个新入口封存。owner profile、其他 owner/topic 的记忆及物理索引保留。来源任务已关联子导入任务时清除成功；并发测试让 purge 持有锁，迟到 publish 等待后被拒绝，验证此顺序的外键和写回边界，并非穷举所有锁交错。

清除前既有人工回执 reason/actor 删除且 input/output 数值保留，原同 key 人工回执重试冲突；unknown、dispatching 预留与 settled 金额保持，迟到 usage settle 对 dispatching 和 unknown 均可正确入账。清除后重新授权被拒绝。

## 待主处理：清除后的人工核账自由文本写回

`test_privacy_extended_manual_reconcile_after_purge_keeps_numeric_evidence_anonymous`：先将费用置 unknown，再清除主题，然后使用 `BillingRepository.reconcile(..., 'settle_usage', 4, 2, reason, actor)`；结算数值为 8，但新建 `vka_billing.receipts.event` 仍含明文 reason 和 actor。该测试将清除后人工核账也视为匿名边界；请主确认并修复/明确契约，然后复验。现有回执脱敏和迟到自动 usage settle 已分别通过，不能用此失败否定它们。

未测 restore/replay、API/CLI、UI 或独立最终验收；由主及其他角色负责。仅验证应用数据库可查询数据，不能推断物理磁盘/WAL 安全覆写、外部备份清理或 Redis 立即失效。
