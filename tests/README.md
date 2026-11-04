# 测试入口

v0.2.0（2026-11-04，Codex）：新增配置/API/Worker基础测试，未覆盖产品RAG。

根目录 `uv run --locked pytest`。测试隔离VKA_配置和当前目录，不读取个人.env；Worker用实际安装包启动子进程，验证单次运行、非法配置和信号退出。`scripts/smoke_backend.py`单独验证真实HTTP/console入口与关闭，需要loopback监听权限。

当前Starlette对httpx TestClient产生一条弃用warning，保留可见并记录后续迁移；不掩盖为测试失败或零告警。任务票记录真实版本与通过数，PG/Redis/模型测试不得以本套替代。

DEV-002（v0.3.0，2026-11-04，Codex）：新增tests/integration真实PG并发/事务/恢复测试及CLI闭环。独立运行pytest时未指定scratch集群会skip，必须另跑scripts/test_pg_queue.py才能计集成通过。纯离线命令可用 `uv run --locked pytest --ignore=tests/integration`。

DEV-003（v0.4.0）：新增TXT输入/Unicode/identity/CLI保护测试和指标手算/分母/hash/坏run/gold结构校验。合成gold正确性仍需独立语义审核，pytest全绿不等于标注通过。scripts/smoke_retrieval.py验证安装后的两个入口及排名复算；不需要数据库、模型或网络。

DEV-004（v0.5.0，2026-11-04，Codex）：资产路径/普通文件/大小/hash、下载超时/短EOF/磁盘/发布保护、token/向量/排名与清单同次读取、watchdog异常和回执测试均不加载真实模型。运行`uv run --locked --group embedding pytest --ignore=tests/integration`；真实模型需另跑evals/bge-m3-cpu-v1/README.md中的受监控命令。开发者与独立故障注入证据见DEV-004，不能用离线通过数代替真实质量。可选组可能改变测试客户端告警表现，默认组的既有告警未因此声明修复。
