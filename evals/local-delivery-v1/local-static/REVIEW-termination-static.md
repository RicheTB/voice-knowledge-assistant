# DEV015 B：终止信号修复限定静态复核

日期：2026-11-05。本次只审 main cancellation_signals、run_command 自有句柄清理及 PG defer_signals 的接线；不重新审 helper SQL 或扩大为整个 B 验收。

## 结论

**旧 72 记录所示“dump 期单次 SIGTERM 按默认处置退出、跳过 PG 清理”的修复路径，限定静态复核通过。** 新 main 将 SIGTERM 转为 KeyboardInterrupt，使 init/backup/restore 均可展开 Python 栈；run_command 在 communicate 抛出异常后清理本函数创建的 Popen 句柄，再重抛；database 的 finally 仍通过延迟信号区停止 PG。

**未签收：真实信号/真实进程回收、全部重复取消和超时异常收束、整个 B 运行验收。** 特别是下面所列清理段可被再次取消的逻辑边界，禁止把“限定静态通过”扩写成“任何信号时序均保证回收”。本次没有独立动态复验。

## 实读身份与历史证据

仓库根：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。SHA 均为文件 SHA256，源码及测试与用户提供值一致。

| 文件 | SHA256 |
|---|---|
| scripts/local_mvp.py | `95a4a0f77c980a560324d875d2b718db26b2f2b86a811a8fb32e541dbe2ad3de` |
| tests/test_local_mvp.py | `7ffa696adf577f4399c81c9592d12929484744860fa8d6e9d89ff71bf7a16b45` |
| /private/tmp/vka-dev015-local-review/72-term-dump.json | `901e70a277a80e4756b9fc0193bbe3106d0392fe649d5092b3c48ab7ebe521e3` |
| /private/tmp/vka-dev015-main/local-unit-termination.txt | `8d3bea9c8f1d5d70002538abc47198a885d632c380567c198ea3ee75b0929ad7` |

本次完整读取既有 72 JSON：command 指向旧 `local_mvp.v3.py` 的 backup；记录 signal=SIGTERM、at=dump、window_observed=true、returncode=-15、leaked_postmaster.alive=true。该记录是前复核者留下的旧运行证据，不是新冻结源码的执行结果；本次未执行其中命令、核查记录中的进程或读取/改写 probe。用户所述 70/71 无遗留未在本次重新读取，不据此作额外结论。72 本身未附旧脚本 SHA，不能赋予它新源码身份。

## 控制流复核

1. **main 覆盖位置正确。** `scripts/local_mvp.py:1069–1073` 用 cancellation_signals 包住四个子命令的实际调用，包含 initialize、backup、restore；不是只保护 serve。`:323–336 cancellation_signals` 为 SIGINT/SIGTERM 安装抛 KeyboardInterrupt 的 handler，并在 finally 恢复此前 handler。`:1078–1081` 将栈展开后的异常转换为静态失败输出、返回 2。SIGTERM 不再在这段业务期间沿用默认直接终止处置。
2. **旧 dump 窗口有完整的静态展开链。** `backup:880` 处于 database 和连接上下文内；`:903–914` 同步调用 pg_dump。在 `run_command:150` 等待时收到单次 SIGTERM，handler 抛出的 KeyboardInterrupt 属于 BaseException，进入 `:151–156`；自有命令清理完成后重抛，连接上下文和 `database:421–424` 获得退出机会。代码没有捕获后继续写成功 manifest 的分支，成功返回位于该调用之后。
3. **run_command 的清理对象没有扩大。** `:141–148` 创建本次 Popen，`:154–155` 仅调用该对象的 kill/communicate；没有查询环境 PID、读取 pidfile 来选择 kill 对象、按进程名或进程组终止。`start_new_session=True` 保留。正常非零退出在 `:157–158` 转为 owned_command_failed；timeout、KeyboardInterrupt 及其他进入 except 的 BaseException 在清理后原样重抛，不伪装成成功输出。
4. **PG critical 段仍延迟交付。** `database:408–410` 将 PG start 和 started=True 放在同一 defer_signals 区；`:421–424` 对成功启动或已出现自有 pidfile 的失败尝试执行受保护 stop。`defer_signals:340–360` 先记录、恢复 handler 后再交付，当前外层 handler 为 cancel 时才抛 KeyboardInterrupt。因此 start/stop 的普通信号不会直接进入 run_command 的 kill 分支打断 PG critical 等待；在临界段结束后再展开外层栈。
5. **init/restore 与 serve 的嵌套关系保持。** initialize `:579–590`、restore `:1009–1034` 的数据库上下文也在 main 外层取消保护中；restore 命令清理或验证失败不会继续到 ready=True。serve `:699–700` 仍临时改为 stopped.set，`:865–867` 恢复外层 cancel handler；PG defer 的重放会调用当时 serve 的 stopped handler。主入口再恢复原始 handler。此次没有把 run 的有序停机变成默认直接退出。

