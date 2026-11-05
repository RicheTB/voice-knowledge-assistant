# DEV-015 A 独立复核

结论：**建议返工后复核（2 项 P2 完整性校验缺口）**。当前固定合成样本的实际备份恢复通过；这不等于验收工具已能完整检出 schema 或任意 JSONB 行内容的缺损。未修改实现。

复核时间：2026-11-05（Asia/Shanghai）。角色：用户直接委派的 A 独立复核上下文，非 Harvey 实现者。已读 AGENTS.md、CONTRIBUTING.md、README.md、ARCHITECTURE.md、docs/tasks/DEV-015.md 和作者 RECEIPT.md。只读仓库及作者证据，只写本目录；未运行 Git/BM/thread 消息工具，未自派 Agent，未审查 local_mvp.py，未安装、下载、访问供应商或外部 DSN。基线 d4df252329a655754ffc992808065e15d47cdef0 来自任务，未用 Git 另验 HEAD。

## 发现

### F1 / P2：列摘要不能证明恢复后的 schema 完整

位置：仓库 `scripts/verify_backup_restore.py:236–265`，尤其 254–265；整体通过门禁 890–899。inventory 只枚举表/分区表/sequence；列信息仅 name/type/not-null。约束、索引、默认值、函数、trigger、view 和 schema 本身不在比较中；迁移表中的 checksum 是保存的迁移记录，不能证明当前 catalog 未缺损。

**当前集成版真实反例**：[probe-schema.json](probe-schema.json)、[probe-summary.json](probe-summary.json)。使用原脚本建立源库、真实 dump、停止源库、真实恢复目标库后，仅在自有目标注入：

```sql
ALTER TABLE vka_billing.operations DROP CONSTRAINT operations_response_id_key;
DROP INDEX vka_billing.billing_operations_recover;
ALTER TABLE vka_billing.operations ALTER COLUMN overrun DROP DEFAULT;
```

注入前后 inventory 完全相同，脚本仍 **exit 0 / status=passed / stage=complete**。进一步在会自动回滚的事务内，给同一 unknown response 复制一笔 operation（新 operation_id/dispatch_token），实际插入成功；回滚后未改变持久行。这证明丢失的是实际约束语义，而不只是无关 DDL 文本。反例不声称真实 pg_restore 自行漏掉该约束，也不声称能绕过 dump SHA：故障在成功恢复后注入，用来测试验收门禁是否能发现。

建议实现者将独立 catalog/schema 摘要纳入恢复前后门禁，覆盖约束及其有效性、索引/谓词、默认值、函数/trigger/view、extension 等实际依赖；规范化须识别 PG 的等价表达式整理，不能直接比较所有 pretty-print 文本。缺损时应非零退出，保留失败报告。当前缺口不足以支持完整 schema 一致的签收。

### F2 / P2：JSON 解码丢失精度，两个不同 JSONB 行可产生同一 hash

位置：`scripts/verify_backup_restore.py:252–264`。`SELECT to_jsonb(t)` 先经 psycopg 默认 JSON 解码成为 Python float，再由 canonical/json.dumps 编码，无法保留任意 PostgreSQL JSONB 小数精度。

**真实 PG/helper 反例**：[hash-precision.json](hash-precision.json)、[hash_precision.py](hash_precision.py)。自有小表的一行从 `{"value":0.10000000000000000001}` 改为 `{"value":0.10000000000000000002}`；PG 的 JSONB 比较确认两者不同，但两次 inventory 的逐表内容 SHA 均为 `16d56c2de5f078b20611a72c2fce02630a70b0de4acd88693840ff314b98436c`，整体 SHA 也相同。探针 exit 0 表示反例复现成功，绝非内容未变。

边界：这是实际 inventory helper 对合法任意 JSONB 的反例，**没有宣称当前固定 88 行样本包含这些小数，也没有把它包装为该固定样本整条 main 的假通过**。当前固定样本的原文与整数预算篡改能检出（见下）。但 `all_table_contents_equal` 不能由这种有损解码普遍推出。

建议避免经 float 重编码，例如在固定同版本 PG 中保留 `to_jsonb(t)::text` 的精确数字文本，或使用真正无损且确定性的 JSON/数值规范化，并补高精度数值反例。

