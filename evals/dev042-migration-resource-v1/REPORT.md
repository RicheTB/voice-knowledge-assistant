# DEV042 近行大小限额资源测量

版本 v1.1.0；日期：2026-11-23；范围：PostgreSQL 17 上 `migration_rows.compare_migration_rows()` 的客户端峰值 RSS 与耗时。此测量不代表完整恢复迁移的8 GiB dump吞吐，也不测PostgreSQL服务端RSS。

## 方法

- 通过 `scripts/test_pg_queue.py` 创建本轮专属PostgreSQL 17.11临时集群；仅开放私有Unix socket，无TCP监听。每个参数实例由集成fixture创建独立数据库，目标库从合成源库模板克隆。
- 只创建 `vka_chat.row_probe(id integer primary key, payload text)` 一张表。每个payload为 `repeat(md5(id::text), 2064384)`；测量前由 PostgreSQL 实际计算 `octet_length(ROW(t.*)::text)`，两组每行均为66,060,292字节，即63 MiB，约为64 MiB单行限制的98.44%。资料可压缩，但比较器仍须将ROW文本展开并经Unix socket比较。
- 比较子进程分别处理2行和8行，独立打开源/目标连接后关闭两库的新连接准入，再运行实际只读RR逐主键比较器。RSS采用macOS `getrusage(RUSAGE_SELF).ru_maxrss`，记录比较前已有峰值和比较后的绝对峰值；计时仅覆盖比较器调用。
- 测量仅使用合成数据；不读取真实项目根、用户资料或外部供应商。

## 结果

环境为 macOS 26.1 arm64、PostgreSQL 17.11。

|每库行数|每行ROW文本|每库逻辑行文本|比较耗时|比较前进程峰值RSS|比较后进程峰值RSS|结果|
|---:|---:|---:|---:|---:|---:|---|
|2|63 MiB|126 MiB|2.066 s|36.19 MiB|654.17 MiB|match，源/目标各2行|
|8|63 MiB|504 MiB|8.061 s|35.91 MiB|666.33 MiB|match，源/目标各8行|

逻辑输入量增加4倍时，单个比较Python子进程的历史峰值RSS增加12.16 MiB，耗时约增加3.9倍。比较器报告仅含结构、行数和摘要；不输出payload。

## 限制

这两组实测支持在固定近上限单行宽度下，客户端RSS没有随行数同比累积；不能由两个样本证明任意规模下的数学内存上界。`ru_maxrss`包含解释器、扩展与历史高水位，不等于本次比较的精确分配量；没有采集PostgreSQL backend RSS。高可压缩测试内容也不代表任意8 GiB备份的I/O和耗时。1800秒是整个迁移尝试共用的取消期限，不是强制杀进程的墙钟硬上限；有界PG启停/回执交接和故障清理可延后完成。计时器安装与跨阶段不重置由独立定向测试验证，本资源报告不证明完整超大迁移在30分钟内结束。

## 验证命令

```sh
MIGRATION_ROWS_NEAR_LIMIT=1 \
PYTEST_ADDOPTS='-q -s -k test_migration_rows_near_limit' \
uv run --offline python scripts/test_pg_queue.py
```

结果：近限额PG用例 `2 passed, 523 deselected in 14.49s`；集成运行器随后完成队列重启检查。运行器已停止并清理本轮专属临时PG集群。

## 版本记录

|版本|日期|变更|
|---|---|---|
|v1.0.0|2026-11-23|新增2行/8行、每行63 MiB的隔离PG17客户端内存与耗时测量及其限制。|

版本记录：v1.1.0，2026-11-23，Codex；准确限定取消期限、交接和清理可超过期限，不改变本轮资源读数。
