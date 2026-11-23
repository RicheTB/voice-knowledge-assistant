# DEV042 真实服务生命周期验收

版本 v1.5.0；日期：2026-11-23；范围：DEV042 F2 serve 生命周期与恢复控制面。此报告仅记录本机隔离合成数据，不证明真实问答质量或完整 MVP 验收。

## 环境与边界

- macOS，本机固定 PostgreSQL 17.11、Redis 8.10.2、仓库 venv 与本地 BGE-M3 资产；未安装或启动系统级服务。
- 所有根均位于 `/private/tmp` 的本轮专属目录，PG 与 Redis 仅用根内私有 Unix socket；API 仅监听 `127.0.0.1`。
- API token 只从临时私有文件读取并用于 localhost 请求。没有真实主题资料、用户数据、外部模型、供应商或外站请求。
- 正常运行初始化为空主题库，测试主题数为 0。结束后逐根核验进程/组、PG 状态、PID/socket、API 端口及 run 目录扫描，再删除本轮专属临时根。

## 实际运行结果

|场景|注入/动作|真实结果|
|---|---|---|
|正常启动与停止|`init` 后普通 `run`；读取私有 token 请求 `GET /v1/topics`；验证 Redis 与 PG；只向该 CLI Python PID 发 SIGTERM|API 200、空主题列表、Redis PING 成功；PG/Redis/API/imports/sources 五个已登记身份均匹配。CLI 返回 `stopped`、数据保留；manifest 为 `stopped`。PG `pg_ctl status` 返回 3；postmaster PID、PG/Redis socket 均不存在；API 端口可绑定；登记进程、组及 run 目录扫描无残留。run id：`3b53b330871e418eb74d0a0842e157be`。|
|Worker 崩溃|确认 imports Worker 登记 PID 与 PGID 后，仅对该进程组发 SIGKILL|CLI 返回 `owned_service_exited`，run 为 `failed`；imports 记录退出信号，其余服务按序退出。PG 停止、PID/socket 清理、端口释放和全体进程组消失均通过。run id：`1599a191f4ef43d2ac26176676aa852f`。|
|启动器强制中断|普通运行后，只对本轮 `local_mvp.py run` Python 进程发 SIGKILL；确认已登记的 PG、Redis、API 和两个 Worker 仍存活|旧 manifest 留在 `running`，复现了进程突然退出窗口。后续 `run` 在拿到生命周期锁后将 format-2 非终态 run 持久转为 `manual_recovery_required`，拒绝启动且不自动杀进程。run id：`7b5c29287c5744848bee41882017f294`。|
|恢复接管|先让存活服务下的 `run-reconcile` 拒绝；逐项验证 manifest 里的 PID/启动时间/可执行与 argv 摘要后，按 Worker→API→Redis 顺序对已匹配进程组发 SIGTERM，再用该根 `pg_ctl` 停 PG；以 manifest SHA 与精确 run-id 执行 `run-reconcile`|清理前探测以 `run_reconcile_process_residue` 拒绝且不签回执；清理后生成 SHA 绑定回执，状态到 `reconciled_failed`，旧 run 的重启门禁通过。receipt scan 确认五个登记 PID absent、PG 停止、端口/socket 空闲。回执 SHA：`ffad207dad12163039d021d8852e6a1ec83a61948f5301699ff79d06e521cf19`。|

一次通过 `uv run` 调用 `run-reconcile` 的尝试因外层 `uv` argv 带有 run 目录内的 receipt 输出路径，被进程扫描安全拒绝为 `run_reconcile_unregistered_process_residue`；没有写入回执。使用仓库固定解释器直接执行 `.venv/bin/python -I scripts/local_mvp.py run-reconcile ...` 后成功。操作手册按此固定解释器给出命令。

## 2026-11-23 最终代码复验

修复后在全新隔离根以同一PG17.11、Redis 8.10.2和本地资产重新验收。正常run在带 `Connection: close` 的本机Bearer请求后仍返回`stopped`；API `/v1/topics` 返回200和空主题、Redis PING返回PONG。逐项确认登记PID与进程组均消失、run目录扫描为空、PG `pg_ctl status` 返回3、PID/PG/Redis socket不存在，API端口可复用。run id：`d6bb72607ee54f349d44432ec0c4ef8b`。

