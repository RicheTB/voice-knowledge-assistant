# DEV015 A/helper F3 修复冻结回执

实现与作者验证完成，等待 Pasteur 原上下文复验及主签收。仓库只修改 scripts/pg_snapshot.py、tests/test_pg_snapshot.py；A主脚本与原边界测试保持输入SHA。未改 B/docs/共享配置，未执行 Git/BM/消息工具，未派 Agent。所有新探针、报告和临时运行根目录仅在本 F3 目录。主 FORMAT2 需要使用新的 helper SHA 在新根验证，无需为本修改调整 B。

## 最终 SHA256

- `scripts/verify_backup_restore.py`（未改）：`10dbd7cf681e110bc0658fdd77a414bda15a1284af4ddbfc1cf61f48f4f30cc7`
- `scripts/pg_snapshot.py`（修改）：`35522a14818833006f1019e18b1ff84adb988facd16bfa0c173199bcf7c68fc5`
- `tests/test_backup_restore_tool.py`（未改）：`ab5afda8bbf8df519a53fc95051a089753cdf415c674f416332fd47a2c1589d1`
- `tests/test_pg_snapshot.py`（修改）：`f14a2fb165638394156b63bfb2d747614fe6a8559369fb8fe27c9ed5d7da42b5`

完整副本在 frozen/，两文件差异为 F3.patch，报告文件本身SHA及清理断言在 freeze-and-cleanup.json。frozen-inputs.json列出的旧原作者/前轮fixes/独立复核顶层报告及回执起止SHA全部相同，未覆盖旧证据。最终冻结后停止写入代码与证据。

## 实现与接口

`snapshot_catalog(conn)->dict` 接口、隔离级别/TEMP回滚契约、F1/F2和CHECK规范化逻辑不变。新增独立 `objects.internal_triggers` count/sha256，catalog schema_version从1升为2；启用状态与延迟执行状态属于恢复门禁的一部分。

用户trigger仍走原摘要；内部trigger不使用含OID的tgname或原始triggerdef。稳定身份包括：约束schema/所属表/name/type（通过tgconstraint解析），所属及引用表，触发函数schema/name/identity arguments（等价稳定regprocedure身份），tgtype，以及相应约束索引/父trigger的逻辑关联。摘要包含tgenabled、tgdeferrable、tginitdeferred与其他已存在的trigger属性。对象OID只用于catalog JOIN，不写入摘要；摘要是有计数的多重集，不按名称丢弃重复项。

该变化限定于同版本PG17项目当前约束行为，不声称通用所有PG对象覆盖。owner/ACL排除与原CHECK TEMP解析固定点均保留。

## 真实执行结果

- `roundtrip.json`：exit 0 / passed / complete。真正pg_dump→停源库→另一新PG17 restore。35表/90行及128个内部trigger的catalog完全一致。`roundtrip-audit.json`同时确认源/恢复的RI自动名称确实不同，但摘要相同；CHECK原文仍有已知等价括号差异，归一化catalog相同。
- 两个sequence仍为 `precision_id_seq=[108,true]` 和 `uncalled=[700,false]`；全部原事实、原文、对话记忆、任务事件、unknown预留、不重发、向量与tombstone断言通过。无业务worker或供应商调用。
- `disabled-ri.json`：新恢复目标只执行 `ALTER TABLE vka_billing.operations DISABLE TRIGGER ALL`，8个内部RI trigger O→D。真实孤儿operation插入在故障前被ForeignKeyViolation拒绝，故障后可插入；两次试插均force_rollback，未保留额外行。
- 注入后表行/列及sequence摘要不变；唯一改变的catalog分类是internal_triggers。完整A工具原生 **exit 1 / failed / restore_inventory_compare / restored_inventory_mismatch**，不再误报passed。负例原failed报告未改标成功，见disabled-ri-audit.json。
- `tests-first.log`：**45 passed in 1.39s，无skip**。原36项回归保留；新增9项实际PG测试：外键插入侧与引用侧禁用并证明孤儿语义；D/R/A三个执行模式；初始延迟/不可延迟两类变更；DROP/重建同一约束后RI名称不同但摘要相同；deferrable unique recheck内部trigger状态。旧F1/F2、高精度JSONB/numeric、OR分组与TMP异常回滚相关测试全部通过。
- `ruff-check.log` / `ruff-format.log`：exit 0；All checks passed / 2 files already formatted。

按照补充范围仅运行两个full-run（正例和F3负例），没有重跑旧F1/F2/sequence故障矩阵。A脚本自身原有checksum/missing/nonempty/truncated-archive负例随两个full-run照常执行。本轮未重跑B或BGE、未访问外网/供应商/其他库、未下载或新增依赖。

## 精确命令

cwd=`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`，已有Python3.11.16、PG17.11/Homebrew、pgvector0.8.6。真实PG使用工具require_escalated审批，均获准，无自动审批拒绝或环境阻塞。

```sh
env PYTHONDONTWRITEBYTECODE=1 DEV015_SNAPSHOT_PG=1 .venv/bin/python -B -m pytest -p no:cacheprovider --basetemp=/private/tmp/vka-dev015-backup-f3/pytest-first tests/test_backup_restore_tool.py tests/test_pg_snapshot.py -q > /private/tmp/vka-dev015-backup-f3/tests-first.log 2>&1
.venv/bin/python -I -B /private/tmp/vka-dev015-backup-f3/replay.py base roundtrip > /private/tmp/vka-dev015-backup-f3/roundtrip.log 2>&1
.venv/bin/python -I -B /private/tmp/vka-dev015-backup-f3/replay.py disabled disabled-ri > /private/tmp/vka-dev015-backup-f3/disabled-ri.log 2>&1
.venv/bin/ruff check --no-cache scripts/pg_snapshot.py tests/test_pg_snapshot.py > /private/tmp/vka-dev015-backup-f3/ruff-check.log 2>&1
.venv/bin/ruff format --check --no-cache scripts/pg_snapshot.py tests/test_pg_snapshot.py > /private/tmp/vka-dev015-backup-f3/ruff-format.log 2>&1
```

两条replay由同一Python驱动按上述argv顺序subprocess.run，exit code与结果在run-results.json。replay只重定向工具EVIDENCE到F3目录，包裹真实start/dump/restore以读取元数据或在指定新目标注入故障；没有替代真实数据库行为。每次PG工具调用还断言原HOME保持，DEV015_WORK_DIR/config修订没有回退。用-I证明邻接helper不依赖sys.path。

复验须新label/report/basetemp；旧report不可覆盖，pytest会清空重用的basetemp。不存在意外验证失败；disabled-ri的非零是必须保留的真实故障门禁结果。

## 清理

两次full-run的source/target均stopped=true、directory_removed=true，pytest自有PG同样有cleanup.json。最终无本轮postmaster.pid、PG_VERSION或真实dump archive。仅保留14-byte `PGDMP tampered` 离线测试假输入及模拟停止拒绝的人工sentinel；清单明确分开，不删除失败证据来制造空目录。冻结副本/报告/日志没有备份二进制、数据库或权重。
