# DEV-015 A/helper 最终冻结版独立复验

结论：**原 F1/F2 对应反例已修复，非空 sequence 与 CHECK 等价/OR 差异复验通过；新发现 F3 / P2，A/helper 暂不签收。** F3 是现有外键内部触发器启用状态漏报，真实完整恢复流程仍会假通过。未修改实现，也未为签收忽略该缺陷。

复核者：Pasteur 原独立上下文；日期 2026-11-05。范围仅 A 备份恢复工具、相邻 helper 和两份测试；未执行 B/local_mvp、被平台中断的 B 探针、Git/BM/消息工具、新 Agent、安装、网络、外部 DSN 或付费调用。全部新进程/对象均为本复核新建的私有 PG17。新证据位于 [final/](final/)，原红报告 [REVIEW.md](REVIEW.md) 与原 86 项证据保持不变。

## F3 / P2：过滤内部触发器导致外键已失效仍报告完整性通过

位置：仓库 `scripts/pg_snapshot.py:90–95`，特别是 `AND NOT t.tgisinternal`。helper 记录用户 trigger 的启用状态，却整体排除了外键依赖的内部 RI trigger。constraints 的定义/validated 等字段不能替代这些触发器的实际启用状态。

独立真实反例：[final/it.json](final/it.json)、[final/it-audit.json](final/it-audit.json)、[final/replay_internal_trigger.py](final/replay_internal_trigger.py)。原工具新建两个自有 PG，真实 dump、停源库、恢复目标后，仅对该次自有目标执行：

```sql
ALTER TABLE vka_billing.operations DISABLE TRIGGER ALL;
```

结果：

- 表上的 **8 个内部 RI trigger** 从 `tgenabled='O'` 变成 `'D'`；该表没有需混入本反例的用户 trigger。
- 在禁用前，用新 operation_id/dispatch_token/response_id 复制一笔 unknown operation，引用不存在的 response，真实插入遭 `ForeignKeyViolation` 拒绝。
- 禁用后，同样构造的孤儿 operation 可以插入。两次试插均处于单独的 force_rollback 事务，未保留额外行。
- 表行/列摘要、sequence 状态、**catalog 和整体 inventory 全部相同**。注入前后 inventory SHA 都是 `d7b1d30bee558597e7af2af37869a995be10de070c2ad52067fc26f553de1b86`。
- 原工具继续完成全部业务读取和旧索引验证，**原生退出码 0、status=passed、stage=complete、schema_catalog_equal=true**。这是真实错误通过，不是将预期失败包装为成功。
- source/target cleanup 均成功，实际数据和 dump 已回收。

这不声称正常 pg_restore 自行禁用外键，也不声称无权限者可修改私有 PG；它与原 F1 一样，是恢复完成后的 schema 故障注入，验证门禁能否识别实际语义缺损。这里缺损的是当前业务库真实使用的外键保护，并非未来才可能添加的对象。

建议：补内部约束触发器的启用/延迟执行等有效状态比较，按约束、所属/引用表、触发函数/类型等稳定逻辑身份绑定。**不能简单把内部 tgname 或原始 pg_get_triggerdef 全部放入摘要**：`RI_ConstraintTrigger_*_<OID>` 名称带 OID，源/恢复可不同，需可靠规范化并实测 roundtrip，防止引入新假失败。补本反例的真实负例，使其非零退出；原 F1/F2、CHECK 与非空 sequence 必须保持通过。

## 四文件冻结与原件保护

开跑前、每个真实重放进程启动前及末尾均核对以下 SHA256；全程未漂移：

| 文件 | SHA256 |
|---|---|
| scripts/verify_backup_restore.py | 10dbd7cf681e110bc0658fdd77a414bda15a1284af4ddbfc1cf61f48f4f30cc7 |
| scripts/pg_snapshot.py | 7744e6b6f12186315e8135a61dbf29cf7d20ae6e27cf36b7813ffb6c0802ec49 |
| tests/test_backup_restore_tool.py | ab5afda8bbf8df519a53fc95051a089753cdf415c674f416332fd47a2c1589d1 |
| tests/test_pg_snapshot.py | 78d1952d91fb9ca166e0fc0918ccb09ee89693075889212afac0cbcfaba5bbc9 |

与作者 `/private/tmp/vka-dev015-backup-fixes/RECEIPT.md` 一致。四文件只读副本在 final/frozen-source/。主集成 HOME 修订保持：DEV015_WORK_DIR/config 用作工具工作目录，原 HOME 不变，PGPASSFILE/PGSERVICEFILE/PGSYSCONFDIR 显式指向自有文件。真实重放的每次 PG 工具调用均另有 HOME/环境断言。

