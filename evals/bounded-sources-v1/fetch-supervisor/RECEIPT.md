# DEV014-C fetch supervisor 实现回执

状态：编码与离线验证完成；写集已冻结，待主独立复核。不是整票 DEV-014 验收完成。

仓库 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。用户提供基线 HEAD `6c32ff60`、分支 `task/DEV-014-bounded-sources`；遵照禁止 Git 的要求，没有运行 Git 来重新核实。执行者为当前 DEV014-C Codex 上下文，平台未在本上下文提供可核验的独立模型参数/调用 ID，不编造。

已读仓库 AGENTS.md、CONTRIBUTING.md、README.md、ARCHITECTURE.md、docs/tasks/DEV-014.md，以及 source_fetch/source_supervisor/local_encoding 相关实现与测试。用户本次限定写集优先；共享任务票、变更记录、BM 及最终集成由主负责。本分片未安装依赖、未运行 Git/BM、未访问真实外网或个人资料。

## 写集与 SHA-256

只编写以下四个源码/测试文件及本回执。最后核验时源码/测试 hash：

| 文件 | 字节 | SHA-256 |
|---|---:|---|
| packages/core/vka_core/source_downloader.py | 5143 | `ee1b53b7557b8ab8c2aaa82c85336b7a453de5275fc49389caf9e5055807a697` |
| packages/core/vka_core/fetch_supervisor.py | 16004 | `a50f8cf8b2ef7df1300c7fcfbf0e63e83060f0dcea02322eeee5322edb8b2bb4` |
| tests/test_source_downloader.py | 7235 | `229bb3483720c8227ed79e083e96c6562ca96abd19c93c547fe5bae62702db3c` |
| tests/test_fetch_supervisor.py | 19179 | `c27f0df405751b4c34068b6704755146387bf6617ed864e53ebf3550d7ee4030` |

仅供主核对的只读依赖快照（本分片未写）：source_fetch.py SHA-256 `a8ee276f2c538b2b2c6399f9d731e30e83d17e29ce0b754b7f969b01208a93e8`；source_supervisor.py SHA-256 `3c297f5b985b534f5de5356c4d56829a81e98763958dd1c669ae5fbad405c731`。

## 实现与协议

公开父接口保持 `fetch_supervised(url, *, allowed_hosts, on_attempt, heartbeat, stop, wall_seconds=60.0)`，成功精确返回 source_fetch 七字段。`FetchProcessError.code` 仅 source_fetch 静态 codes 加 resource_limit/lease_lost/stopped/monitor_failed，未知默认 fetch_failed；公开边界在 except 之外重新抛静态错误，异常上下文不携带 DB/OS/URL/正文。

父以 `sys.executable -I -B -m vka_core.source_downloader --raw-fd FD` 启动独立会话。`-B` 明确禁止隔离解释器写 pycache；仅白名单 PATH/LANG/PYTHONDONTWRITEBYTECODE 环境，stderr DEVNULL，close_fds=True，只通过 pass_fds 传 raw FD。不传 DB、密钥或应用配置。

父创建 0700 私有 cwd，预开 0600 control/raw 普通文件。stdin 是非阻塞父写管道；首行严格 UTF-8 JSON 精确字段 `{url,allowed_hosts,deadline}`，包含换行最多 32768 字节，deadline 为父 monotonic 绝对值。域名 IDNA 规范化，host 精确允许列表，配置枚举累计大小受限。

子复用冻结 fetch_source。每次其 HTTP 钩子发出并 flush `{type:"attempt",sequence:N,url:canonical}`，N 从 1 顺序增长、最大 20；然后阻塞读取唯一 ACK `{type:"go"|"refuse",sequence:N}`。错误/缺失/拒绝 ACK 均不会继续 HTTP；不重试或绕过 ACK。父拒绝非法/重复/跳号/流水发送的 attempt、重复 JSON 键、非有限 JSON 数值和非精确字段。每次 on_attempt 在父调用线程同步执行，只有严格 True，且回调后租约/stop/墙钟重验通过，才发 go。False 直接终止等待子进程并返回 attempt_limit；异常或非 bool 返回 monitor_failed（若同时已触发停止/过期，则已触发监督边界优先）。

成功子仅此时往 raw FD 写原字节（每块不超过 65536），stdout 输出精确 done 字段：type、media_type、original_uri、resolved_uri、fetched_at、attempts、redirects、raw_size、raw_sha256。失败输出 `{error:{code:静态值}}`/exit2。父不经 stdout 传 raw；stdout 累计最多 512KiB、单行最多 32KiB，读之前以及读之后均检查；无无界 JSON/file load。

父等待进程退出，拒绝 done 后尾随/重复结果。重新核验字段集合、MIME 白名单、原始 canonical URL、最后获准 URL、UTC 时间形状和值、attempts 与父 ACK 数一致、redirects=attempts-1 且最多 5、raw 普通文件及实际 size/hash（最多 20MiB，空字节允许，与 source_fetch 一致）。成功还强制最终 heartbeat/stop/墙钟检查。

独立 watchdog 不执行 DB 回调。墙钟每 URL 最大 60s，RSS 采样上限 512MiB，lease 30s、正常同步心跳 5s；watchdog 即使父卡在 on_attempt/heartbeat 仍可 SIGKILL/reap 子进程。子已退出时继续监督最终验证与心跳，迟到的 True 不会复活成功。沿用受信 local_encoding 的 ps/RSS/reap 辅助。子另设 RLIMIT_CPU 60/61s、RLIMIT_FSIZE 20MiB，CPU 不是墙钟、RLIMIT_AS 也不冒充 RSS。本实现不是 OS 沙箱。