## 逻辑边界与剩余风险

- **清理本身可被第二次取消打断。** `run_command:151–156` 的 except 内，kill 和第二次 communicate 没有 defer_signals 或额外收束保护；cancellation_signals 的 handler 仍会立即抛 KeyboardInterrupt。若再次信号到达这些语句之间，第二次异常不由同一个 except 重新捕获，不能从源码保证这次清理一定执行到 communicate 完成。这是直接可见的逻辑边界，不是本次发送信号得到的反例；本次只接受 72 所对应的单次取消路径。若要求重复取消下也保证自有句柄回收，应单独保护清理并增加相应确定性回归。
- Popen 构造/context 进入及内层 try 建立之前，不在 `run_command:151` 的捕获范围；第二次 communicate 未设置 timeout。只清理直接 Popen 句柄也不等于回收其全部后代。没有从本次静态源码推导这些边界在实际 PG 工具中必然泄漏，但不能声明全时序、全后代、有界时间回收。
- 延迟信号区只保护 PG start/stop；run_command 清理不会消除此前记录的“PG 启动超时而 pidfile 迟到”边界。这里没有进行动态复现或重放。

## 主测试证据及覆盖程度

`local-unit-termination.txt` 记载 **40 passed in 0.27s**，仅作为主提供的执行证据；本复核者未运行测试。该汇总日志没有命令、测试名单或源码 SHA，不能凭它单独认证真实信号/真实 PG 回收。

- `tests/test_local_mvp.py:17–45 test_interrupted_owned_command_is_reaped` 用假 Popen 分别产生 KeyboardInterrupt 与 TimeoutExpired，断言顺序 communicate → kill_owned_child → communicate → context_exit，并确认异常重抛。没有创建真实子进程；也未覆盖清理期间再次取消或创建句柄期间取消。
- `:48–80 test_cli_termination_unwinds_owned_operation` 对 init/backup/restore 三个命令替换实际 operation，直接调用已安装的 SIGTERM Python handler，检查 operation finally、返回码 2、静态错误及原 handler 恢复。该测试源码没有发送 OS 信号，也没有运行真实子命令。
- 这些新增用例支持各层控制流，未将真实 main→pg_dump→PG stop 作为一次端到端动态调用。与 PG defer 及业务上下文的组合由本次静态审查确认，不能写成独立真实中断验收。

## 操作范围与交付

本轮只读取用户指定的新源码/测试、既有 72 JSON 和主测试日志，计算 SHA，并新增本报告。未导入或执行项目、测试、任何探针；未控制进程、信号、网络或数据库；未修改仓库、旧报告，未使用 git/BM/其他 agent/消息工具。

最终状态：**72 单次 dump 期 SIGTERM 修复的限定静态复核通过；重复取消和其他上述异常边界未签收，动态验收未签收。** 旧报告保留，本报告不追认旧版本运行通过，也不扩大为整个 B 签收。