同一隔离根另行启动后，对manifest登记且身份匹配的PostgreSQL PID发送SIGKILL。CLI报告`owned_service_exited`，manifest进入`manual_recovery_required`；Worker/API/Redis PID与组、run扫描及API端口均无残留，旧PG PID/socket保留供人工恢复。未删除残留文件；使用固定PG helper在同一根启动PostgreSQL并核对system identifier，快速停库后PG状态为停止，再以manifest SHA和精确run-id执行`run-reconcile`，结果为`reconciled_failed`。run id：`13e28f08b2494aeeab7f908a6371c017`；最终manifest SHA：`faf2fcf862b0b4a469ba02b72b18a5c048d1bf85693d2d15b1b1a8d7dd1f351f`；scan SHA：`6f574e354f15b7c9dad6b542d8d60a2ab66062e1a0189497e52e28785d5904ab`。

真实API请求也复现了macOS正常`TIME_WAIT`被旧式裸`bind()`误报为端口占用。端口探测现先以`SO_REUSEADDR`绑定，再对loopback地址作有界连接探测；仅`ECONNREFUSED`证明没有活动监听，因此兼容`TIME_WAIT`并拒绝精确或通配监听。新增对应socket回归。

## 本轮实现与回归

- 旧启动锁释放且 format-2 manifest 仍为非终态时，下一次启动持锁后先持久标为 `manual_recovery_required`，不自动对进程发信号；此状态和 endpoint context SHA 可供现有人工 `run-reconcile` 接手。
- format-1 旧 manifest 没有 endpoint context SHA，不能安全猜测旧 API 端口。本轮遇到此类非终态 manifest 时返回 `run_endpoint_context_unbound`，保持原状态和摘要，不升级成不可恢复的 manual 状态。
- manifest为failed/manual、startup gate为held、角色仍prepared且无PID时，PG记`launch_unverified`，其他启用角色记`never_launched`；PG可能已启动但尚未登记，仍须完整扫描。历史已持久PG `never_launched`回执只在schema/SHA/manifest校验后保留表示并重做全部扫描；重放还需匹配endpoint context、扫描SHA和预期后继SHA。
- 增加锁被另一进程持有时，`serve` 和 `run-reconcile` 均失败关闭且不改 manifest；增加 review-only 与完整模式的 orphan startup 和 receipt 写入后中断重放测试。
- PG liveness监测以1秒周期检查登记身份；首个结果最多等待7秒，最近结果超过8秒或线程未能按时退出时失败关闭。迁移、服务登记、各阶段放行前和服务循环内复核身份；关停日志写入后再次检查PID身份与私有`postmaster.pid`，换代或不确定时跳过`pg_ctl stop`并保留依赖。
- 只有明确观测到PG已退出、停后证据确认旧`postmaster.pid`仍在且`manual_recovery_required`写入成功，才保留`owned_service_exited`作为CLI诊断；其他停后证据或恢复日志失败返回`service_run_recovery_required`。

验证命令与结果：

- `uv run --offline pytest -q tests/test_local_run_state.py tests/test_local_process_probe.py tests/test_local_service_process.py tests/test_local_mvp.py`：308 passed。
- `uv run --offline ruff check scripts/local_mvp.py tests/test_local_mvp.py`：通过。
- `uv run --offline python -m compileall -q scripts/local_mvp.py packages/core/vka_core`：通过。
- `git diff --check`：通过。
- James（Codex子Agent，`gpt-6.2-astra` high，只读复核）复核最终diff无阻塞发现；没有运行测试。其agent ID为`01a206c4-6095-7ef3-b625-7dab02419cff`。本轮实现者Codex模型为`gpt-6-luna`，session ID为`01a0c21b-9bf6-70d3-9896-385321ddb39e`。

## 限制与下一步

- Worker 被放行后的进程存活探测不等于 Worker 已加载模型或完成应用级 ready。正常运行只验了 API 健康、Redis PING 和进程身份。
- 已实际覆盖普通启动/停止、imports Worker SIGKILL、启动器SIGKILL接管和PostgreSQL SIGKILL后的同根恢复；启动阶段各步骤、停机阶段各角色失联及多平台路径仍需逐项扩展故障矩阵。
- 端口探测已覆盖TIME_WAIT和loopback/wildcard活动监听；动态测试端口的“先选端口、后绑定”仍有低概率harness TOCTOU。Worker存活仍不等于应用级ready。DEV042/G及首个可交付MVP均未完成。
- 本轮 reviewer cache 与其他既存 `evals/**/reviewer-*` 未跟踪目录不属于报告/提交内容。

