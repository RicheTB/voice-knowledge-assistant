# 实时 API

规划采用 Python / FastAPI，承载 Conversation Agent。此目录没有运行代码或依赖。

负责实时对话、输入校验、授权、任务操作及SSE。业务规则复用共享领域模块，长研究交给PG队列和独立Worker。不可用进程内后台任务代替持久队列。
