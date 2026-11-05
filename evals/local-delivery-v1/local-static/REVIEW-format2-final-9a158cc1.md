# DEV015 B FORMAT2 正式限定静态复核

日期：2026-11-05。独立复核：本 Codex 上下文。结论对象为下表冻结源码；不冒用 McClintock 的实跑身份或证据。

## 结论与阻断项

**本次 FORMAT2 整体静态审查未签收：发现一项 P1 调用契约阻断，正常 restore 的校验事务不满足已落盘 helper 的隔离级别要求。** R1–R5 原始反例对应的防护修改及完整发行包版本映射，在限定静态范围内成立；这不抵消 restore 接线故障，也不构成真实 OS 中断或整个 B 运行签收。

### [P1] restore 在 READ COMMITTED 事务中调用要求 REPEATABLE READ 的 helper

定位：`scripts/local_mvp.py:999–1004 restore`；调用链 `:1001 verify_migrations` → `:1002 inventory` → `:473 schema_state` → `:425–430 snapshot_catalog(conn)`。连接配置见 `:301–306 connect`。helper 前置条件见 `scripts/pg_snapshot.py:11–16`、`:194–205`。

理由与确定性路径：

1. `connect()` 使用普通 psycopg 连接，未设置事务隔离级别；本脚本新建 PG 配置亦未改变默认 READ COMMITTED。
2. restore 在 `with connect(root) as conn` 内先执行 `verify_migrations(conn)` 的查询，再执行 `inventory(conn)` 的查询。因此到 `snapshot_catalog(conn)` 时，连接已有 READ COMMITTED 事务，不是 idle。
3. helper 的公开契约只接受 idle 连接或已有 REPEATABLE READ / SERIALIZABLE 读写事务。代码仅在 `idle` 为真时设置隔离级别；这里为假，随后明确抛 `RuntimeError("catalog_requires_repeatable_read")`。只把 helper 自己的事务包在 savepoint 中不会把父事务升级。
4. `backup:856–857` 已在第一条查询前设置 REPEATABLE READ，满足同一契约；restore 缺少对称设置。这是 B 调用方接线问题，不是对 helper SQL 摘要算法的审查意见。

影响：在正常迁移匹配并完成 pg_restore 的路径上，后续完整 inventory 校验不能成功，`:1005–1006` 的 ready=True 不会执行，也不会返回 restored_stopped_hold。异常向外传播，经 database 的 finally 尝试停止自有 PG，main `:1049–1052` 返回静态 local_operation_failed / 2；目标保留 ready=False、restore_hold=True 及诊断文件。错误传播保持失败关闭，但恢复功能被阻断。

修复建议：在 restore 的校验连接上、任何 verify_migrations/inventory 查询之前设置 REPEATABLE READ 读写事务，与 backup 对齐；保留 helper 的前置条件检查。应由主执行补函数级契约回归并在 helper 冻结后完成新的真实恢复轮次。本复核者未修改源码、未运行该路径，以上是依据双方接口与控制流得出的确定性静态结论。

本发现绑定本次读到的 helper SHA（见下表）；helper 后续接口变化需要重新核对，不能视为已冻结或自动消除此发现。

## 身份与范围

仓库根：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。以下源码行号均对应本次实读文本，SHA 均为文件 SHA256，而非 Git commit；用户的 SHA0 占位不参与身份判定。

| 文件 | 实际 SHA256 |
|---|---|
| scripts/local_mvp.py（与用户最终冻结值一致） | `9a158cc1af80be5247faafca82313f3a199124edc0767581471b18a28f61f800` |
| scripts/pg_snapshot.py（只核导出接口、事务前置条件及错误传播；非 SQL 签收） | `7744e6b6f12186315e8135a61dbf29cf7d20ae6e27cf36b7813ffb6c0802ec49` |
| tests/test_local_mvp.py | `6aae5913ce5f4b2f08ccaff5156a6eda4fff03ffa0c98a988bc0e65338865942` |
| pyproject.toml | `33ac0b64b833acedf64e6dee008188aa1b246f489debfcf6a40d64abdbdf1b3c` |
| uv.lock | `7a8fb2d125bb85af15b82c502c15d9279c8a67c97adb0dc446941a39ae9b4d15` |
| /private/tmp/vka-dev015-main/local-unit-format2.txt | `bdb33919816ee9f6e5270a44b7f797c3e454e82cd678b3c430406a06f87bf739` |

