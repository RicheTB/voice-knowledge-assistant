# DEV015 B：R1 / R2 独立静态复核

日期：2026-11-05。复核者：本独立 Codex 上下文；不冒用 McClintock 身份或其执行记录。

## 结论

- **R1 原始启动期取消窗口：修复逻辑静态通过。** 成功标志在延迟信号区内设置；启动失败但已留下本根 pidfile 时也进入停止路径。新增两项模拟回归与这两个控制流相符。
- **R2 原始业务写入口：修复逻辑静态通过。** review-only 实际启动外层 ReviewOnly；主题创建、记忆修改、导入排队及其他非白名单业务变更在进入应用前返回 409。search / resolve 保留，且仍经内部鉴权与请求校验。
- **未签收范围：真实中断复验、全部超时/重复信号异常的收束保证、数据库逐表不变及 DEV015 B 总体验收。** 本次未独立运行任何测试或运行探针；不能据本报告声称真实中断已复验通过。原报告 R3/R4/R5 不在本次修复审查范围，也未被本结论关闭。

本次在上述两处原始反例的修复路径中未发现新的确定性阻断问题；下列异常边界仍须保留，不能扩大“静态通过”的含义。

## 授权与实际操作

先阅读仓库 AGENTS.md、docs/tasks/DEV-015.md，并阅读 README.md、CONTRIBUTING.md、ARCHITECTURE.md。只对指定新旧源码及原 REVIEW.md 作文本比较；为核对 R2 接线和 GET 语义，定向阅读其直接连接的 API 入口、路由和少量仓储/服务文本。另阅读主提供的测试日志与完整 stack-fourth.json，以及用户随后指定的 tests/test_local_mvp.py 新增回归。

只执行文本读取、定位、diff、SHA256 计算及本报告写入。未导入或执行项目 Python；未运行 pytest、旧 probe 或其改写；未发送信号、控制服务、访问网络或数据库；未使用 git、BM、其他 agent 或消息工具。唯一新写文件为本报告，仓库文件未由本上下文修改。

## 冻结身份（SHA256，非 Git commit）

仓库根：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。以下仓库路径均相对此根。

| 文件 | SHA256 |
|---|---|
| scripts/local_mvp.py（读入及报告写入前再次核对一致） | `46bbd760d0013a9b83c2833028f7053638d78f22ea6c293d7e7603e2551fcc84` |
| /private/tmp/vka-dev015-local-review/local_mvp.v2.py | `1f06911a28b7fa3be572a6c111915219a2e3d1d7d49d0f827c2ba042ad152a20` |
| /private/tmp/vka-dev015-local-review/REVIEW.md | `7bbdb8d71e91c3683dcc37fb4c51d0315f0dda9bbee6e73cc34394aad1a720a1` |
| tests/test_local_mvp.py（新增两项后的版本） | `e34ce61e1efa8f55f2c796069baea2c15130219bcc34f0e95bce1acd36d6ef9b` |
| /private/tmp/vka-dev015-main/unit-final.txt | `8d3bea9c8f1d5d70002538abc47198a885d632c380567c198ea3ee75b0929ad7` |
| /private/tmp/vka-dev015-main/unit-final-second.txt | `c01e3cbf960774839230ac27cfd50d710e70db63e96ce60447a273601d653032` |
| /private/tmp/vka-dev015-main/stack-fourth.json | `2408e3f6ac3cf4301c43b08958923835351bebba4430e06603df0420162868a4` |

## R1：生命周期取消与失败清理

精确位置：`scripts/local_mvp.py:135–147 run_command`、`:243–246 pg`、`:250–270 defer_signals`、`:274–312 database`；相关调用方 `:503–512 stop_children`、`:563–731 serve`、`:929–934 main`。

1. `run_command:143` 新增独立 session，避免终端向启动器所在前台进程组投递取消时，同组 pg_ctl 同时被打断。它解决的是信号传播关系，并非通用后代进程回收。
2. `defer_signals:254–261` 临时记录 SIGINT/SIGTERM，段内不向原 handler 交付；`:263–270` 恢复 handler 后再交付。默认、非忽略处置转换为 KeyboardInterrupt；serve 已安装的 handler 则设置 stopped。不是静默吞掉取消。
3. `database:294–298` 在 try 内先标 attempted，完成 pg_ctl 后立即在延迟区内设置 started。原版 pg_ctl 返回前 KeyboardInterrupt 导致 started 仍为 false 的已知路径不再按原方式跳过收束。退出延迟区所交付的 KeyboardInterrupt 仍经过外层 finally。
4. `database:309–312` 不只检查 started：attempted 且本根 postmaster.pid 已存在也停止。因此 pg_ctl 报错但 PG 已启动的分支会收束。停止操作同样处于延迟区，避免普通取消直接打断同步停止等待。
5. `database:306–310` 保留 `shutdown_incomplete_preserve_dependencies` 例外；`serve:724–727` 先停业务后停 Redis，业务停止未完成抛错时不会继续关闭依赖。不能把该保留现场分支误记为“全部服务均已停止”。

新增模拟回归的静态审查：