## 源版本与主集成修订

作者原冻结：

| 文件 | SHA256 |
|---|---|
| scripts/verify_backup_restore.py | 1625580829c93db40d7951b0d0c5bb514f7d20cce9955e6e9711101ed7f513f8 |
| tests/test_backup_restore_tool.py | 90473957f64d3025859777fd310f6dac23b436ed9980b80411c08da64cb64b91 |

复核中用户通知主集成修订，当前复核和新增反例使用：

| 文件 | SHA256 |
|---|---|
| scripts/verify_backup_restore.py | 2703d62740aa0b07c50b9f81e36956f1c290ba728af593a54f97f34d181e858d |
| tests/test_backup_restore_tool.py | 9745b389cfffd5fe61fbbf55f79e35d92d73a63387e03075c8b84bb587ec8642 |

差异完整保存在 [main-integration.diff](main-integration.diff)：临时变量/目录 home→task_config/config；run_tool cwd 改用 DEV015_WORK_DIR；PGPASSFILE/PGSERVICEFILE/PGSYSCONFDIR 指向私有 config；保留原 HOME；对应 cleanup 测试断言同步。没有其他差异。当前源码只读副本在 [reviewed-source](reviewed-source/)。原作者冻结副本与旧报告未改，不能把旧 BGE 报告改标为新源码亲测。

## 独立执行的精确结果

| 执行 | 源版本 | 退出/结果 | 证据 |
|---|---|---|---|
| 17 离线测试首次重放 | 作者冻结版 | 0；17 passed in 0.14s | offline-tests.log |
| ruff check / format --check | 作者冻结版 | 均 0 | ruff-check.log / ruff-format.log |
| 基础恢复 base-sandbox | 作者冻结版 | 1；source_cluster_init / pg_tool_failed | base-sandbox.json/.log |
| 基础恢复 base-native | 作者冻结版 | 0；passed/complete | base-native.json / base-native-audit.json |
| 17 离线测试重验 | 当前集成版 | 0；17 passed in 0.14s | offline-tests-integrated.log |
| ruff check / format --check 重验 | 当前集成版 | 均 0 | ruff-check-integrated.log / ruff-format-integrated.log |
| integrated-native 首次 | 当前集成版 | 1；source_cluster_init / pg_tool_failed；自定义证据路径过长导致 socket 创建失败 | integrated-native.json、对应 source-postgres.log |
| 缩短审查证据路径后的 v2 | 当前集成版 | 0；passed/complete | v2.json / v2-audit.json |
| schema catalog 对照 | 当前集成版 | 1；审查 hook 的严格字符串断言失败，原 pg_restore 已成功；等价差异另分析 | schema-baseline.json、schema-catalog.json、schema-catalog-analysis.json |
| 六个故障注入 | 当前集成版 | harness 0；每个原工具退出见下一表 | probes.log / probe-summary.json |
| 高精度 JSONB 摘要反例 | 当前集成版 | harness 0，成功复现 F2 | hash-precision.json/.log |

v2 真实恢复的独立观测：

