# DEV-022 PG测试作者复验 final2

角色：PG测试作者，非独立最终签收。依照主实现的新核账策略，仅修改本角色的 `tests/integration/test_topic_privacy_extended_pg.py`，新增本回执及 `author-pg-final2.log`；未修改实现或主基础测试，未提交、切分支或安装。原 `author-pg-final.log` 和 `author-pg-formatted.log` 的 4 通过、1 失败证据保持不变。

在原人工核账测试增加：清除后新增回执包含 action/input/output、`privacy_redacted: true`、`reconciliation_policy: numeric-only-v1`，不含 reason/actor；同 key、同 token 数但不同 prose 返回同一结算结果、金额未重复入账且仅一个回执；同 key 改变 token 数报 `idempotency_conflict`。原有测试继续覆盖清除前历史人工回执删除 prose 后原 key 冲突、迟到 usage settle 和金额保持。

```sh
env PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-k privacy_extended -p no:cacheprovider' .venv/bin/python scripts/test_pg_queue.py
.venv/bin/ruff check --no-cache tests/integration/test_topic_privacy_extended_pg.py
```

结果：PostgreSQL 17.11 自有临时 Unix socket 集群，5 passed、442 deselected；脚本正常队列重启检查通过并停止清理集群。Ruff 通过。合成数据及模拟模型，无外部调用；没有运行 DEV015 曾拒绝的信号探针。此结果仅覆盖本角色五个 PG 扩展用例及脚本正常生命周期检查，不代替 restore、API/CLI、UI 或独立最终验收，也不表示磁盘/WAL 安全覆写或外部备份已清理。
