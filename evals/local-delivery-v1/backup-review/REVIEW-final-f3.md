# DEV-015 A/helper F3 定向独立复验

**结论：F3 修复确认，可关闭。A/helper 在已明确的复核范围内通过，无新增待处理发现。** 原 F1/F2、非空 sequence、CHECK 等价/OR 差异的既有签收范围保持；本轮没有重跑旧9项矩阵或扩大通用 PG 对象审查。最终产品/集成签收仍由主协调者处理。

复核者：Pasteur 原独立上下文；2026-11-05。只读仓库与作者回执，新增文件仅在 `final-f3/` 和本报告。未执行 B、平台中断探针、外网/供应商、BGE、安装、Git/BM/消息工具或新 Agent。真实 PG 均为本轮自建、私有 Unix socket PG17，无外部 DSN。

## 冻结源码

已读取 `/private/tmp/vka-dev015-backup-f3/RECEIPT.md`；开跑前、两个真实重放进程启动前和结束时核对以下完整 SHA256，全部一致：

| 文件 | SHA256 |
|---|---|
| scripts/verify_backup_restore.py（未改） | 10dbd7cf681e110bc0658fdd77a414bda15a1284af4ddbfc1cf61f48f4f30cc7 |
| scripts/pg_snapshot.py | 35522a14818833006f1019e18b1ff84adb988facd16bfa0c173199bcf7c68fc5 |
| tests/test_backup_restore_tool.py（未改） | ab5afda8bbf8df519a53fc95051a089753cdf415c674f416332fd47a2c1589d1 |
| tests/test_pg_snapshot.py | f14a2fb165638394156b63bfb2d747614fe6a8559369fb8fe27c9ed5d7da42b5 |

四文件只读副本在 [final-f3/frozen-source/](final-f3/frozen-source/)。本次 helper 增加独立 `internal_triggers` 多重集摘要，catalog schema_version=2；以约束、所属/引用表、函数签名、触发类型/关联索引/父 trigger 等稳定身份绑定，包含 tgenabled/tgdeferrable/tginitdeferred。OID 只用于 JOIN，自动 tgname/原始 triggerdef 不进入该摘要。原 CHECK 固定点、精确 PG 文本和 TEMP/事务契约未修改；主 HOME 修订未回退。

## 独立执行结果

| 执行 | 原生退出/实际结果 | 证据 |
|---|---|---|
| 相关测试，一次调用 | **0；45 passed in 1.32s；无 skip** | final-f3/tests.log |
| ruff check / format --check | 均 0；2 files already formatted | final-f3/ruff-check.log、ruff-format.log |
| 真实 roundtrip | **0 / passed / complete** | final-f3/r0.json、r0-audit.json |
| 原 F3 故障注入 | **1 / failed / restore_inventory_compare / restored_inventory_mismatch** | final-f3/r1.json、r1-audit.json |
| 两例顺序驱动 | 0；两个原生结果均符合预期 | final-f3/pair.log、pair-results.json |

无意外验证失败。F3 负例的 failed JSON 与非零退出原样保留，没有改标 passed；驱动退出0表示“负例按预期被拒绝”，不替代原工具退出码。

### 正例：真实恢复时 OID 自动名称变化仍匹配

独立 wrapper 加载仓库原 A 文件，仅重定向 EVIDENCE、增加只读元数据观察。原工具真实新建 source，真实仓储建样本、pg_dump，停止源并实际确认连接不可达，然后在另一新建 target 上真实 pg_restore。未替代 PG 或仓储行为。

- source 与 target 的 **128 个内部 trigger 自动名称全部变化**：原始 `(schema,table,tgname,tgenabled)` 集合两侧各有128项独有项，完整清单保留在 r0-audit.json。
- 源/恢复完整 catalog 相同。`objects.internal_triggers={count:128, sha256:2fb0cd82a9c668c3708148873646b096b64db72c81c9cf3c60bf1ee6a7ba5d2c}`，没有把名称变化误判为缺损。
- 35表/90行及全部原有事实/原文/事件/记忆/旧向量/引用/tombstone 断言通过；总 spent=8、reserved=40，unknown与dispatching各20，重复 admit 无 dispatch_token，没有业务 worker 或外呼重放。
- 非空 sequence 恢复为 `precision_id_seq=[108,true]`、`uncalled=[700,false]`。已知 CHECK 等价括号原文仍不同，catalog 一致。原 F1/F2/CHECK 相关回归也在45项测试中实际执行，本轮未追加旧矩阵。
- dump：93300 bytes；SHA `7d9d14485fa8cd553eefeccf2ca597aef456c200dd5168f7c60b523e3d5d2377`；备份时点 `2026-11-05T07:43:50.448785+00:00`。报告绑定上述 script/helper SHA。

### 负例：原 F3 的实际外键失效被完整 A 拒绝

另一组全新自有 source/target 同样完成真实 dump、停源、恢复。仅对该次目标执行原反例：

