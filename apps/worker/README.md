# 后台 Worker

版本 v0.15.0（DEV014，2026-11-05）。默认仍为离线idle；--queue仅消费noop，--sources有界采集/提取并准备索引任务，--imports只计算和发布已有索引任务。三个模式互斥，启动不会自动迁移、下载权重或配置供应商。

在仓库根目录由主配置安装依赖后运行：

```sh
uv run --locked vka-worker --once
uv run --locked vka-worker
```

发行包 console script 契约为 `vka-worker = "vka_worker.main:main"`，注册由共享项目配置维护。等价模块入口为 `python -m vka_worker.main`。

`--once` 记录一次空轮询并以 0 退出；常驻模式每次空轮询后用可中断的 Event 等待，不忙循环。SIGINT/SIGTERM 唤醒等待并正常退出（退出码 0），恢复原信号处理器。默认 INFO 日志明确 `idle`、`queue=not_configured` 和 `no tasks processed`，不生成假任务。更高日志等级可抑制这些 INFO 日志。

配置仅通过 `vka_core.config.Settings, load_settings` 获取。共享字段 `worker_poll_interval_seconds` 必须是0.1–60秒的有限 float，`log_level` 是受验证的日志等级；`.env` 与 `VKA_` 环境变量的加载规则由 core 管理。配置 ValidationError 返回 2，仅输出允许的字段名和安全错误类型，不输出异常原文、输入、上下文或秘密。导入模块不加载配置。CLI 应在进程主线程调用。

配置读取的 OSError/ValueError（含损坏 UTF-8 文件）返回 2，仅输出固定 `ConfigurationLoadError`，不打印文件路径或原异常。

测试在临时目录隔离 `.env`，清除 `PYTHONPATH` 后通过可编辑安装解析模块，用 `sys.executable -m vka_worker.main` 启动真实子进程，等待 idle 就绪后验证 SIGINT/SIGTERM、长间隔可中断、单次空轮询和非法配置脱敏：

```sh
.venv/bin/python -m pytest tests/test_worker.py
```

`--queue`要求VKA_DATABASE_URL及显式迁移，消费/恢复noop任务；租约/fencing、取消和有限恢复由vka_core.queue负责。事件与状态同事务，但无事件发布器。noop不承担长任务；imports模式见下，noop不承担采集授权；有界来源模式见下文；idle就绪不代表数据库可用。详细规则见根infra/README.md及DEV-002票。

## 版本记录

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v0.1.0 | 2026-11-04 | Codex子Agent Boole | 实现离线Worker与14项测试 |
| v0.2.0 | 2026-11-04 | Codex | 同步复核后共享配置最小间隔约束 |
| v0.3.0 | 2026-11-04 | Codex | 接入显式noop PG队列，保留默认离线及安全错误退出 |
| v0.8.0 | 2026-11-04 | Codex/Galileo | 有界本地编码、独立监督与imports模式；保留offline/noop |
| v0.15.0 | 2026-11-05 | Codex及DEV014子Agent | 显式sources模式、受监督抓取/解析、PG原文/授权计数及索引交接；验收读DEV014 |


DEV007新增互斥`--imports --model-root ... --assets ...`模式，参数和迁移见根README。无任务不加载模型；领取后使用PG快照，CPU模型子进程在事务外运行。父循环同步心跳；独立watchdog只监督/终止计算，不续租；资源/监控失败静态错误，停止/丢租交有界恢复器，确定性索引失败记index_failed，数据库提交未知不盲重试。`--once`为一次恢复/领取/执行，0不意味着一定领取了任务，实际结果以get为准。收到停止信号后不得在锁等待结束时继续发布，事务末尾再检查停止和原租约。


## 来源采集模式（DEV014）

项目专用DSN及显式`vka-import-jobs migrate`后运行`vka-worker --sources`，或加`--once`只恢复/处理一票；无模型路径参数，也不会自动配置供应商。source_collect租约30秒、5秒心跳、Run600秒，max_attempts=1；进程崩溃后租约到期明确失败，不自动重抓未知请求。解析或下载在独立最小环境子进程进行，PG只持有短事务，HTTP准入提交后才发ACK。

成功只表示提取、原文/溯源与子索引任务同事务落库。还须独立运行`vka-worker --imports --model-root /absolute/model --assets /absolute/assets.json`发布索引。原主题完整快照与新资料一起验证64KiB/64块/16来源；超限拒绝，不截断或部分发布。取消、授权/版本变化、超时由原租约/最终提交检查阻止迟到结果；每次采集、编码、心跳和发布仍受原Run期限。数据库提交未知时不盲重试，API按原key恢复。

静态退出码/日志不代替公开持久回执。停机SIGINT/SIGTERM停止新领取并终止自建解析/下载子进程，留下未完成任务由租约恢复器处理；部署先停旧版本。原文逻辑删除与物理清理区分，详见API来源说明和DEV014票。
