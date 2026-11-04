# 语音知识助手 / Voice Knowledge Assistant

个人本机优先的知识助手。首版完成有界资料采集、可溯源 RAG 和文本多轮对话；后续支持中文优先、可打断的双向语音及移动端。

**当前状态：后端基础、noop持久队列、TXT导入、中文检索评测及BGE-M3本机真实评测已完成；DEV-005新增隔离开发范围的pgvector入库/检索能力，验收状态见任务票。** 可启动API、离线Worker或显式PG队列Worker；尚无Web界面、业务采集/问答接线或付费模型接入。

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

Python三个包以一个发行包安装：`vka_api`、`vka_worker`、`vka_core`。后续移动端不在当前交付范围。

## 技术与边界

- 产品Agent使用Agents SDK：API中的Conversation；Worker中的Planner、Quality、Knowledge Organizer。
- PostgreSQL保存事实、授权、任务和预算；pgvector + 中文词法检索；Redis只做缓存；S3兼容对象存储保存原始资料。
- 任务队列采用PG持久化表 + Python Worker；首版不引入RabbitMQ、Celery、LangGraph、Neo4j或Milvus。
- 文本供应商暂选DeepSeek，精确模型、端点及数值预算仍待确认。BGE-M3 FP32基线已完成合成题集实测，无答案门禁仍未通过；small/reranker/INT8候选及生产选型待验证，不自动切换供应商。
- HTTP/SSE用于文本与业务事件，不承担未来双向音频。文本保留完整记录；语音仅持久化总结，不存录音或逐字稿。

## 开始协作

1. 阅读 [AGENTS.md](AGENTS.md) 和 [CONTRIBUTING.md](CONTRIBUTING.md)。
2. 通过 [ARCHITECTURE.md](ARCHITECTURE.md) 找到现行设计及未解除的门禁。
3. 每个小任务用 [TASK_TEMPLATE.md](TASK_TEMPLATE.md)，先确认范围、负责人、独立复核人和验收命令，再实现。
4. 主Codex统筹，多模型Codex子Agent按文件边界实现，另一独立上下文复核。Qoder/ZCode旧贡献保留，不继续调度。代码任务唯一状态源为 `docs/tasks/`。

仓库默认私有；未选择开源许可证。不上传密钥、用户资料、记忆库全量、模型权重、数据库或真实会话日志。不因仓库私有而降低数据保护要求。

## 本地运行（DEV-001）

基线：Python 3.11.16、uv 0.12.16、macOS arm64。精确应用依赖见uv.lock；不修改系统Python。首次联网安装仅下载开源包。没有对应Python时，uv可能下载该固定版本。

```sh
uv sync --locked
# 可选：复制 .env.example 为 .env 后修改；也可直接使用默认配置
uv run --locked vka-api
```

API默认监听 `127.0.0.1:8000`。另一个终端运行：

```sh
curl http://127.0.0.1:8000/health/live
curl http://127.0.0.1:8000/health/ready
uv run --locked vka-worker --once
# 常驻空Worker：uv run --locked vka-worker，Ctrl-C停止
```

`/health/ready`只表示离线骨架启动完成，响应明确 `product_ready=false`，数据库、Redis、队列和模型均为 `not_configured`。不能用于宣称业务依赖健康。API和Worker收到SIGINT/SIGTERM后关闭；Uvicorn完成清理后重新抛出信号，SIGTERM在POSIX子进程中可表现为-15（shell为143），并非必须返回0。

配置优先级：进程VKA_环境变量 > 当前目录.env > 默认值。支持键见.env.example；未知.env键、畸形语法、非UTF-8内容及非法值失败退出，错误输出不包含配置值。间隔限定0.1–60秒。始终从仓库根目录运行以读取预期.env；不需要任何API key。

```sh
uv run --locked pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked python scripts/smoke_backend.py
```

最后一条使用隔离临时目录、真实安装入口和临时loopback端口，测试后关闭进程；不读取个人.env，不外呼供应商。限制网络监听的沙箱可能拒绝该命令，需在允许本机监听的环境执行。若uv默认缓存不可写，可显式设置 `UV_CACHE_DIR=/private/tmp/vka-uv-cache`（仅本机临时缓存，不提交到仓库）。

## PostgreSQL noop队列（DEV-002）

```sh
uv run --locked python scripts/test_pg_queue.py
```

一条命令创建隔离临时PG17集群，执行真实并发/恢复/CLI测试、验证重启持久性，最后停机清理。需要已有PG17程序和本机socket权限，不会触碰既有服务。持久开发实例、配置与迁移操作见 [infra/README.md](infra/README.md)。

