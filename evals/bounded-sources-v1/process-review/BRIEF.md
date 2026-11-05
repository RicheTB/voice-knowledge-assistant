# 进程复核中途问题简报

独立真实子进程探针已复现P2：`source_supervisor.py:165-169` 的watchdog错误回查只捕获SourceProcessError；输出FD的持续`os.fstat`异常会在回查再次抛出，绕过failure锁存和173行kill/reap。父heartbeat同步阻塞时，watchdog线程异常退出，0.4秒wall过后0.612秒真实子进程仍活着；释放父callback后才由主路径cleanup终止（-15）。stderr存在完整线程traceback及注入的合成OS错误标记。没有实际密钥/用户数据。

对照 `fetch_supervisor` 同条件保持关闭：子-9，父仍被callback挡住但释放后返回monitor_failed，stderr为空。这里不会把父同步返回依赖DB timeout当缺陷；缺陷是独立watchdog本应继续承担的杀子保障失效。

复现：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B /private/tmp/vka-dev014-review-process/watchdog_repro.py`，需要真实自有子进程`/bin/ps`观察权限。源码未改，时间/RSS未mock；仅模拟watchdog针对输出FD的持久fstat失败及阻塞heartbeat。证据 `watchdog-fstat-results.json` / `watchdog-fstat.log`。原解析监督器hash `3c297f5b985b534f5de5356c4d56829a81e98763958dd1c669ae5fbad405c731`。

已有C+解析监督器151测试独立通过，测试前后依赖hash已匹配Gauss最终冻结的extract/fetch。仍继续其余进程独立探针与A/B原85独立复验；旧A/B报告/探针保持不变。不涉及PG/worker实现，不宣告DEV014完成。