本次延续已读 AGENTS.md 与 DEV-015 任务契约，按用户更窄授权只读指定本地文本。未执行/导入项目代码、pytest、任何旧或新 probe；未控制服务/进程/信号，未访问网络或数据库；未使用 git、BM、其他 agent 或消息工具。只新增本报告，原 REVIEW.md 和 REVIEW-format2-interim-01.md 不覆盖，仓库不修改。

## R1–R5 修复逻辑

| 项目 | 当前精确位置 | 静态判断与依据 |
|---|---|---|
| R1 启动期取消遗留 | `run_command:140–152`；`defer_signals:316–336`；`database:379–400` | 原已知窗口的修改成立。独立 session 配合延迟 handler；started 在延迟区内赋值；错误启动但已存在本根 pidfile 也进入 stop；stop 同样延迟交付信号。`database:394–398` 保留 shutdown_incomplete 的依赖保留语义。 |
| R2 review-only 业务写 | `settings_env:574–608`；`ReviewOnly:623–649`；`review_api:652–668`；`serve:680–681,766–819` | guard 实际包住 create_app，并通过 review 分支启动。只放行 GET/HEAD 和 ASCII/raw_path 一致的完整 search/resolve POST；其他方法/路径在内层业务前返回 409。无模型 key、无 sources、无 worker，restore_hold 仍拒绝普通 run。 |
| R3 PG 配置和数据库重定向 | `pg_configuration:240–244`；`database:340–378`；`create_root:535–542` | 四份 0600 配置文件 hash 绑定；变更在 PG 配置查询前拒绝。实际 data/config/hba/ident 路径、external_pid_file、日志/归档/恢复/preload 约束及已有根 pg_controldata system ID 均在 start 前检查，覆盖原配置偏移反例。 |
| R4 runs/redis 子目录别名 | `private:79–89`；`serve:682–683`，早于 `:691–692` 和 `:713–719` | private 递归拒绝路径别名，并校验 UID、目录类型和 0700；在 run 输出创建、PG/Redis 启动前执行，覆盖原既存子目录别名反例。 |
| R5 模型和产物身份 | `artifact_state:202–237`；`validate_inputs:477–493`；`serve:684–686`；`backup:850–851,891–909`；`restore:938–962` | 固定模型 manifest SHA、全部遍历到的 Web 普通文件、launcher、邻接 helper、pyproject、uv.lock、实际发行包 name/version 和 Python 版本纳入比较；restore 在 create_root 前校验真实模型文件及 artifact map。原仅改 manifest/Web 而备份不变的情况不能按旧路径通过。 |

R3 的 verify=False 仅用于本脚本刚创建的新根 init/restore，其四份配置及实际设置检查仍执行；新根尚无已登记 system ID，启动后获取并写回。普通 run/backup 使用默认 verify=True。此处静态可解释，没有把 verify=False 误当成跳过所有保护。

R2 相关 API 入口、chat/search 路由及 chat_store 的实读 hash 与上次审查相同，本次确认 guard 接线后沿用既有路由语义核对。业务写保护不等于 SQL 只读：GET 读取仍可能初始化 owner_context，检索仍可更新缓存/租约；没有逐表不变保证。不得将此模式描述成所有数据库写入均被禁止。

## FORMAT2 依赖字段与 2MiB 边界