## 版本记录

|版本|日期|变更|
|---|---|---|
|v1.0.0|2026-11-22|记录真实PG17 serve、Worker/启动器崩溃恢复、代码修复、验证结果与明确限制。|
|v1.1.0|2026-11-23|记录PG liveness/停服竞态返修、TIME_WAIT与通配监听端口探测、308项测试、PG SIGKILL恢复及最终独立复核。|
|v1.2.0|2026-11-23|校正已完成PG SIGKILL同根恢复的限制描述；仍保留启动/停机故障矩阵、跨平台覆盖、应用级Worker readiness与动态端口TOCTOU限制。|

## 终审返修验证（v1.3.0）

两个local_mvp/run_state离线模块308 passed；独立临时PG17迁移deadline七种边界42.19s通过，源/目标启停、行流、最终回执持久化后和跨阶段总timer均以CLI deadline错误、failed receipt/config SHA一致及两库停止为断言。成功提交点解除timer前的pending信号另1项7.12s通过，共8种deadline边界；修复后同根恢复/激活/API鉴权/account-resume/停止/再次启动1项32.05s通过，两个runner的queue restart均通过。近限额资源数据仍见独立报告。E2E helper现在禁用代理/重定向，异常先TERM准确CLI并证明run退出；不确定则保留根。终审修复的整体签收尚待Curie复审，未宣布DEV042完成。

版本记录：v1.3.0，2026-11-23，Codex；同步PG启动回执语义及终审返修验证。

末轮返修：补源/目标finally清理入口、首次local.json创建中断及SQL006目标先停时的取消边界。12种不同deadline场景均有通过记录；11项90.16s、SQL006 hook修正后1项13.74s，后者runner queue restart通过。四模块341 passed及旧socket替身6 failed保留；隔离helper修正后6项0.24s通过。最后复审待回。

本轮所有权收口：启动尝试与成功/完整identity分开；正常与补偿停库传递expected身份到最终控制命令。18种不同PG场景有当前源码通过证据（3项27.17s；14项111.34s；补偿mock限制到目标位置后1项8.64s），包含预检后start竞争、首次identity失败、同根PG替换、含空格路径与锁内失败回执。相关五模块360 passed/5.72s，Ruff/compileall/diff通过；最后独立复审待回。

版本记录v1.4.0（2026-11-23，Codex）：拥有的迁移PG改为向登记PID发SIGINT fast shutdown并等该身份退出，避免pg_ctl按目录重读替换PID。最后核验成功后更换同根PG反例10.77s通过，新PID仍由独立pg_ctl status确认为运行。其余18种受影响PG场景正在复验，末次单项复审待回。

当前受影响验证可执行入口（仅选本票新建的隔离PG场景）：

```sh
PYTEST_ADDOPTS='-q --tb=short -k "test_restore_deadline_fails_consistently and late_replaced_source"' \
  uv run --offline python scripts/test_pg_queue.py
PYTEST_ADDOPTS='-q --tb=short -k "test_restore_deadline_fails_consistently and not late_replaced_source"' \
  uv run --offline python scripts/test_pg_queue.py
uv run --offline pytest -q tests/test_local_mvp.py tests/test_local_run_state.py \
  tests/test_local_process_probe.py tests/test_schema_upgrade_cli.py tests/test_migration_activation.py
```

每个PG场景由带标记的临时fixture创建0.37合成根、输入与独立目标；不确定时保留现场，已知归属的合成PG才由fixture清理。所有权反例有意保留的新实例先由独立`pg_ctl status`确认存活，再由fixture关闭。未使用真实数据、密钥或付费模型。请以精确选择集执行，不盲跑包含历史未放行探针的其他脚本。

版本记录v1.5.0（2026-11-23，Codex）：最后窄审P0=0/P1=0/P2=1/P3=0，数字PID复用窗口保留为下一实现阻塞；本快照只作WIP。直接SIGINT后18项16 passed/2 failed，等待不再把关闭过程中的argv变化/暂时不可读当退出失败，受影响SQL006/空格两项21.50s通过；最后核验后替换反例10.77s通过。没有将这些结果扩大为process-handle或整体交付通过。
