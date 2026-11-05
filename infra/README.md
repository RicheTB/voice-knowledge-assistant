# PostgreSQL本地环境与迁移

v0.15.0，2026-11-05，Codex。当前来源、索引、对话和账本均有显式迁移；下文DEV002段落保留noop说明，当前应用操作另见API/Worker文档。不会改变用户已有PostgreSQL服务或数据库。

## 自动隔离验收

前置：PATH上已有PostgreSQL 17的initdb/pg_ctl/postgres；项目 `uv sync --locked` 已完成。

```sh
uv run --locked python scripts/test_pg_queue.py
```

脚本创建 `/private/tmp/vka-pg-*` 0700目录，初始化独立集群；只开放该目录下0700 Unix socket，TCP禁用，trust认证仅适用于此隔离本机测试。每测试单独建库/删库，只作用于脚本标识的集群；结束验证重启持久性，再关闭实例、清理自己的目录。若停机失败则保留目录报错，不删除活动集群。需要允许进程及本机Unix socket的执行环境。日志只有synthetic noop数据；没有生产或个人资料。

## 手动项目开发实例（可选）

以下命令只用于全新项目目录的专用实例。已有data/postgres时不要重新initdb；使用既有项目配置或先核对恢复入口。不要替换系统服务参数。

```sh
# 在仓库根目录，先确认 data/postgres 不存在
mkdir -p data/pg-socket
chmod 700 data/pg-socket
initdb -D data/postgres -U vka_local -A trust --no-locale -E UTF8
pg_ctl -D data/postgres -l data/postgres.log -o "-c listen_addresses='' -c unix_socket_directories='$PWD/data/pg-socket' -c unix_socket_permissions=0700" -w start
createdb -h "$PWD/data/pg-socket" -U vka_local vka_dev
export VKA_DATABASE_URL="host=$PWD/data/pg-socket user=vka_local dbname=vka_dev connect_timeout=3"
uv run --locked vka-queue migrate
uv run --locked vka-queue enqueue --key demo-001
uv run --locked vka-worker --queue --once
# 将入队输出中的id填入下面两条
uv run --locked vka-queue get TASK_UUID
uv run --locked vka-queue events TASK_UUID
pg_ctl -D data/postgres -m fast -w stop
```

本票自动测试使用临时集群，上述持久data/开发实例命令未在用户目录执行；本地数据被.gitignore排除。不要将该trust配置复制到共享机器或开放TCP；产品认证/权限另行落实。

## 迁移、操作与恢复

- 迁移必须显式 `vka-queue migrate`；Worker不会自动改schema。创建vka_queue.migrations/tasks/events；迁移事务advisory锁串行化，资源hash一致可重复执行，未知版本/同版hash不符/无有效迁移记录的既有schema拒绝。
- `enqueue --key` 仅建noop，无正文、模型或联网handler。相同key同参数返回原任务；参数冲突拒绝。当前仅本地命令行管理，无用户业务API。
- 状态queued→running→succeeded；取消为cancelled，耗尽或过截止为failed。新租约UUID token隔离旧Worker，每次完成/续租按token和服务器时间校验。
- Worker每轮先有界恢复，再领取最多一个任务并在事务外做noop。租约过期才重排，max_attempts默认3，deadline默认300秒；固定退避1秒只适用于无外部副作用noop，不可泛化到未知收费调用。
- 单操作连接超时3秒、锁等待2秒、语句5秒；本票短连接无池化、单Worker并发1。CLI连接失败输出固定错误不输出DSN，Worker停止不伪造成功。DSN必须显式指定host/dbname/user且非空，不继承libpq默认数据库目标。
- 默认lease30秒；renew只有原语，没有长任务heartbeat调度；暂不承载长任务。每轮最多恢复100条。事件与状态同事务，尚无SSE发布/投递确认。
- 只提供向前迁移，不提供drop/down清库。代码回滚保留表及数据；恢复到无队列DEV-001前先停本票Worker。SQL资源升级后须按新迁移版本推进，不改已应用的001内容。

依据：[PG17 SKIP LOCKED](https://www.postgresql.org/docs/17/sql-select.html)、[psycopg事务](https://www.psycopg.org/psycopg3/docs/basic/transactions.html)。

## 版本记录

DEV-005向量迁移独立使用`vka-vectors migrate`，schema为vka_vector，SQL资源为vector_sql/，不加入队列sql/目录。要求PG17和已经安装的pgvector0.8.6；命令只在显式目标库启用扩展，不安装软件、不更新全局服务。版本不匹配、未知schema或迁移checksum漂移拒绝。业务数据/模型缓存均不提交Git。

来源/版本/分块事实表与系统生成的g_UUID向量表分开；单批最多1000块、单文档250000字符、总正文1MiB、固定1024维有限单位向量，scope最多8代。导入与删除在scope事务锁下串行，更新正文须CAS，重复幂等键不能改变内容。DEV005只交付ready代；DEV006通过追加002实现active切换/租约，仍不提供物理回收。002升级后旧版只识别001的代码会拒绝迁移；必须保留兼容层或前向修复，不能删迁移记录假装降级。真实模型入库重启验证命令见tests/README和DEV-005。

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v0.3.0 | 2026-11-04 | Codex | 新增隔离验收、可选专用实例操作、迁移与恢复边界 |
| v0.6.0 | 2026-11-04 | Codex | 新增向量迁移/有界入库与隔离PG实测入口；不改既有数据库/服务 |
| v0.7.0 | 2026-11-04 | Codex | 新增002索引生命周期迁移与不可直接降级说明，保留事实/旧代及容量限制 |
| v0.8.0 | 2026-11-04 | Codex | 新增queue002导入快照/结果/清理保护及停旧Worker升级要求 |


DEV007追加queue `sql/002_import_jobs.sql`，独立的vector002不改。先停止旧Worker，再显式`vka-import-jobs migrate --output 新回执`：先迁移vector再queue，跨schema不是一个整体事务，失败后可安全重试。任务kind不可变；DB触发器阻止无匹配active结果的import假成功，并在终态清任务payload。无混版本运行承诺。停imports后可用新版noop模式；回退只保留新schema兼容层或前向修复，不能删迁移记录降级。真实验证仅脚本自建集群，用户持久业务实例尚未部署。


## DEV014来源原文迁移

queue003在既有显式`vka-import-jobs migrate`内创建vka_source政策/Run/HTTP准入/原件/来源版本表，并增加source_collect kind。原文bytea和元数据/索引交接位于同一PG库，无外部S3快照。每个迁移版本仍以资源hash核对；不得改已应用001/002或删除历史以降级。先停旧API/Worker、备份，再向前迁移；程序关闭sources不删除数据。真实备份/隔离恢复演练由DEV015补齐，当前重启持久性证据不能替代备份恢复。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.15.0|2026-11-05|Codex|说明queue003/vka_source与PG原文一致边界，保留无损迁移和恢复待验证状态|