- 两个 `pg_control_system().system_identifier` 分别为 `7704574229361346177`、`7704574235447236384`，数据目录/Unix socket 均不同且属于本审查目录。root/socket 为 0700；SHOW listen_addresses 为空，socket_permissions=0700。
- 源库先停止，实际连接收到 OperationalError；然后目标独立 initdb/启动/恢复/仓储读取。不是仍读源 DSN。审查 hook 只增加只读观测，不替代原始断言。
- 污染继承 PGHOST/PGHOSTADDR/PGPORT/PGDATABASE/PGUSER/PGSERVICE/PGSERVICEFILE/PGPASSFILE/PGOPTIONS/VKA_DATABASE_URL/VKA_API_TOKEN/LIBPQ_PATH 后，PG/VKA 重定向被移除。每次 PG 工具调用 HOME 与父进程相同；DEV015_WORK_DIR 为自有 config，passfile 空且 0600。见 v2-audit.json。
- 34 张表、88 行（含 2 张物理向量表）逐表内容/列摘要一致，总 inventory SHA `bd1b6a6a9d04a2ef26e70d9786435967c02a25dbb431c971a2d31085960f47af`。sequence 清单为空，因此 sequence_state_equal 只是空集一致，未实际覆盖非空 sequence 恢复。
- 备份时间 `2026-11-05T06:42:58.115102+00:00`；90904 bytes；dump SHA `f0b193e1d4d53c06899b303d3b8e00bb039a4fbbb0301b4b1e52c6484eb819f8`；dump 0.041s。restore_seconds=0.176，包含本次审查恢复 hook 的只读 catalog/operation 查询开销，不能当纯 pg_restore 基准。
- 原始 HTML/TXT 字节与各自 SHA/长度、规范化版本、块/span/引用、active/retired 旧物理向量、来源 deleted/never-seen tombstone、完整消息/长文本分批事件、更正与删除记忆、queued/succeeded 任务/事件均由真实仓储读取及逐表对照覆盖。样本不是 PDF；来源 requests 表为 0 行，未测真实网络采集。
- 独立 SQL 读得 dispatching=(reserved 20, actual NULL)、unknown=(20,NULL)、settled=(20,8)；总 spent=8/reserved=40。unknown/dispatching 的相同响应重复 admit 返回现存 operation 且无 dispatch_token；索引/仓储检查后 inventory 未变。恢复没有启动 API、业务 worker、Redis 或供应商调用。报告内 external_fetches/supplier_calls/business_workers_started 是静态声明，不能当独立网络计量；本结论结合代码路径、显式自有 DSN、无 worker/供应商调用点和真实重入回执。
- 旧向量使用合成单位向量，搜索只返回 live，resolve 成功，被删 chunk 引用为空，迟到上传被拒且库存不变；没有把这一结果算成真实 BGE 编码。

额外 catalog 对照：6 schema、96 relation（表+索引等）、365 列、155 约束、62 索引、120 函数、6 非内部 trigger、2 extension。仅 `vka_chat.responses.chat_stream_bound` 的 CHECK 从 `(A AND B) AND (C AND D)` 被 PG 恢复为 `A AND B AND (C AND D)`，操作数/其他 metadata 全同；这是 AND 结合律的等价括号整理。最初审查断言的 exit 1 **保留不覆盖**，单独分析说明其为审查器过严而非源实现恢复故障。此对照不覆盖 owner/ACL、cluster roles、数据库 locale/tablespace/所有 PostgreSQL 对象种类。它证明本次样本实际 schema 保留，无法消除 F1 的漏报反例。

## 新增负面探针

所有 full-run 探针均从新自有 source/target 开始，实际执行 dump/restore；只有“dump_failure”和“cleanup_failure”的指定故障点采用审查注入。原脚本内 checksum/missing/nonempty/truncated_archive 四个负例也随每次 full-run 实际执行。

| 探针 | 原工具退出/报告 | 判定 |
|---|---|---|
| 删除唯一约束、索引、默认值 | 0 / passed / complete；inventory 不变，重复响应 operation 可插入 | F1，漏报 |
| 翻转两个原件首字节，保留长度/存储 SHA 字段 | 1 / restore_inventory_compare / restored_inventory_mismatch | 正确拒绝 |
| billing.operations 加 nullable 列 | 同上 | 正确拒绝 |
| unknown 预留 20→1 | 同上 | 正确拒绝 |
| pg_dump 前注入静态错误 | 1 / pg_dump / review_dump_failure | 正确失败；源库清理 |
| 目标 cleanup 前模拟拒绝 | 1 / cleanup / owned_cleanup_failed | 正确失败；当时 data/dump 保留 |
| 高精度 JSONB 两个不同值 | helper inventory 相同，PG 比较不等 | F2，摘要漏报；非整条固定样本 main |

cleanup 故障报告没有被后续成功清理改写。审查者随后调用原 cleanup，只回收自己该次创建的目标 PG；记录在 probe-summary.json。保留 dump SHA `6d38f986ed72118bf096225704510d92a093aa83e9cc8bdf2eca083b14780bd6` 后，删除自有 dump/config。该探针是模拟清理拒绝，不能冒充真实 pg_ctl 停机失败；实际失败分支的行为另由原 17 离线测试覆盖。总体报告必须同时看进程退出码和顶层 status；cleanup 失败时嵌套 restore.status 可以仍是 passed。