配置VKA_DATABASE_URL后，必须显式 `vka-queue migrate`；`vka-queue enqueue --key demo` 入队，`vka-worker --queue --once` 消费，`vka-queue get UUID` 查状态。未传--queue仍离线运行。任务仅noop，无外部副作用；不得当作研究/收费任务入口。数据库故障停止处理并返回非零，不从日志假定成功。API健康检查仍仅针对API骨架，不承担Worker数据库就绪检查。

## TXT导入与中文检索评测（DEV-003）

```sh
# 显式读取自己选择的UTF-8文本；输出必须是新文件
uv run --locked vka-import-text --input /absolute/document.txt --source-id local-doc-001 --output /absolute/import.json
# 自带17题合成语料，不联网、不使用模型；输出也不能覆盖旧文件
uv run --locked vka-eval --dataset evals/chinese-smoke-v3/dataset.json --baseline --output /absolute/new-report.json
```

TXT导入限制1MiB/250000字符/2048块，统一BOM/NFC/换行后保存字符offset、原始与归一化hash；相同文本来自不同source_id保持不同身份。结果只是本地JSON，未写PG、未建向量索引；PDF尚未实现。不要将含私人正文的输出提交Git。

评测题集/使用协议/真实词法结果见 [评测说明](evals/chinese-smoke-v3/README.md)。Recall/MRR只统计有答案题，无答案单独统计空结果率。合成词法结果只验证工具，不能选择embedding模型或批准生产；未来candidate与reranked使用同一题集hash分别评分。

## BGE-M3本地评测工具（DEV-004）

已完成模型资产恢复/校验及真实ONNX CPU评测；固定revision、结果和复现见[评测说明](evals/bge-m3-cpu-v1/README.md)。15道有答案题Recall@5=1、MRR@5=0.9222，暖查询p95约141ms、峰值RSS1.593GiB；2道无答案题未拒绝，整体质量预筛未全过。默认API/Worker不加载模型，权重不进入Git，不以合成实测批准生产选型。

## 当前任务与下一步

任务真源：[DEV-001](docs/tasks/DEV-001.md)、[DEV-002](docs/tasks/DEV-002.md)、[DEV-003](docs/tasks/DEV-003.md)、[DEV-004](docs/tasks/DEV-004.md)。DEV-001～003已经通过[PR #1](https://github.com/RicheTB/voice-knowledge-assistant/pull/1)合并main。当前优先完成BGE-M3本机隔离评测，不把词法分数作为模型定案；真实研究队列的权限/预算、长任务心跳与业务API仍须逐项实现验收。Web、真实采集/问答尚未实现。

版本与改动清单见 [CHANGELOG.md](CHANGELOG.md)。

## 显式向量入库（DEV-005）

当前提供开发/评测用途的 `vka-vectors` 命令，状态与验收见[DEV-005](docs/tasks/DEV-005.md)。既有PG17/pgvector 0.8.6须可用，显式配置项目专用VKA_DATABASE_URL后才能迁移/读写；API/Worker不会自动迁移或启用模型。真实向量和隔离PG重启测试见[入库评测说明](evals/pgvector-smoke-v1/README.md)。

```sh
uv run --locked vka-vectors migrate
uv run --locked vka-vectors ingest --input evals/pgvector-smoke-v1/encoded-corpus.json \
  --owner-id local-evaluation-owner --scope-id demo-topic --key demo-import-1 \
  --output /absolute/new-ingest-receipt.json
```

输入使用版本化 `EncodedCorpus`：source正文/hash、分块/span、profile和真实向量。命令只保存完整新文件，不覆盖输出；输出写失败时数据库可能已经提交，使用相同key/相同输入重试获取原generation。收到generation后，`search`必须提供同一owner/scope/profile、generation、查询向量JSON和新输出路径；`resolve`在引用交付前再次过滤失效块。`delete-source`持久化tombstone，旧代与迟到入库不能恢复来源。

这是受信本机CLI，owner/scope隔离不替代未来API鉴权。generation仅ready、显式选择，未接正式业务active指针、后台采集、中文FTS/Redis或问答；同scope暂限8代，无自动回收或隐私彻底删除承诺。来源更新使用expected_current_sha256比较并交换，避免旧批次覆盖新版本。

向量CLI返回码：0为回执已记录；2为输入/执行失败（不能据此断言数据库一定未提交）；3为数据库已提交但回执文件不可用。对3使用相同输入/key与新输出路径恢复，不换key盲重试。
