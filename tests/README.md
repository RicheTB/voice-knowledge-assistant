# 测试入口

v0.2.0（2026-11-04，Codex）：新增配置/API/Worker基础测试，未覆盖产品RAG。

根目录 `uv run --locked pytest`。测试隔离VKA_配置和当前目录，不读取个人.env；Worker用实际安装包启动子进程，验证单次运行、非法配置和信号退出。`scripts/smoke_backend.py`单独验证真实HTTP/console入口与关闭，需要loopback监听权限。

当前Starlette对httpx TestClient产生一条弃用warning，保留可见并记录后续迁移；不掩盖为测试失败或零告警。任务票记录真实版本与通过数，PG/Redis/模型测试不得以本套替代。
