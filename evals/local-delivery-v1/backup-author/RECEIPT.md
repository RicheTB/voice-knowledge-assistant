# DEV015 A 实现回执（待独立复核与主签收）

基线由任务指定：d4df252329a655754ffc992808065e15d47cdef0；工作目录 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`，指定分支 task/DEV-015-local-delivery。未执行 Git/BM/thread 消息操作，未派子 Agent。仅新增本回执列出的两个仓库源码文件，未改共享配置、业务源码、任务票或 B 分片文件。

## 冻结文件

- `scripts/verify_backup_restore.py` SHA256 `1625580829c93db40d7951b0d0c5bb514f7d20cce9955e6e9711101ed7f513f8`
- `tests/test_backup_restore_tool.py` SHA256 `90473957f64d3025859777fd310f6dac23b436ed9980b80411c08da64cb64b91`

冻结副本在 `frozen/`，新增文件补丁为 `A-implementation.patch`。`freeze-and-cleanup.json` 固定所有原失败/最终报告 SHA256 与清理审计。数据库、dump 二进制、模型权重未进入补丁或仓库；自有演练 dump 与 PG 数据已清理，只保留摘要/hash、静态 PG 日志和报告。

## 实际结果

- 最终基础演练：`base-final-poisoned.json`，exit 0 / passed。主动污染父环境 PG/VKA/unsafe libpq 配置后依然只连自有 Unix socket。
- 最终真实 BGE：`real-bge-final.json`，exit 0 / passed。基础恢复与旧索引检查先通过，再对恢复库全部存活事实独立重建；真实 CPU 编码、SearchService search/resolve 通过。没有启动 API、采集/模型业务 worker、Redis 或供应商调用。
- 两个最终运行均在源 PG 停机且连接失败后访问另一全新 PG17 集群。0700 根目录/Unix socket、无 TCP。34 张表（含两张物理向量表）、88 行逐表规范化内容/hash 与列定义hash一致；迁移版本/checksum列入报告。
- 原始 HTML/TXT 字节、规范化正文版本、引用/span、active/retired 向量代、来源 tombstone、完整消息/分批文本事件、记忆更正与删除、PG queued/succeeded 任务及稳定事件均通过真实仓储读取复核。
- 账本 spent=8、reserved=40 微美元；unknown=20 与 dispatching=20 预留不归零。重复 admit 只返回原 operation、无 dispatch_token，不触发外呼重放；旧已结算回执保留。
- 负面实测：篡改备份校验拒绝；缺失目标拒绝；非空目标拒绝且 sentinel 不变；真实截断 archive 进入 pg_restore 失败，single-transaction 回滚后目标仍为空；恢复后对已删除来源的迟到上传拒绝且库存 hash 不变。
- BGE 重建保留来源原文、向量事实/版本/块、所有 chat/billing/source 表不变；旧聊天的交付快照在索引切代后被正确拒绝，历史事件仍保留。
- 离线测试 17 passed；ruff check、format --check 通过。离线故障注入只证明边界（如 stop 失败保留目录、marker 不符不调用 pg_ctl、失败报告不泄漏输入），不冒充真实 PG 演练。

## 精确命令

全部 cwd=`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`，已有 Python3.11.16、PG17.11/Homebrew、pgvector0.8.6。PG 程序固定 `/opt/homebrew/opt/postgresql@17/bin`。未下载权重、安装依赖或访问外网。

```sh
.venv/bin/ruff check scripts/verify_backup_restore.py tests/test_backup_restore_tool.py
.venv/bin/ruff format --check scripts/verify_backup_restore.py tests/test_backup_restore_tool.py
.venv/bin/python -m pytest tests/test_backup_restore_tool.py -q
```

结果：`All checks passed!`；`2 files already formatted`；`17 passed in 0.65s`（exit 0）。

最终基础命令（故意传入的值全部是本任务合成哨兵，不指向可用库）：

```sh
env PGHOST=/private/tmp/dev015-unowned-socket PGHOSTADDR=203.0.113.1 PGPORT=1 PGDATABASE=unowned PGUSER=unowned PGSERVICE=unowned PGSERVICEFILE=/private/tmp/dev015-do-not-read PGPASSFILE=/private/tmp/dev015-do-not-read PGOPTIONS='-c search_path=unsafe' PGSSLMODE=verify-full PGSSLKEY=/private/tmp/dev015-do-not-read PGGSSENCMODE=require VKA_DATABASE_URL=postgresql://invalid/unowned VKA_API_TOKEN=synthetic-do-not-read LIBPQ_PATH=/private/tmp/dev015-do-not-load OPENSSL_CONF=/private/tmp/dev015-do-not-read .venv/bin/python scripts/verify_backup_restore.py --report /private/tmp/vka-dev015-backup/base-final-poisoned.json > /private/tmp/vka-dev015-backup/base-final-poisoned.log 2>&1
```

最终真实 BGE 命令：

```sh
.venv/bin/python scripts/verify_backup_restore.py --report /private/tmp/vka-dev015-backup/real-bge-final.json --model-root /Users/zyb/Desktop/mcp/voice-knowledge-assistant/models/bge-m3-5617a9f --assets /Users/zyb/Desktop/mcp/voice-knowledge-assistant/evals/bge-m3-cpu-v1/assets.json > /private/tmp/vka-dev015-backup/real-bge-final.log 2>&1
```

复现必须选择新的绝对 `--report` 文件名；已有报告（含失败）会 exit 2 且保持原字节。`--model-root`、`--assets` 要么都不传，要么同时传。无 DSN 参数。若证据根目录不存在脚本会私有创建。两个最终命令由工具 require_escalated 审批后执行，原因是沙箱拒绝 initdb 的 shmget；未遭自动审批拒绝。

## 失败与修正留存

1. 初次 ruff E501：按仓库格式化修正；后续检查通过。
2. `base-first.json`：沙箱 initdb 失败，stage=source_cluster_init；`initdb-probe-*/probe.txt` 留存 `shmget: Operation not permitted`。失败后自有目录已清理。随后使用工具既有审批请求真实 PG 权限。
3. `base-second.json`、`base-third.json`：合成 fixture 把空 snapshot 传给已有 active 索引的计费准入，真实仓储拒绝（第三次诊断定位 billing.admit snapshot_changed）。修正为真实 context.snapshot；没有改动仓储约束。第二次还暴露 /dev/null 不是普通 passfile 的 libpq 警告，已换为自有 HOME 下空白0600普通 passfile/servicefile。
4. `base-fourth.json`：基础演练首过；`real-bge-first.json`：真实重建首过。其 SHA 是中间实现，最终以两个 final 报告匹配的冻结 SHA 为准。
5. 最终补了迟到上传 tombstone 屏障检查，并对同一冻结文件分别运行污染环境基础演练与真实 BGE 演练。

## 清理与验收边界

每次执行的 source/target 均已确认停止并删除自有数据目录；最终资源审计没有 postmaster.pid、PG_VERSION 或 *.dump。停止失败/marker改变时实现会保留现场而不删除；离线故障测试覆盖该分支。证据根目录0700、报告0600；只保留可诊断静态阶段/类型/函数位置，不输出 DSN、执行凭据或正文。

本结果是合成资料、停写条件下的恢复工程证据。真实恢复仍需先停 API/worker，核对备份点以后的删除/费用事件；RPO与保留期限由用户选择。未声明 DeepSeek 质量、自动补采、MVP总体完成或 model_approval。实现者未自行验收；交主协调者安排独立复核，之后签收。

## 最终备份摘要

- `base-final-poisoned.json`：90910 bytes，SHA256 `b48ffac0b59019f79e23ac21cef516d654292eecf9fe67c3bf0254f4fdf43afa`，停写/备份点 `2026-11-05T06:32:47.688326+00:00`，dump 0.039s；恢复 0.051s。
- `real-bge-final.json`：90915 bytes，SHA256 `be56c83545a3a490f6f0bb18b2af2de221c985036cca6d687ea1a4682e0cd1eb`，停写/备份点 `2026-11-05T06:33:06.949828+00:00`，dump 0.038s；恢复 0.052s。

真实 BGE：revision `5617a9f61b028005a4858fdac845db406aefb181`，assets SHA256 `f4579bbdb7975ed00c129827e5c7377d5678b1b088a50c79b14453cb2219de0b`，7 files / 2284696739 bytes，完整存活事实 1 来源 / 1 块，重建与检索耗时 3.491s。