清理按 watchdog→子进程→所有文件/管道→私有目录尝试全部资源；异常映射静态值，不泄露路径。代码没有生产私网/DNS 旁路选项；注入网络替身只在测试脚本内。

## 需主明确的契约字面边界

**冻结 source_fetch 的执行顺序是 DNS 校验 → on_attempt → 创建 HTTP/TLS 连接 → GET。故本实现保证无 ACK 不建 HTTP/TLS 连接、不发 HTTP，DNS 查询本身仍可在 ACK 前发生。** DNS 卡住由独立 watchdog 杀进程。如果“没有 ACK 不能发网络”字面上包含 DNS，则与冻结 source_fetch 接口顺序冲突；已在交付前向主报告，需主确认解释或另行调整冻结契约。本分片没有修改其他作者模块，也没有通过生产 monkeypatch 偷改 DNS 顺序。

## 实际验证

环境：Python 3.11.16，Darwin arm64，pytest 9.2.0。全部网络为合成测试替身；真实启动本机自有子进程，真实 kill/reap 和 `/bin/ps` RSS 采样。

1. 初次 `.venv/bin/python -B -m pytest -p no:cacheprovider tests/test_source_downloader.py tests/test_fetch_supervisor.py -q`：64 failed、28 passed，14.13s。两项根因：离线 Response 替身缺少 source_fetch 实际使用的 headers.get_all 接口；当前执行沙箱禁止 /bin/ps，监督器按设计失败关闭为 monitor_failed。另一次 source_downloader `-x -vv` 定位运行：1 failed，0.30s。同一阶段 ruff check 报 3 个 E501，已格式化修复。
2. `/bin/ps -o rss= -p $$` 在沙箱内实际返回 operation not permitted，exit127。按用户明确允许自有进程 RSS 权限升级，使用 require_escalated 运行测试，自动审核批准；没有放宽生产监督逻辑或假造 RSS 值。
3. 修复响应替身后，同两文件测试提升权限运行：**92 passed，11.87s**。
4. 添加 stdin 管道不读、最终成功后心跳阻塞、raw 0/20MiB、流水协议/取消/尾随/cleanup 边界后，最终命令：

```sh
.venv/bin/python -B -m pytest -p no:cacheprovider tests/test_source_downloader.py tests/test_fetch_supervisor.py tests/test_source_fetch.py tests/test_source_supervisor.py -q
```

提升权限实际结果：**399 passed，17.26s；0 failed、0 skipped**。包括本分片 101 项及冻结 fetch/解析监督回归 298 项。

5. 最终 `.venv/bin/ruff check --no-cache packages/core/vka_core/source_downloader.py packages/core/vka_core/fetch_supervisor.py tests/test_source_downloader.py tests/test_fetch_supervisor.py`：**All checks passed**。

真实自有子进程证据覆盖：ACK 等待不写 raw、每个 redirect 二次 ACK、DNS/HTTP 替身卡死、父准入回调卡墙钟/租约/stop、父 heartbeat 卡墙钟、退出后的最终 heartbeat 卡墙钟/租约；非法 ACK/重复键/配置过长/EOF，父拒绝/异常/非 bool，非法/重复/跳号/流水 attempt，错误 envelope 与退出码，stdout/raw 超限，真实 RSS 超阈值，监控不可用，最终 metadata/hash/size/日期/MIME/URL/计数重验及清理。

## 未覆盖与运行边界

- 不做真实外网、DNS 服务、TLS 服务器、PG/DB 事务、密钥、个人数据或费用调用。HTTP 前“持久计数”的提交语义由调用者 on_attempt 严格 True 前实现；本分片验证顺序和失败关闭，不冒充 PG 集成已完成。
- RSS 测试真实采样自建进程，但将阈值降低至 1MiB 并分配 8MiB；未实际消耗 512MiB。墙钟/lease 测试缩短阈值，未等待完整 60s/30s。没有实际耗尽 CPU/file rlimit 的平台矩阵测试。
- RSS/文件尺寸是采样/观测拒绝，不是内存分配预留或 OS 安全隔离；有采样延迟。stdout 的受信 emitter 自限 512KiB，父对不守约测试进程也有累计/尺寸拒绝；采样不能保证恶意写者从未瞬时超限。
- 父被同步 PG 回调阻塞时，子会被 watchdog 终止；父函数返回和私有目录清理仍须等该回调自身超时/返回。DB 回调不能无限等待，不能将子进程墙钟误报为整个调用的同步返回上界。父被 SIGKILL/断电的残留清理由运行方处理。
- watchdog 与 helper 使用 POSIX 会话/FD/ps；本次只有 Darwin arm64 实测。不是安全沙箱，不保证约束任意恶意程序产生的脱离会话后代；冻结下载器本身不会启动后代。
- 未实现/修改主的整体 Run 600s、PG 总 20 次、持久重试恢复、授权撤销/发布事务或原文持久存储；保留给主并行任务。没有新增本地重试。

现在冻结上述四文件写入，主可按表中 hash 独立复核和复现；本上下文不运行提交或发布。