## 真实 BGE 的只读证据与边界

没有重新加载或重跑 BGE，避免与主的单模型 API 并发占用高内存。已读取作者最终报告、原资产及清单，独立逐文件核验本地字节 SHA/长度：7 files / 2284696739 bytes，revision `5617a9f61b028005a4858fdac845db406aefb181`，assets SHA `f4579bbdb7975ed00c129827e5c7377d5678b1b088a50c79b14453cb2219de0b`；详细文件 SHA 见 author-and-assets-audit.json。仅分块读文件校验，未创建编码 session。

作者 `real-bge-final.json` 文件自身 SHA 是 `b33154038458d47a3d0dcfbe847393e69f1e011c1dc34e03502c91814165f092`；其中 backup.sha256 `be56c83545a3a490f6f0bb18b2af2de221c985036cca6d687ea1a4682e0cd1eb` 是 **dump** 的 SHA，不是 JSON 文件 SHA。作者 base-final-poisoned.json 文件 SHA 是 `70d8355c8c73a470f72f6c4e60ba2b9cd2ea0ace2ae724d3f0c1ab0fb292a76e`，其中 dump SHA `b48ffac0b59019f79e23ac21cef516d654292eecf9fe67c3bf0254f4fdf43afa`。均与作者 freeze-and-cleanup.json 相符。

该 BGE 报告对应**作者旧冻结源码**：基础恢复和旧索引先通过，随后对全部存活事实（仅 1 live 来源/1 块）真实 CPU 编码、发布新代、SearchService search/resolve，3.491s；保留 chat/billing/source 及 vector facts，旧聊天 delivery snapshot 切代后拒绝，model_approval=false。代码确实从恢复库读取完整当前未删正文，另走 encode_vectors/SearchService；并非把旧合成单位向量检查当重建。作者 dump/PG 已回收，不能从其现存报告独立重建原运行现场。当前 HOME 修订版的真实 BGE 仍为**未亲自执行**，不将只读核验冒充独立实测。

## 原失败保留

- 作者 base-first.json：source_cluster_init / pg_tool_failed；作者 initdb-probe-*/probe.txt 实际记录 `shmget ... Operation not permitted`。base-second.json / base-third.json：seed_repository_fixtures / verification_failed；第三次 stack 指向 billing.admit snapshot 校验。早期脚本 SHA 不同；仅作者回执说明修复原因，未将其当新源码失败。
- 作者 base-fourth/real-bge-first 为中间成功实现，最终以 frozen SHA 的 final 报告为准。七份作者 JSON 报告 SHA 在复核末再次核对，全部与原 freeze 一致。
- 本复核 base-sandbox.json：initdb 调用失败，阶段/类型/行号保留；run_tool 丢弃 stderr，因此本次只能确认静态 pg_tool_failed，不能把作者早期 shmget 原因当成本次已独立诊断。
- integrated-native.json：因审查者自定义证据子目录较长，PG 日志为 `could not create any Unix-domain sockets`；只缩短审查目录为 v2-evidence 后通过。原失败报告/PG 日志保留，不归因为 HOME 修订回归。
- schema-baseline.json：上述审查 hook 的字符串断言过严，单独分析等价差异，不覆盖原失败。
- 首次最终资源审计使用 `*.dump` 全为空的断言，exit 1：实际仅残留两份原离线测试生成的 14-byte `PGDMP tampered` 合成文件，不是可恢复 archive 或数据库。这一过宽断言与清单保留为 final-audit-first.json；最终审计明确区分合成测试输入和真实演练 dump，不删除失败证据以让清单变绿。

## 精确命令与重放说明