- `FORMAT:34` 为 2；`CONFIG_KEYS:42–57` 要求 pg_config、prerequisites；`config:266–280` 拒绝旧格式/键集。备份 manifest `:891–909` 保存 artifacts，restore `:923–947` 要求对应字段及 FORMAT2，未静默兼容 FORMAT1。
- `artifact_state:221–227` 对 `distributions()` 返回的所有发行包规范化名称（小写及 `[-_.]+` 折叠），保存实际版本并稳定排序；同一规范化名称出现不同版本立即失败。此前手写清单遗漏 pydantic-settings / python-dotenv 的 P2 在该冻结源码中已消除。`tests/test_local_mvp.py:397–401` 直接覆盖 pydantic-settings 版本改变造成 map 改变。
- 该字段绑定可见发行包的元数据身份，不是第三方包文件逐字节完整性校验，也不声称安装环境已逐项符合 uv.lock。全环境绑定意味着增加/删除无关发行包也会触发严格不匹配；这与当前使用完整映射的选择一致。
- `read_private:92–102` 默认上限 2×1024² 字节，先检查 stat，再只读 limit+1 并复查；`write_new:117–125` 对最终 UTF-8 JSON（包括换行）按相同上限检查，且在创建文件之前拒绝超限。由 write_new 成功产生的未变元数据不会因为原先 256KiB 默认读上限而不可重读。token 仍通过 `settings_env:575` 使用独立 256 字节上限。
- `update_config:128–132` 超限时不会替换旧配置；backup manifest 超限在 `:909` 失败，不返回 backed_up_stopped，可能保留已生成 dump；restore 入口读取超限 manifest 在创建新根前失败。2MiB 是拒绝阈值，不承诺任意规模 catalog 必然装得下。现有 `test_config_and_dump_size_limits:75–83` 只测显式小 limit，未证明新增默认 2MiB 写/读临界值已实跑。

## helper 接口与失败传播（排除 SQL 算法审查）

`artifact_state:234` 将邻接 helper 文件计入 hash；`schema_state:425–430` 通过文件路径动态加载并调用 `snapshot_catalog(conn)`。当前 helper 导出签名及声明的 JSON 可序列化 dict 与调用方式相符；`inventory:473` 将结果放入 `__catalog__`，backup 序列化保存，restore 与完整 inventory 对比。没有吞掉 helper 加载/执行错误、跳过 catalog 或自动以空摘要继续的分支。

缺失/非法 helper 在 artifact hashing 阶段即失败；若在 inventory 调用阶段异常，向外传播到数据库清理与 CLI 静态错误。restore 不会在校验失败后置 ready=True。上述失败关闭是正面性质，但不能替代解决本报告 P1 的隔离级别不匹配。

## 证据与未签收边界

- 主提供的 `local-unit-format2.txt` 内容是 **34 passed in 0.26s**；本复核者仅读取。日志无执行命令、测试名单及源码 SHA，且随后又有 2MiB 修改，不能将它当成本次冻结源码已全部实跑的证明。
- 定向测试文本覆盖：R1 合成 pidfile 后失败清理与直接调用 handler（`:217–287`）；R3 实际设置差异/配置 hash 差异在 start 前拒绝（`:290–348`）；R4 子目录别名在依赖操作前拒绝（`:351–367`）；R5 Web/manifest/发行包版本变化（`:370–407`）。这些是源码覆盖分析，不是我执行的测试结果。artifact 夹具 `:385–390` 在 helper 缺失时允许占位 hash，不证明真实 helper 接线通过。
- **第五轮真实验收结果尚未提供，本报告不沿用旧第四轮或旧 40/42 项日志为 FORMAT2 运行背书。** 不声称独立重放真实中断、真实 PG 恢复、真实模型运行或 helper SQL 验收。
- R1 的超时后 pidfile 迟到、反复信号/handler 切换窗口及 start/stop 段外的默认终止行为，仍非静态全面收束保证；R3/R4 的检查不承诺阻止同 UID 在检查后并发替换。对这些边界未签收，不将其改写为已实跑失败或新确定性反例。

最终：**R1–R5 原缺陷防护与依赖遗漏修复在限定静态层面成立；FORMAT2 因 restore/helper 事务契约 P1 未签收；全部运行验收仍待主执行新证据。**
