# DEV015 A F1/F2 返工冻结回执

状态：实现与作者验证完成，等待 Pasteur 原上下文复验及主签收。仅修改/新增下列四个仓库文件；未改 B/local_mvp、共享配置、源码、任务票或文档，未执行 Git/BM/消息工具，未派 Agent。

输入为主集成脚本 SHA `2703d62740aa0b07c50b9f81e36956f1c290ba728af593a54f97f34d181e858d`，对应测试 SHA `9745b389cfffd5fe61fbbf55f79e35d92d73a63387e03075c8b84bb587ec8642`。保留 DEV015_WORK_DIR/config 私有目录及原 HOME，不回退主修订；新测试显式核验 HOME 不变。原作者所有顶层 JSON 报告和 RECEIPT.md 字节哈希在工作前后核对一致，见 old-evidence-sha256.json / freeze-and-cleanup.json。

## 四文件冻结 SHA256

- `scripts/verify_backup_restore.py`：`10dbd7cf681e110bc0658fdd77a414bda15a1284af4ddbfc1cf61f48f4f30cc7`
- `scripts/pg_snapshot.py`：`7744e6b6f12186315e8135a61dbf29cf7d20ae6e27cf36b7813ffb6c0802ec49`
- `tests/test_backup_restore_tool.py`：`ab5afda8bbf8df519a53fc95051a089753cdf415c674f416332fd47a2c1589d1`
- `tests/test_pg_snapshot.py`：`78d1952d91fb9ca166e0fc0918ccb09ee89693075889212afac0cbcfaba5bbc9`

冻结副本在 frozen/；相对主集成输入的完整补丁为 F1-F2.patch。全部真实报告的 script_sha256 与 snapshot_helper_sha256 都绑定以上实现/helper。主可独立使用 helper SHA 绑定备份 manifest。

## helper 冻结接口与接线契约

`snapshot_catalog(conn) -> dict`，仅 psycopg + Python 标准库。输出为 schema_version、normalization、scope、excluded、objects 中的各类 count/sha256，以及整体 sha256；不输出行正文或函数体。分类覆盖 schemas、relations、columns（含默认/identity/generated/collation）、constraints（含 validated/deferrable/inheritance）、indexes（含谓词及 valid/ready/live）、functions/aggregates、triggers（含启用状态）、views/rules、sequences 定义与所属列、inheritance、policies、extensions。owner/ACL 明确排除，与 --no-owner/--no-privileges 一致；不宣称覆盖 cluster roles/服务配置或所有 PG 对象种类。

调用者负责停写。可传 idle connection（helper自行开启 REPEATABLE READ），或已有 REPEATABLE READ/SERIALIZABLE 读写事务；已有 READ COMMITTED 或 READ ONLY 事务显式拒绝。CHECK 需要 TEMP DDL，故不能使用 READ ONLY。helper 使用独立 transaction/savepoint 的 force_rollback，返回或失败都回滚自己的 TEMP 对象与 SET LOCAL，不提交或回滚调用者已有工作。测试验证调用者数据/GUC保留、临时表消失、dict row factory兼容。

通过 importlib.util.spec_from_file_location 从工具自身 `__file__` 的邻接路径加载。A 的 load_snapshot_helper() 在加载前后核对文件 SHA，报告字段为 `snapshot_helper_sha256`。真实工具与离线导入测试都在 `python -I -B` 下通过，不依赖 scripts 目录在 sys.path 中。

CHECK 归一化只使用同一 PG17 的临时空 LIKE 表，逐次 ADD CHECK NOT VALID → pg_get_expr → DROP 至文本固定点，最多8次，无法收敛则失败。没有删除括号或手写 AND/OR 重排。只改变 TEMP 对象且整体回滚；源与恢复侧同样处理。其他定义使用固定 search_path/timezone/date/interval 的 PG deparser；非 CHECK 定义严格比较。

F2 的行摘要直接使用 `SELECT to_jsonb(t)::text`，对返回字符串排序、加边界编码后 hash；不做 JSON 解码，JSONB/numeric 不进入 Python float。原 columns_sha256 与所有原有事实/引用/账本/清理断言均保留，新增 catalog 摘要参与同一 inventory 整体比较。

## 实际结果