原红报告 SHA256 `df7e5966da92432961e8dc5336ede463edbdd93ee19623cdf12339da55941786`，旧 SHA256SUMS.json 的 86 项逐一重验不变；旧清单自身 hash 也不变。作者原 backup/ 与 backup-fixes/ 顶层原件的起止 hash 全部一致。见 final/frozen-inputs.json、final/resource-and-freeze-audit.json。本轮没有覆盖任何原失败报告。

## 原 F1/F2 独立复验

原 F1 组合反例在 final/m1 重新完整执行：恢复后删除 `operations_response_id_key`、`billing_operations_recover`、`overrun` 默认值，另在回滚事务证明同 response 的重复 operation 确实可插入。行摘要仍不变，但 catalog 改变，**新工具 exit 1 / restore_inventory_compare / restored_inventory_mismatch**。并非通过修改行数才触发失败。

三个独立拆分反例也重新运行：

| 证据 | 注入 | 行/sequence 状态 | catalog 变化类别 | 原工具退出 |
|---|---|---|---|---|
| m1 | 原 F1 三项组合 | 不变 | relations/columns/indexes/constraints | 1，完整性拒绝 |
| m2 | 仅删响应唯一约束 | 不变 | relations/indexes/constraints | 1，完整性拒绝 |
| m3 | 仅删恢复索引 | 不变 | relations/indexes | 1，完整性拒绝 |
| m4 | 仅移除默认值 | 不变 | columns | 1，完整性拒绝 |
| m5 | JSONB 小数末位变化 | 行变，sequence 不变 | 不变 | 1，完整性拒绝 |

原 F2 的两个精确值 `0.10000000000000000001`、`0.10000000000000000002` 独立复现于新自有 PG，PG 确认 JSONB 不等；修复后行摘要不同。额外只改 numeric(30,20)，摘要也不同，而 catalog 保持相同。证据 final/helper-fixtures-v2.json：

- 改前行 SHA：`d5f66d60ed374f2edc4ead369af535923b97f1e1e268baceb1a2fa6e07c4dbb7`
- 仅 JSONB 变化后：`6dd964b8d118384c7bb253d17d41af7730a85303104f121b861e3b1b8bab9818`
- 再变 numeric 后：`f14ce88212c68e564c5156f585e3a302a4c45f5fe1cb665ad66ef70ea0901f0e`

代码改用 `SELECT to_jsonb(t)::text`，Python 仅排序和对字符串列表做有边界的编码/hash，数字不再经过 float 解码。m5 又独立验证该内容变化会让整条 main 失败，补足只验 helper 的边界。helper fixture 含额外 numeric 列，故不能将这里的 SHA 与旧单列小表 SHA 作逐值比较；验证的是各自同表变更前后。

## 真实基线与非空 sequence

final/m0.json：**原生 exit 0 / passed / complete**；不是作者报告重标。

- 两个独立 system_identifier：source=`7704583331638819368`，target=`7704583337743538833`；自有不同数据/Unix socket 目录，root/socket 0700，listen_addresses 为空，socket_permissions=0700。
- 源库先停并实际不可连接，再恢复和读取目标。35 表/90 行保持一致：保留原 34 表/88 行业务样本，新增一张两行精度诊断表。
- 所有原始 HTML/TXT、规范化正文/版本、块/span、旧代向量/引用、消息/文本事件、记忆更正/删除、队列与 tombstone 断言仍通过。spent=8、reserved=40，unknown=20 与 dispatching=20，重复 admit 不给 dispatch_token；无业务 worker/供应商外呼重放。
- dump 时间 `2026-11-05T07:18:17.393854+00:00`，93310 bytes，SHA `7392efa44d6be5fca453c1b7b64d4be728740040c8b06fc4f259c8766dfb6d34`；dump 0.040s。报告 restore_seconds=0.137，包含本审查 restore hook 的只读观察开销，不作为纯恢复性能指标。
- inventory SHA `b87a469ad902f27fe1d231756ae440b3645d592ebf5e5e6279053f4bfbcd8a86`；catalog SHA `abe55e1a5e11e24b190cdc5f9a19dd7e76b3d6a39d5cd288ca813f8679681c3c`，源/目标相同。

sequence 现在是真正非空状态比较：

| sequence | 源/恢复状态 |
|---|---|
| vka_restore_probe.precision_id_seq | [108, true]，identity 已由两次插入推进，start=101/increment=7 |
| vka_restore_probe.uncalled | [700, false]，尚未调用，start=700/increment=3 |

