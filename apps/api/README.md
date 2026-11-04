# 实时 API

v0.2.0（2026-11-04，Codex）：新增vka_api基础模块。

仓库根目录执行 `uv run --locked vka-api`；默认127.0.0.1:8000。GET /health/live验证存活；GET /health/ready验证lifespan已启动，并明确业务依赖未配置、product_ready=false。关闭生命周期后恢复not_ready。

配置来自vka_core，启动失败错误不回显输入。此票没有Conversation Agent、业务授权/API、SSE或数据库连接；后续扩展不允许用进程内后台任务代替持久队列。测试与回滚见../../docs/tasks/DEV-001.md，完整运行说明见根README。