- base-first.json：真实双集群 pg_dump/pg_restore，exit 0 / passed。
- base-normalization.json：最终真实基线，exit 0 / passed。35表/90行完整一致；原34表/88行的全部业务断言仍通过，新增诊断表承载两个高精度值。源集群先停并确认不可连接，再使用新目标；无外部DSN。
- 非空 sequence：`vka_restore_probe.precision_id_seq=[108,true]`（identity已推进），`vka_restore_probe.uncalled=[700,false]`（尚未调用），源/恢复值完全一致。snapshot catalog 还比较序列增量、边界、cache/cycle、类型及依赖。
- check-normalization.json：原始 CHECK 文本确有 review 指出的等价 AND 括号差异；两端 normalized catalog 完全相同。另有真实 PG 测试确认不同 OR 分组仍产生不同摘要。
- missing-constraint.json：只在新恢复目标删除 `operations_response_id_key`，工具 exit 1 / restore_inventory_compare / restored_inventory_mismatch。行摘要不变，catalog改变。
- missing-index.json：只删除 `billing_operations_recover`，同样明确失败；行摘要不变，catalog改变。
- missing-default.json：只移除 `overrun` 默认值，同样明确失败；行摘要不变，catalog改变。
- precision-changed.json：将 JSONB `0.10000000000000000001` 改为 `0.10000000000000000002`，工具同样明确失败；catalog不变，行摘要改变。pytest另在真实PG中确认两JSONB值不等，独立numeric(30,20)变化也检出。
- tests-final.log：36 passed in 1.08s（含17个原边界测试及19个新测试，无skip）；ruff check与format --check均通过。新测试实际覆盖约束验证状态、索引谓词、函数、trigger开关、view、schema、extension、sequence配置、owner/ACL排除、临时对象异常回滚、只读/隔离级别门禁。
- 每条整体验证原有坏checksum、目标不存在、目标非空、真实截断archive失败回滚负例仍执行；原来源/全文/记忆/事件/unknown预留、禁止重发和tombstone断言保持有效。

故障注入wrapper与额外观察器仅位于本 fixes 目录；不会进入产品脚本。四个 expected-failure 报告原样保留，不改标passed。每次full-run都从新自有集群开始，不是在共享/既有库上注入。测试集群亦为自有新PG17。没有下载/新增依赖/外网/供应商调用/服务接管；本轮未重新加载 BGE，旧 BGE 报告保持原SHA和适用版本。

## 精确命令

cwd=/Users/zyb/Desktop/mcp/voice-knowledge-assistant；Python3.11.16、PG17.11/Homebrew、pgvector0.8.6、已有 .venv。真实PG调用由工具require_escalated审批执行；没有自动审批拒绝。所有结果均在本目录。

```sh
.venv/bin/python -I -B /private/tmp/vka-dev015-backup-fixes/run_checks.py base base-first > /private/tmp/vka-dev015-backup-fixes/base-first.log 2>&1
.venv/bin/python -I -B /private/tmp/vka-dev015-backup-fixes/run_checks.py constraint missing-constraint > /private/tmp/vka-dev015-backup-fixes/missing-constraint.log 2>&1
.venv/bin/python -I -B /private/tmp/vka-dev015-backup-fixes/run_checks.py index missing-index > /private/tmp/vka-dev015-backup-fixes/missing-index.log 2>&1
.venv/bin/python -I -B /private/tmp/vka-dev015-backup-fixes/run_checks.py default missing-default > /private/tmp/vka-dev015-backup-fixes/missing-default.log 2>&1
.venv/bin/python -I -B /private/tmp/vka-dev015-backup-fixes/run_checks.py precision precision-changed > /private/tmp/vka-dev015-backup-fixes/precision-changed.log 2>&1
.venv/bin/python -I -B /private/tmp/vka-dev015-backup-fixes/check_normalization.py > /private/tmp/vka-dev015-backup-fixes/base-normalization.log 2>&1
env PYTHONDONTWRITEBYTECODE=1 DEV015_SNAPSHOT_PG=1 .venv/bin/python -B -m pytest -p no:cacheprovider --basetemp=/private/tmp/vka-dev015-backup-fixes/pytest-final tests/test_backup_restore_tool.py tests/test_pg_snapshot.py -q > /private/tmp/vka-dev015-backup-fixes/tests-final.log 2>&1
.venv/bin/ruff check --no-cache scripts/pg_snapshot.py scripts/verify_backup_restore.py tests/test_backup_restore_tool.py tests/test_pg_snapshot.py > /private/tmp/vka-dev015-backup-fixes/ruff-final.log 2>&1
.venv/bin/ruff format --check --no-cache scripts/pg_snapshot.py scripts/verify_backup_restore.py tests/test_backup_restore_tool.py tests/test_pg_snapshot.py > /private/tmp/vka-dev015-backup-fixes/format-final.log 2>&1
```

index/default/precision由一个Python subprocess矩阵顺序执行上述同等命令，逐条退出码保存在negative-matrix.json；constraint单独运行。初次测试为相同命令，将pytest-final/tests-final换成pytest-first/tests-first：34 passed in 1.25s，之后新增2个契约测试才运行最终36项。期间无实现验证意外失败；预期故障报告照常保持failed。复验必须使用新report/basetemp路径；pytest会清空重用的basetemp，不能覆盖本证据。

## 资源与冻结

所有实际 source/target cleanup 均 stopped=true/directory_removed=true；无自有 postmaster.pid、PG_VERSION 或真实archive。两轮pytest各自保留14-byte `PGDMP tampered` 假输入，freeze-and-cleanup.json明确列为synthetic_pytest_inputs，不当成备份；模拟stop拒绝的测试目录也仅有人工sentinel，无真实数据库。未删旧失败证据。

本目录 freeze-and-cleanup.json 固定四源码及各报告SHA、旧报告不变断言、非空sequence结果和资源审计。实现已停止写入，主可按该helper SHA进行第五轮绑定，Pasteur可在原上下文复验。
