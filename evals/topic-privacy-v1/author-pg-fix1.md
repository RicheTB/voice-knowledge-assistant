# DEV-022 PG测试作者 Fix1 复验

角色为 PG 测试作者，不是独立复核/最终签收。仅编辑本角色 `tests/integration/test_topic_privacy_extended_pg.py` 并新增本回执及 `author-pg-fix1*.log`；未改实现、独立复核文件或主测试，未安装、提交或切分支。此前失败日志均保留。

在原五个用例中按 operation_id 读取回执：验证已有人工/自动回执和清除后自动/人工回执的 key 映射为 `purged·` 加 owner、NUL、原 key 的 SHA-256；历史自动回执用原 key 仍幂等，其他 operation 借用历史自动或人工 key 均冲突；清除后自动及 numeric-only 人工结算以原 key 重试幂等，金额不重复。历史人工回执因 prose 被删除而仍冲突。验证 grant 和 operation spec 仅两个标签改变，其他 spec 字段保持；operation 截止时间、预留金额保持，snapshot 清空、payload hash 归零，并核对清除前后总金额与迟到结算金额。为验证非空 snapshot 清除，测试在自有合成库中直接注入模拟 snapshot。

命令：`env PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-k privacy_extended -p no:cacheprovider' .venv/bin/python scripts/test_pg_queue.py`。首次 `author-pg-fix1.log`：4 通过、1 失败，测试错误地要求返回对象中 spec 完全等于清除前值；已更新为完整对象比较，同时明确两个标签脱敏。`author-pg-fix1-retest.log`：5 通过。增加旧 key 防借用断言后 `author-pg-fix1-final.log`：5 通过、444 deselected，正常队列重启检查通过；脚本正常停止并清理私有临时 PostgreSQL 17.11 集群。`.venv/bin/ruff check --no-cache tests/integration/test_topic_privacy_extended_pg.py` 通过。仅合成数据及模型，无外部调用，未运行 DEV015 被拒绝的信号探针。

本复验不代替独立复核、restore/API/CLI/UI 验收；数据库可查询内容清除不表示磁盘/WAL 覆写或外部备份已清理。
