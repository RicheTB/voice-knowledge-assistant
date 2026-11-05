# DEV015 B FORMAT2 最终静态补充：restore 事务接线

日期：2026-11-05。范围：仅复看前份红报告的 P1 修复、实际 restore 接线与错误传播。结论：**该 P1 在本次冻结源码中静态修复通过，可关闭这项限定静态复核。** helper 未由作者冻结，本报告不签收 helper SQL、真实恢复、真实 OS 中断或整个 B 运行验收。

## 实读身份

仓库根：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。以下均为文件 SHA256，已与用户提供值核对。

| 文件 | SHA256 |
|---|---|
| scripts/local_mvp.py | `3d33dc7bd17a1216dd185a86ecfc989400961558cf52dfd6043b8f10909618db` |
| tests/test_local_mvp.py | `d2262060a7a0bebfbf64389e652f3007d913dcc7ee23b7a7e8e4687aa8a13504` |
| /private/tmp/vka-dev015-main/local-unit-format2-transaction.txt | `ed24e0b40a5a76dc65af8aab8a5aace5b679b5dedc5ced61dba5b23d61784e94` |
| 原红报告 REVIEW-format2-final-9a158cc1.md（保留） | `b1e27fc98abdb6cac35ccba8fee20fbb85a8b2e553dbc584de6fbf94de4b9f71` |

## P1 关闭依据

1. 新增 `scripts/local_mvp.py:919–927 verify_restored(conn, meta)`，第一条数据库操作在 `:922` 执行 `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ`，之后才调用 `:924 verify_migrations` 和 `:925 inventory`。两项读取使用同一 conn，行数据与 catalog 校验处于同一事务；没有新增 READ ONLY 设置。
2. 实际 `restore:1010–1011` 在 pg_restore 命令成功后创建新连接，直接调用 verify_restored，中间没有先行查询。`connect:301–306` 返回普通 psycopg 连接，不执行查询。因此原“先进入 READ COMMITTED 读取，再调用要求稳定快照的 helper”的路径已被替换，不是仅增加一个未接线函数。
3. 比较不一致在 `verify_restored:923–927` 抛 `restored_facts_mismatch`；SET、迁移读取、inventory/helper 的其他异常也未被吞掉。`restore:1012–1013` 仅在验证函数成功且连接上下文正常退出后设置 ready=True 并写配置。异常会越过这两行，传播到 database 上下文收束及 `main:1054–1059` 的静态失败输出，不能误报 restored_stopped_hold。
4. 该调用方式满足前次接口审查中 helper 所要求的“已有 REPEATABLE READ / SERIALIZABLE 读写事务”。本轮不重新审 helper SQL，也不把尚未冻结 helper 当作已完成集成验证；作者若改变公开前置条件，仍需重新核对调用契约。

## 定向回归与主证据

`tests/test_local_mvp.py:17–37 test_restore_validation_establishes_snapshot_before_reading` 使用合成 Connection，要求 execute 收到准确的隔离级别设置，再由两个被替换的读取函数检查同一连接已标记 stable；另检查 inventory 不匹配会抛 restored_facts_mismatch。它支持设置顺序与失败分支的函数级覆盖，不调用真实 PG/helper，也不覆盖整个 restore 调用流程；实际接线由上面的静态代码检查确认。

主日志 `local-unit-format2-transaction.txt` 记载 **35 passed in 0.26s**。这是用户提供的主执行证据，**不是本复核者执行**。日志本身没有命令、逐项测试名或源码 SHA；本报告单列当前源码身份，不冒称日志自带这些绑定。未使用旧第四轮结果作为本冻结版本的真实恢复证据，本次也未取得第五轮真实结果。

## 边界与交付

本轮仅读取指定本地文本、核对 SHA，并新增本补充报告；未运行或导入任何项目代码、测试、probe，未改写探针，未控制进程/信号、访问网络/数据库，未修改 repo、旧报告或使用 git/BM/其他 agent/消息工具。

本补充仅关闭原红报告中“restore/helper 事务隔离契约不匹配”的静态 P1。原红报告及预审记录保留历史事实；此前 R1–R5 静态结论的范围和运行未签收边界不扩大。**限定 P1 静态复核已完成；helper 最终冻结、真实运行验收仍由主执行后续提供证据。**