- `tests/test_local_mvp.py:215–244 test_partial_start_error_reaps_owned_pidfile_before_releasing_stack` 替换 binary/run_command/pg；假 start 写合成 pidfile 后抛 LocalError，断言 start→stop 且标记删除。旧版只检查 started，确实不能满足该断言。此测试覆盖“错误返回时 pidfile 已存在”，不调用真实 PG。
- `:247–266 test_cancellation_delivery_waits_until_owned_lifecycle_section_finishes` 替换 signal.signal，仅直接调用捕获的 Python handler；断言段内没有交付，段结束后按记录顺序交付两个信号。没有向任何进程发送信号。原 handler 在本夹具中仅追加列表，故不覆盖真实默认 KeyboardInterrupt、默认 SIGTERM、实际终端传播或连续取消打断异常清理。

剩余风险 / 未确认：`pg:245` 外层 40 秒超时与 `run_command` 并不提供后代整体完成保证；`database:310` 对失败启动只在一个时点检查 pidfile。如果超时终止 pg_ctl 时其已创建的 PG 尚未发布 pidfile，现有文本不能证明不存在随后存活的 PG。这里是静态异常边界推断，**本次没有复现，未将其冒称为已证实新故障**；新增测试也未覆盖这种迟到标记情形。此外，延迟 handler 只覆盖 PG start/stop 段，非 serve 的其他业务阶段 SIGTERM 默认处置、恢复原 handler 的短窗口及反复信号，不属于已证明的全面取消保证。完整生命周期在这些边界上**未签收**。

## R2：恢复 API 业务写保护与接线

精确位置：`scripts/local_mvp.py:466–500 settings_env`、`:515–541 ReviewOnly.__call__`、`:544–560 review_api`、`:563–575 / :654–707 serve`。

1. `settings_env:482,492` 在 review 模式禁 sources、移除模型 key；`:494–500` 从干净环境构造子进程配置。`review_api:550–554` 禁止 key/sources 配置并包裹实际 create_app。`apps/api/vka_api/main.py:94–102` 无 key 时不创建模型 runtime。
2. `serve:572–573` 保持 restore_hold 拒绝普通 run；`:655–667` review 分支通过当前脚本绝对路径取出 review_api，run_name 不等于 `__main__`，不会误入脚本 CLI。`:686–707` review 模式不启动 sources/imports worker。因此新 guard 不是只定义而未使用。
3. `ReviewOnly:525–531` 只允许严格 ASCII、完整匹配的两个 POST 路径；raw_path 必须与 path 的 ASCII 编码相同，百分号编码别名、尾斜杠、额外后缀不能作为白名单 POST 放行。真实处理路由为 `apps/api/vka_api/search_routes.py:253–284 search/resolve_evidence`，有各自 body/query 校验，调用 search_service，不是业务写入分发器。
4. `ReviewOnly:532–540` 拒绝其他非 GET/HEAD 方法，返回固定 409 / restore_review_only / no-store，不调用内层应用。原 R2 的主题创建、显式记忆更新、TXT 排队均为被拒绝 POST；授权修改、对话提交、取消、核账等也没有白名单例外。内层 `apps/api/vka_api/main.py:112–115` 的 LocalHTTP 仍用于放行请求的鉴权；409 先于内层鉴权不构成已授权业务执行。
5. `tests/test_local_mvp.py:171–212` 的 ASGI 夹具断言业务方法和路径变体不进入内层 app，及允许的读取确实进入。它不是实际数据库业务写入测试，也未单列原记忆写入端点；但该端点由同一默认拒绝分支覆盖。

剩余风险 / 语义限制：这是 HTTP **业务变更入口保护**，不是数据库只读事务或只读角色。GET/HEAD 全部转交内层，未来增加有副作用的 GET 时必须重新审查；非 HTTP scope 也直接转交，不能据此承诺未来 WebSocket 业务受保护。现有读取也可能有技术性写入：`chat_routes.py:311–315 memories` → `chat_store.py:691–697 list_memories` → `:246–257 _owner` 含 `INSERT ... ON CONFLICT DO NOTHING`；缺少 owner_context 时可创建该行。允许 search 还保留缓存/检索租约等内部状态机制。因此不得宣称所有持久表绝对不变；本次只接受原 R2 约定的主题、记忆版本、任务、授权/费用等显式业务变更入口被封闭。

## 主执行证据：读取所得，均非本复核者运行

- `unit-final.txt:1–2`：40 passed in 0.27s。
- 用户补充后的 `unit-final-second.txt:1–2`：42 passed in 0.23s。结合新增源码，可支持上述模拟失败清理和 handler 延迟的回归覆盖；不能代替真实 OS 中断和真实 PG 启停复验。日志只有汇总，没有测试名、执行命令或源码 SHA；源码身份由本报告单独记录，不声称日志自带完整绑定。
- 完整读取 `stack-fourth.json`：`:2–19` 报 status=passed、13 项检查、external_calls=0；包含真实 worker/BGE、搜索、重启、pg_dump/新 pg_restore、hold 和目标/篡改拒绝等主执行声明。`:190` 记录 disabled_source_status=409；shutdowns 记录三次 returncode=0；first_search/restored_search 保留相同 snapshot 与证据内容。它支持主执行的合成功能验收，但不列出启动中断检查，也不记录原 R2 三个业务写反例的独立重跑或逐表差异。不得将其中 graceful_stop 当作启动期中断复验。

最终状态：**R1/R2 原始反例修复的限定静态审查通过；真实中断、全异常生命周期及 DEV015 B 总体未签收。** 无源码修改或执行复验回执。