追加三条完整双集群负例：m6 对 uncalled 调一次 nextval，变成 `[700,true]`；m7 仅把 increment 改为5，状态不变但 catalog.sequences 改变；m8 将 identity sequence setval 为 `[115,true]`。三条均 **exit 1 / restore_inventory_compare / restored_inventory_mismatch**。因此值、is_called 和序列配置分别得到实际覆盖。

每条 full-run 都原样执行原工具 checksum 篡改、目标不存在、目标非空、真实截断 archive 的单事务回滚负例。没有接外部库或用已有数据目录注入。

## CHECK 等价与 OR 差异

实际恢复正例 final/m0-audit.json 保留两端原文：

```sql
-- source
CHECK ((((stream_seq >= 0) AND (stream_seq <= 512)) AND ((batch_seq >= 0) AND (batch_seq <= stream_seq))))
-- restored
CHECK (((stream_seq >= 0) AND (stream_seq <= 512) AND ((batch_seq >= 0) AND (batch_seq <= stream_seq))))
```

**原文确实不同，catalog 相同且 main 通过。** helper 使用同一 PG17 的 TEMP LIKE 空表 ADD CHECK NOT VALID、pg_get_expr、DROP 迭代至固定点，最多8轮，不收敛则异常；没有删除括号或手写 AND/OR 重排。

独立语义负例 final/helper-fixtures-v2.json：

```sql
CHECK ((a>=0 OR b>=0) AND a<=512)
CHECK (a>=0 OR (b>=0 AND a<=512))
```

两者约束摘要分别是 `a6f552c101de12cb3d51fc7f950f40cc5816507f94282fb4c9ba60f3f1e37ed3`、`3da9d7b7fc558b9aeb9b541d7ae5998acd8a0da530e72fdd99c1f430124a67e8`。对同一行 `(600,-1)`，SQL 真值为 false/true，实际插入左侧被 CHECK 拒绝、右侧成功后回滚；不是只比较两个不同字符串。

36 项原测试还实际覆盖 helper 对 caller 事务、GUC、TEMP 的正常/异常回滚、read-only/read-committed 拒绝、dict row factory、用户 trigger 开关、函数/view/schema/extension/sequence 配置、约束验证状态、索引谓词及 owner/ACL 排除。**用户 trigger 测试通过不能替代 F3 的内部 trigger 反例。**

## 测试、命令与失败留存

cwd=`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`，已有 `.venv` Python3.11.16、PG17.11/Homebrew、pgvector0.8.6；无依赖安装。实际 PG 启动使用用户已授权的工具 require_escalated，均获批，无自动审批拒绝。

```sh
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review/final DEV015_SNAPSHOT_PG=1 .venv/bin/python -B /private/tmp/vka-dev015-backup-review/final/run_tests.py > /private/tmp/vka-dev015-backup-review/final/tests.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff check --no-cache scripts/verify_backup_restore.py scripts/pg_snapshot.py tests/test_backup_restore_tool.py tests/test_pg_snapshot.py > /private/tmp/vka-dev015-backup-review/final/ruff-check.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff format --check --no-cache scripts/verify_backup_restore.py scripts/pg_snapshot.py tests/test_backup_restore_tool.py tests/test_pg_snapshot.py > /private/tmp/vka-dev015-backup-review/final/ruff-format.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review/final .venv/bin/python -I -B /private/tmp/vka-dev015-backup-review/final/matrix.py > /private/tmp/vka-dev015-backup-review/final/matrix.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review/final .venv/bin/python -I -B /private/tmp/vka-dev015-backup-review/final/helper_fixtures.py > /private/tmp/vka-dev015-backup-review/final/helper-fixtures.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review/final .venv/bin/python -I -B /private/tmp/vka-dev015-backup-review/final/helper_fixtures_v2.py > /private/tmp/vka-dev015-backup-review/final/helper-fixtures-v2.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review/final .venv/bin/python -I -B /private/tmp/vka-dev015-backup-review/final/replay_internal_trigger.py internal_trigger it > /private/tmp/vka-dev015-backup-review/final/it.log 2>&1
```

run_tests 启动 pytest.main，参数原样为 `-p no:cacheprovider --basetemp=/private/tmp/vka-dev015-backup-review/final/pytest tests/test_backup_restore_tool.py tests/test_pg_snapshot.py -q`。新测试 fixture 的 evidence 硬编码作者 fixes 目录；审查 plugin 仅在收集后把该测试模块中精确的 `Path('/private/tmp/vka-dev015-backup-fixes')` literal 映射为本轮 final/tf，其他 Path 调用照常，**测试断言和四源码不改**。见 final/test-fixture-redirection.json。结果 **exit 0；36 passed in 1.07s，无 skip**。ruff check、format 均 exit 0，4 files already formatted。