```sql
ALTER TABLE vka_billing.operations DISABLE TRIGGER ALL;
```

独立观测：

- 同样8个 RI 内部 trigger 从 O→D。
- 故障前，引用不存在 response 的合成 operation 插入被真实 ForeignKeyViolation 拒绝；故障后可插入。两次探针均 force_rollback，没有保留额外行。
- **表行/列摘要、sequence 状态保持相同；catalog 唯一改变的分类为 `internal_triggers`。** 整体 inventory 由 `e38777a0da29d2e39212ff2e893e933b7e98388d0b2fd295903c3d2f6720f340` 变为 `d40f3650d5a748cf27971545d7863f44ad5ab00022cc5dd8375c1cdcac043e68`。
- 完整 A 因 restored_inventory_mismatch 非零失败，确实修复此前“外键失效仍 passed”的门禁缺陷。该报告 helper SHA 为35522a…，不能与旧7744…的错误通过混淆。

45项测试还包含插入侧/引用侧禁用、D/R/A执行模式、延迟状态、同约束重建后自动名称变化、deferrable unique recheck 内部 trigger；旧精度、CHECK/OR、事务/TEMP回滚回归无跳过。没有因只看计数而漏掉状态改变。

## 精确命令与路径隔离

cwd=`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`；现有 `.venv` Python3.11.16、PG17.11/Homebrew、pgvector0.8.6。真实 PG 工具调用按用户授权使用 require_escalated，均获批，无自动审批拒绝。

```sh
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review/final-f3 DEV015_SNAPSHOT_PG=1 .venv/bin/python -B /private/tmp/vka-dev015-backup-review/final-f3/run_tests.py > /private/tmp/vka-dev015-backup-review/final-f3/tests.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff check --no-cache scripts/pg_snapshot.py tests/test_pg_snapshot.py > /private/tmp/vka-dev015-backup-review/final-f3/ruff-check.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff format --check --no-cache scripts/pg_snapshot.py tests/test_pg_snapshot.py > /private/tmp/vka-dev015-backup-review/final-f3/ruff-format.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev015-backup-review/final-f3 .venv/bin/python -I -B /private/tmp/vka-dev015-backup-review/final-f3/run_pair.py > /private/tmp/vka-dev015-backup-review/final-f3/pair.log 2>&1
```

run_tests.py 调用 pytest.main，准确参数：

```text
-p no:cacheprovider --basetemp=/private/tmp/vka-dev015-backup-review/final-f3/pytest tests/test_backup_restore_tool.py tests/test_pg_snapshot.py -q
```

作者测试 fixture 硬编码 `/private/tmp/vka-dev015-backup-f3`。启动器仅在测试收集后将该测试模块中精确的单参数 Path literal 映射至本审查新 `final-f3/tf`，其余 Path 调用、测试断言与四源码不改；见 test-fixture-redirection.json。这样45项原断言真实执行，且不写作者证据。

run_pair.py 顺序子进程的精确 argv 保留在 pair-results.json：

```text
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -I -B /private/tmp/vka-dev015-backup-review/final-f3/replay.py base r0
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -I -B /private/tmp/vka-dev015-backup-review/final-f3/replay.py internal_trigger r1
```

本轮只执行这两个 full-run。A 自带坏 checksum、目标不存在/非空、截断 archive 单事务回滚负例随之执行；没有重跑旧9例或任何 B 测试。每次 PG 工具调用断言 HOME 保持，DEV015_WORK_DIR/passfile 属于新私有 config。

已有 report/basetemp 不得直接复用重跑；报告 O_EXCL，pytest 会清空复用的 basetemp。此处原生失败和所有日志已冻结。

## 原件保护、资源关闭与结案边界

[final-f3/resource-and-freeze-audit.json](final-f3/resource-and-freeze-audit.json) 记录：两个 full-run 的4个实际 PG，以及45测试使用的自有 PG 均 stopped=true/directory_removed=true；无本轮自有 postgres 进程、postmaster.pid、PG_VERSION 或真实 archive。仅保留14-byte `PGDMP tampered` 离线校验假输入，SHA `21c92ee7a55b436ffcfd3d6766e2bc8a342902b884b44c440f29b248321c3f75`，未为制造空清单而删证据。

两份旧清单分别86/92项及清单自身起止 SHA 不变；旧 REVIEW.md、REVIEW-final.md 与原反例保持冻结，作者 backup/、backup-fixes/、backup-f3/ 顶层原件也全部 hash 一致。本报告不覆盖旧结论，而是在明确新 helper/test SHA 下关闭已复验的 F3。

本结论限定同版本PG17、停写合成恢复和本项目已测对象类别，不声明通用全部PG对象、跨版本、生产RPO、owner/ACL、保留/物理擦除或产品最终验收。本轮未亲自重跑 BGE、B 或主71项检查。**A/helper 独立复核可关闭；原三项发现均已有对应冻结修复及独立证据。**