cwd 均为 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`；Python 3.11.16、PG17.11/Homebrew、pgvector0.8.6、psycopg3.3.7；已安装依赖，无 uv sync/install。所有 Python 用 -B/PYTHONDONTWRITEBYTECODE，pytest 禁 cacheprovider 并把 basetemp 指向本目录；ruff 用 --no-cache。

```sh
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review .venv/bin/python -B -m pytest -p no:cacheprovider --basetemp=/private/tmp/vka-dev015-backup-review/pytest tests/test_backup_restore_tool.py -q
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review .venv/bin/python -B -m pytest -p no:cacheprovider --basetemp=/private/tmp/vka-dev015-backup-review/pytest-integrated tests/test_backup_restore_tool.py -q
env PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff check --no-cache scripts/verify_backup_restore.py tests/test_backup_restore_tool.py
env PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff format --check --no-cache scripts/verify_backup_restore.py tests/test_backup_restore_tool.py
```

基础重放命令（依次把末尾 label 用为 `base-sandbox`、`base-native`、`integrated-native`、`v2`；对应版本见结果表）：

```sh
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review PGHOST=/private/tmp/dev015-review-unowned PGHOSTADDR=203.0.113.1 PGPORT=1 PGDATABASE=unowned PGUSER=unowned PGSERVICE=unowned PGSERVICEFILE=/private/tmp/dev015-review-do-not-read PGPASSFILE=/private/tmp/dev015-review-do-not-read PGOPTIONS='-c search_path=unsafe' VKA_DATABASE_URL=postgresql://invalid/unowned VKA_API_TOKEN=synthetic-review LIBPQ_PATH=/private/tmp/dev015-review-do-not-load .venv/bin/python -B /private/tmp/vka-dev015-backup-review/run_base.py v2
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review .venv/bin/python -B /private/tmp/vka-dev015-backup-review/probes.py
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review .venv/bin/python -B /private/tmp/vka-dev015-backup-review/schema_compare.py
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review .venv/bin/python -B /private/tmp/vka-dev015-backup-review/hash_precision.py
```

真实调用将 stdout/stderr 重定向到同名 `.log`（如 `> /private/tmp/vka-dev015-backup-review/v2.log 2>&1`）；实际 PG 运行使用已授权的 require_escalated，经工具审批，无自动审批拒绝。wrapper 通过 importlib 加载仓库原文件，只将模块 EVIDENCE 改到本目录；base wrapper 额外包装 start/stop/restore/run_tool 记录只读观测，没有替代真实 PG。schema/probe wrapper 的注入点都在自身源码。run_base 的 HOME 观测 hook 是在用户通知新源码后加入，旧版 base-native-audit 不包含该新增环境字段。

**不可直接重用已有 report/basetemp 路径运行上述命令**：已有报告有 O_EXCL 保护，pytest basetemp 重用会清空目录。复验须在自己新目录、改 wrapper 的 OUT/EVIDENCE/report 名称，保留本次证据；wrapper 文件及当前源码快照可供审查。主 HOME 修订 diff 已保存，旧作者源码位于原 frozen/，旧命令只作为历史执行记录，不保证现在硬编码导入路径能重新选到旧版本。

模型资产校验精确 API：使用当前 `.venv/bin/python -B` 调用 `vka_core.model_assets.load_manifest(Path('evals/bge-m3-cpu-v1/assets.json'))` 和 `verify_assets(Path('models/bge-m3-5617a9f'), manifest)`，逐个读取7文件；未调用 encode_vectors。作者报告核对使用 hashlib.sha256 对文件原字节计算。

## 清理与验收边界

实际演练 PG 全部停止、数据目录删除；最终审计无自有 postgres 进程、postmaster.pid、PG_VERSION 或真实 archive。两份 pytest checksum 测试的假 dump 输入保留并单列。cleanup 故障时的数据保留、随后由审查者回收的两个阶段分别留存；未碰作者原 run 目录或其他已有服务。

报告为停写、合成小样本、同机 PG17 的恢复工程证据。实际生产仍须停 API/worker、核对备份点后的删除/费用事件；未验证 RPO、保留期限、物理擦除、跨机器/跨大版本、生产体量、DeepSeek 质量、自动补采或 MVP 最终完成。F1/F2 修复前不建议把该工具作为完整性验收已通过交付；当前基础恢复、17 测试和只读 BGE 资产核验的成功仍有效。