matrix 顺序启动的精确 argv 和污染环境逐条在 final/matrix-results.json；它调用当前 venv Python `-I -B final/replay.py <mode> <label>`：base/m0、combined/m1、constraint/m2、index/m3、default/m4、precision/m5、sequence_called/m6、sequence_config/m7、identity_state/m8。污染 PGHOST/PGHOSTADDR/PGPORT/PGDATABASE/PGUSER/PGSERVICE/PGSERVICEFILE/PGPASSFILE/PGOPTIONS/VKA_DATABASE_URL/VKA_API_TOKEN/LIBPQ_PATH；全部指合成不可用值。工具清除重定向，HOME 保持，工作目录和空 passfile 为自有 config。审查 wrapper 仅重定向模块 EVIDENCE 并增加只读观测/指定的目标故障注入，未替代真实 PG 操作。

| 执行 | 原生退出/原报告 | 解释 |
|---|---|---|
| 36 测试、ruff 两项 | 均 0 | 成功 |
| matrix 总驱动 | 0 | 9 个结果都符合当时的成功/失败预期 |
| m0 | 0 / passed / complete | 真实基线成功 |
| m1–m8 | 各 1 / failed / restore_inventory_compare / restored_inventory_mismatch | 故意注入被正确拒绝；原失败 JSON 保留 |
| helper_fixtures 首轮 | 1 / AssertionError；helper-fixtures.json outcome=failed | 审查 fixture 过严，见下；保留源码、log、JSON |
| helper_fixtures_v2 | 0 / outcome=passed | 独立原 F2、CHECK 和 OR 证据完成 |
| 新 F3 / it | **0 / passed / complete** | 不符合完整性验收预期，已优先报告用户，未改标失败隐藏错误通过 |

首轮 helper fixture 额外要求它的 CREATE TABLE CHECK 在重解析时原文必须变化，但该 CREATE TABLE 已存固定点，原文未变、catalog 也确实相同。失败是审查者的额外假设，不是 helper 恢复缺陷；后续新文件 v2 仅移除“原文必须变”的断言，保留 catalog 相同断言和全部后续负例，输出到新 JSON/log。真正原文不同的正例由 m0 真实源/恢复独立覆盖，未用已相同文本冒充。首轮 cleanup 已成功。

不得直接重用已有 report/basetemp 重跑：report 有 O_EXCL，pytest 会清空复用的 basetemp。需用新私有目录/label；本轮及原红证据已冻结。

## 主证据与未亲自重跑的部分

已只读核对 `/private/tmp/vka-dev015-main/backup-bge-format2.json`：文件 SHA `abb4cb31d58fd9753a845ff514dc4ac4a4fa5fef1fb4d981ba06b86fcc521029`，绑定本轮 script10db…/helper7744…完整 SHA；status=passed，真实 BGE 重建全部存活事实 1 来源/1 块、search/resolve、旧聊天交付快照失效，3.434s，assets 7 files/2284696739 bytes，model_approval=false。摘要与来源身份单列 final/main-evidence.json。

这是**主实跑证据**，不是本复核亲自加载 BGE；本轮未重跑模型。主第五轮 B stack 与71项定向通过是用户提供的主证据，不是我执行的 A/helper 测试，不用于抵消 F3。没有运行或复用 B 及任何平台中断的 B 探针。

## 资源关闭、边界与签收状态

最终 final/resource-and-freeze-audit.json：本轮所有 full-run source/target、pytest 自有 PG、两次独立 helper fixture 均有成功 cleanup。无本轮自有 postgres 进程、postmaster.pid、PG_VERSION 或真实 dump archive。仅保留原离线 checksum 测试的14-byte `PGDMP tampered` 假输入，SHA `21c92ee7a55b436ffcfd3d6766e2bc8a342902b884b44c440f29b248321c3f75`；未删失败证据以让资源清单变空。原作者证据和旧红报告起止 hash 不变。

helper 是同版本 PG17、停写、指定对象类别的 schema 校验；owner/ACL 按 --no-owner/--no-privileges 明确排除，不能称所有 PG 对象、cluster roles、服务配置、跨版本或生产恢复的完整保证。read-write 事务用于仅 TEMP 的 CHECK 规范化，正常/异常均回滚自身临时对象，caller 工作保持。此处已实测指定边界，**F3 则是当前业务依赖中的实际缺口，不能作为一般“未覆盖所有对象”免责声明略过**。

原 F1/F2 的具体缺陷、非空 sequence 与 CHECK/OR 复验可以确认修复；A/helper 整体仍请求变更，等待 F3 修复冻结后按原反例继续独立复核。停写合成恢复成功不代表生产 RPO、保留期限、物理擦除、DeepSeek 质量或 MVP 总体验收。
