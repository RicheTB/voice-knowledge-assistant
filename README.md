# 语音知识助手 / Voice Knowledge Assistant

个人本机优先的知识助手。首版完成有界资料采集、可溯源 RAG 和文本多轮对话；后续支持中文优先、可打断的双向语音及移动端。

**当前状态：仓库初始化，尚无可运行应用。** 未安装依赖、执行产品测试或接通付费模型。不要把目录规划视为功能已实现。

## 仓库划分

采用一个 monorepo。Web、API、Worker不是三个独立仓库，开发成员也不各建一个产品仓库。

| 目录规划 | 职责 |
|---|---|
| `apps/client/` | React / TypeScript / Vite Web客户端 |
| `apps/api/` | Python / FastAPI实时API、文本对话和SSE |
| `apps/worker/` | Python后台采集、整理、索引和恢复 |
| `packages/` | agents、tools、workflows、contracts、domain、retrieval、storage、evals等共享模块；实际Python包结构待骨架任务落实 |
| `infra/` | 项目专用环境、迁移与运维脚本；不覆盖已有服务 |
| `tests/` | 契约、集成、故障恢复和端到端测试 |

目录入口只说明职责，不预先创建空Python包或冻结未经验证的依赖版本。未来移动端不在本次初始化范围内。

## 技术与边界

- 产品Agent使用Agents SDK：API中的Conversation；Worker中的Planner、Quality、Knowledge Organizer。
- PostgreSQL保存事实、授权、任务和预算；pgvector + 中文词法检索；Redis只做缓存；S3兼容对象存储保存原始资料。
- 任务队列采用PG持久化表 + Python Worker；首版不引入RabbitMQ、Celery、LangGraph、Neo4j或Milvus。
- 文本供应商暂选DeepSeek，精确模型、端点及数值预算仍待确认。Embedding基线与small/reranker/INT8候选待授权评测后定案；不自动切换供应商。
- HTTP/SSE用于文本与业务事件，不承担未来双向音频。文本保留完整记录；语音仅持久化总结，不存录音或逐字稿。

## 开始协作

1. 阅读 [AGENTS.md](AGENTS.md) 和 [CONTRIBUTING.md](CONTRIBUTING.md)。
2. 通过 [ARCHITECTURE.md](ARCHITECTURE.md) 找到现行设计及未解除的门禁。
3. 每个小任务用 [TASK_TEMPLATE.md](TASK_TEMPLATE.md)，先确认范围、负责人、独立复核人和验收命令，再实现。
4. 初始成员为Codex、Qoder、ZCode，角色可替换；高token实现工作优先Qoder，ZCode独立复核，Codex负责架构、UI/UX、任务边界与集成。

仓库默认私有；未选择开源许可证。不上传密钥、用户资料、记忆库全量、模型权重、数据库或真实会话日志。不因仓库私有而降低数据保护要求。

## 首批待办

仓库初始化之后，先落实任务入口、可验证的成员调用方式和代码目录权限，再拆解Python环境、API/Worker最小启动、配置、迁移与PG任务流。Embedding评测准备并行推进；真实调用、安装服务和下载权重仍需相应授权。

版本与改动清单见 [CHANGELOG.md](CHANGELOG.md)。
