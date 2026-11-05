# DEV-021 独立复核（待修复，未签收）

基线 `79078dbed83528acedffea5310a00e4f0c54ad3c`，工作分支 `task/DEV-021-material-removal`；工作树尚有并发开发中的未提交文件，哈希仅冻结本轮观察到的文件，不能代表随后版本。仅写本目录；未提交、未修改实现或共享文档。

## 阻塞问题：重建键冲突撤销删除

`WorkspaceRepository.remove_source` 将墓碑与 `_ConnectedImports.submit` 放在同一事务中；内部 `remove-<hash>` 键与普通导入 user key 共用命名空间，普通导入可先合法占用。复现：以该确定键导入并发布 a、b；移除 a，剩余 b 的重建入队抛 `ValueError: idempotency request differs`，事务回滚，直接 SQL 读得 a 的 `deleted=false`。详见 `test_review_pg.py::test_preexisting_user_key_must_not_undo_removal` 和 `pg-direct.log`。这违反任务票“重建错误不能撤销删除”；修复需同时确保恢复回执不会将同键的旧普通导入误当移除重建任务。此处不建议把保留审计/备份与 DEV022 物理隐私清除混为一谈。

## 实际执行

- `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python evals/bounded-supplement-v1/reviewer/run_pg.py evals/material-removal-v1/reviewer/test_review_pg.py`：现有隔离 runner、PG17.11、私有 Unix socket、合成文本/固定合成向量；最终 1 failed、2 passed，完整输出 `pg-direct.log`。失败直接证实以上缺陷；通过的探针验证并发同版本删除只产生一个重建任务、跨主题 queued 任务不被取消、删除后旧快照不可重提交、保留版本文本、错误原版本返回冲突、旧 running 导入迟到 publish 被租约栅栏拒绝。
- `pg-independent.log` 为之前一版 1 failed、1 passed；`pg-sandbox.log` 为默认沙箱下 initdb 因 `shmget Operation not permitted` 失败，零测试；获准后使用同一自有临时集群脚本，正常退出并清理。未运行真实供应商、模型下载、安装、正式库或 DEV015 被拒的信号探针。

## 范围与限制

这不是完整验收。未实证采集任务迟到写回、检索/摘要失效和来源 provenance 的完整数据路径，也未测试会话删除、费用状态或真实浏览器。前端尚未收到就绪通知，不签收确认、未知结果恢复和清旧数据。未将主测试日志冒充独立执行。修复后需重新运行本目录独立探针、按更改范围补充业务/HTTP/前端核验，再对最终版本重新冻结哈希。
