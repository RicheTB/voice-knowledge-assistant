# 语音知识助手 / Voice Knowledge Assistant

个人本机优先的知识助手：有界资料采集、可溯源RAG和文本多轮对话。中文双向语音及移动端留作后续。

**main 已发布工程版本 0.38.0（PR41 已合并）；当前 Draft PR #42 的代码包版本为 0.41.0，尚未合并或发布。** PR #42 在0.38.0功能上继续增加了多项交付切片，包括双来源分歧展示、从核对建议准备手动补采草稿、持久化主题实体关系，以及显式核验后处理关系候选；这些均属于待评审分支。当前分支还修复了模拟试用usage标签、离线部分回答报告、本机文件采集后的文件框残留，以及逐子问语义评测标准，具体以各任务票为准。[模拟试用步骤](docs/FIRST-TRIAL.md#对照两份预约资料)

main上的0.38.0本机正式运行器仍只支持新建数据根。Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)已实现固定0.37.0 profile→全新0.38.0数据根的显式迁移，Ubuntu 24项门禁通过；PR尚未签收/合并，当前版本不可据此宣称已发布。该流程不支持自动就地降级，详见[DEV042](docs/tasks/DEV-042.md)与[本机手册](docs/LOCAL-RUNBOOK.md#升级、回退与问题定位)。

**先用模拟资料试用：** 首次在本机检出后，在仓库根目录准备依赖和前端构建：

```sh
./准备模拟试用.command
./启动模拟试用.command --check
./打开保留模拟试用.command
```

准备命令按锁文件建立仓库本地Python/前端依赖并构建页面；需要已有Python 3.11、uv、npm/Node及Homebrew PostgreSQL 17/pgvector。系统Node版本不符时，固定Node 24.22.2只下载到用户npm缓存。命令不安装系统软件、不启动/连接数据库、不创建或读取模拟工作区，也不访问模型密钥、真实来源或模型。依赖准备完成后，`--check`只检查本机条件。打开启动输出的本机url，从token_file读取本次登录令牌。按[首次试用手册与M1–M9操作表](docs/FIRST-TRIAL.md)完成资料、问答、补采、记忆和正常重开操作。回答、向量和费用为明确标记的替身，不需模型密钥；保留入口输入stop后留下数据，再次打开轮换令牌并继续使用。原“启动模拟试用.command”仍提供退出清空的临时体验。保留工作区的版本变化或未正常停止需要先核查，不能改摘要强行继续。

|现在可用|操作与边界|
|---|---|
|正式本机工作区|[启动、停机和备份恢复](docs/LOCAL-RUNBOOK.md)；保存完整文本和原件，模型/外发须明确授权|
|资料上传、指定网址、文本PDF|[有界采集与溯源](docs/tasks/DEV-014.md)；新建主题可选仅本机或渐进网页授权，渐进模式可预填最多3个精确授权主机内的首采URL，创建不抓取，用户复核后单独启动采集，见[DEV048](docs/tasks/DEV-048.md)和[DEV049](docs/tasks/DEV-049.md)。上传前先读本机文件，真正提交未知时按原key恢复，不自动重投|
|检索、问答与记忆|[混合检索/缓存](apps/api/README.md#混合检索与候选缓存dev010)、[授权对话](docs/authorized-chat.md)、[短追问及有界历史摘录](docs/chat-core.md)；真实回答准确度仍待评测|
|主题知识审核与关系问答|[显式关系提案审核](apps/api/README.md#主题知识提案审核dev055)仍需人工接受；普通问答可在问题明确点名关系路径两端时，沿当前索引代次的显式边有界补入原文证据，不做自然语言关系抽取，详见[DEV-098](docs/tasks/DEV-098.md)|
|问题补采|[指定网址与预授权自动补采](docs/automatic-research.md)；真实零候选可安排一轮，完成后手动再问；没有开放搜索或语义多轮研究|
|移除、清除与恢复核对|[主题隐私规则](docs/topic-privacy.md)及[恢复只读比较](docs/LOCAL-RUNBOOK.md#恢复费用与删除状态的只读核对dev027)；未知费用不清零，投影相同不自动解除恢复hold|
|工程评测与后续交付|[中文合成评测](evals/synthetic-scenarios-v1/README.md)、[连续交付计划](docs/OVERNIGHT-MVP.md)；DEV042受限迁移已通过Linux门禁但仍在Draft PR，M1/M9整体验收、真实质量、权威尾账和用户最终签收仍单列|

本地正常启动/同版恢复及[显式同schema跨版本新根恢复](docs/LOCAL-RUNBOOK.md)已交付，恢复继续冻结业务，原库/备份保留；[DEV015草稿PR13](https://github.com/RicheTB/voice-knowledge-assistant/pull/13)的异常信号动态签收缺口仍保留，不把正常启停扩大为任意中断恢复保证。

## 仓库划分

采用一个 monorepo。Web、API、Worker不是三个独立仓库，开发成员也不各建一个产品仓库。

| 目录规划 | 职责 |
|---|---|
| `apps/client/` | React / TypeScript / Vite Web客户端 |
| `apps/api/` | Python / FastAPI实时API、文本对话和SSE |
| `apps/worker/` | Python后台采集、整理、索引和恢复 |
| `packages/` | agents、tools、workflows、contracts、domain、retrieval、storage、evals等共享模块；共享vka_core及受控工具/领域模块 |
| `infra/` | 项目专用环境、迁移与运维脚本；不覆盖已有服务 |
| `tests/` | 契约、集成、故障恢复和端到端测试 |

Python三个包以一个发行包安装：`vka_api`、`vka_worker`、`vka_core`。后续移动端不在当前交付范围。

## 技术与边界

- 产品运行时Agents SDK已用于Conversation；Worker中的Planner、Quality、Knowledge Organizer仍为规划，当前采集/索引使用受控确定性工具。
- PostgreSQL保存事实、授权、任务和预算；pgvector + 中文词法检索；Redis只做缓存。个人本机MVP先用PG有界原文适配器，S3兼容对象存储留作后续适配器，详见DEV014取舍。
- 任务队列采用PG持久化表 + Python Worker；首版不引入RabbitMQ、Celery、LangGraph、Neo4j或Milvus。
- 文本供应商暂选DeepSeek，DEV013要求显式选择已审核模型profile、canonical端点与数值预算；默认不选择模型、不授予外发。DEV-109补充显式日期到引用时刻的离线证据约束，98项相关回归通过；Mill独立只读静态终审P0–P3=0（未运行测试/构建），首审3项P2均已修。DEV-108在用户限定的虚构题集和明确授权下完成受限DeepSeek评测及q15单题复测；AI辅助预评分非盲且非人工，19条人工评分仍待完成，`model_approval=false`。密钥只用于该测试，未进入代码、文档、构建产物或提交；测试报告为本机0600未跟踪文件。BGE-M3 FP32基线已完成合成题集实测，无答案门禁仍未通过；small/reranker/INT8候选及生产选型待验证，不自动切换供应商。
- HTTP/SSE用于文本与业务事件，不承担未来双向音频。文本保留完整记录；语音仅持久化总结，不存录音或逐字稿。

## 开始协作

DEV009文本检索开关、严格请求/响应和完整时序见[API说明](apps/api/README.md#文本检索与证据重验dev009)。它返回带当前版本与来源位置的候选证据；客户端引用前可重新验证，版本失效返回409。默认关闭、仅本机、固定本地模型，没有收费推理或答案生成。

DEV010增加[jieba/FTS混合检索与Redis配置](apps/api/README.md#混合检索与候选缓存dev010)：默认dense/cache off，旧代需显式重建后才可hybrid；热点命中跳过模型计算但仍由PG校验当前证据。专用Redis故障回源，不能作为事实库。升级先停旧API/Worker再显式迁移。

1. 阅读 [AGENTS.md](AGENTS.md) 和 [CONTRIBUTING.md](CONTRIBUTING.md)。
2. 通过 [ARCHITECTURE.md](ARCHITECTURE.md) 找到现行设计及未解除的门禁。
3. 每个小任务用 [TASK_TEMPLATE.md](TASK_TEMPLATE.md)，先确认范围、负责人、独立复核人和验收命令，再实现。
4. 主Codex统筹，多模型Codex子Agent按文件边界实现，另一独立上下文复核。Qoder/ZCode旧贡献保留，不继续调度。代码任务唯一状态源为 `docs/tasks/`。

GitHub 仓库当前为公开状态；截至 2026-12-03 尚未配置开源许可证，公开可见不等于授权复用或分发。不要向仓库上传密钥、用户资料、记忆库全量、模型权重、数据库或真实会话日志；仓库公开也不放宽数据保护要求。

## 开发骨架运行（DEV-001）

实际试用请先按[本机手册](docs/LOCAL-RUNBOOK.md)启动完整服务；下面仅为开发骨架的单服务入口。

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

TXT导入限制1MiB/250000字符/2048块，统一BOM/NFC/换行后保存字符offset、原始与归一化hash；相同文本来自不同source_id保持不同身份。此CLI结果只是本地JSON；DEV014另提供PDF/网页来源的持久上传与入库入口。不要将含私人正文的输出提交Git。

评测题集/使用协议/真实词法结果见 [评测说明](evals/chinese-smoke-v3/README.md)。Recall/MRR只统计有答案题，无答案单独统计空结果率。合成词法结果只验证工具，不能选择embedding模型或批准生产；未来candidate与reranked使用同一题集hash分别评分。

## BGE-M3本地评测工具（DEV-004）

已完成模型资产恢复/校验及真实ONNX CPU评测；固定revision、结果和复现见[评测说明](evals/bge-m3-cpu-v1/README.md)。15道有答案题Recall@5=1、MRR@5=0.9222，暖查询p95约141ms、峰值RSS1.593GiB；2道无答案题未拒绝，整体质量预筛未全过。默认API/Worker不加载模型，权重不进入Git，不以合成实测批准生产选型。

## 当前任务与下一步

任务真源为[docs/tasks](docs/tasks/)；DEV001～014、DEV016～018已发布，DEV015本机交付保留草稿PR13。DEV020实现有界长对话摘录；DEV-121完成会话目录加载/空态/未知创建/分页失败反馈工程切片。DEV-111 macOS原生目录选择器合成验收仍等待用户完成文件夹选择，不能用自动化替代人工系统对话框签收。DEV-108受限合成评测已完成，AI辅助预评分不能代替19条人工评分；真实语义质量、自动问题驱动补采、保留/RPO和最终MVP体验验收仍待完成。搜索供应商与超出DEV-108测试边界的模型调用须有明确配置/授权。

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

这是受信本机CLI，owner/scope隔离不替代API鉴权。新代初始ready；`vka-vectors search/resolve`只读ready，active/retired需使用下述租约接口。DEV010中文FTS/Redis适用于业务search入口，DEV013问答复用此入口；同scope最多8代，无自动回收或隐私彻底删除承诺。来源更新使用expected_current_sha256比较并交换，避免旧批次覆盖新版本。

向量CLI返回码：0为回执已记录；2为输入/执行失败（不能据此断言数据库一定未提交）；3为数据库已提交但回执文件不可用。对3使用相同输入/key与新输出路径恢复，不换key盲重试。


## 索引切换与读者租约（DEV-006）

`vka-vectors migrate`显式应用002追加迁移；`vka-index`不自动迁移。先完整构建ready代，再查看当前版本，用期望版本激活：

```sh
uv run --locked vka-index status --owner-id local-evaluation-owner --scope-id demo-topic \
  --output /absolute/new-status.json
uv run --locked vka-index activate --owner-id local-evaluation-owner --scope-id demo-topic \
  --generation-id GENERATION_UUID --profile-id PROFILE_ID --expected-index-revision 0 \
  --output /absolute/new-activation.json
uv run --locked vka-index acquire --owner-id local-evaluation-owner --scope-id demo-topic \
  --profile-id PROFILE_ID --ttl-seconds 30 --output /absolute/new-lease.json
```

UUID/profile来自入库回执，expected来自刚读出的status。所有输出父目录须已存在；回执为新文件，不能覆盖。`search`用`--lease-token`、`--profile-id`、`--vector-file`；`resolve`用同租约及`--chunk-ids`，返回前过滤旧正文/删除。`renew`续租，`release`释放；每个命令都显式传owner/scope/output，可用`--help`查看字段。

TTL默认30秒，允许1–60秒，总寿命最多300秒，每scope最多128活租约。推理放在短数据库事务外；到期不能复活，调用方重新取得active/profile后重试。切换只允许包含所有当前未删来源且data_revision未过时的候选；同事务退休旧代、激活新代、指针及index_revision递增。持有旧租约的读者在期限内仍可读旧代；事实更新/删除会立即过滤旧证据，因此新索引激活前可能暂时少召回。缓存以后必须携带data_revision/index_revision等上下文。

activate回执的data_revision表示本次操作时当前事实版本（幂等恢复也如此），不是原建表快照。CLI码0/2/3含义沿用向量CLI。尤其acquire**不是幂等**：码3说明未知租约已占容量，最多等60秒过期后再申请；不盲重试。activate可用相同expected/目标重试恢复；ABA后的旧expected拒绝。旧代物理表保留，回滚只切索引且须同事实快照，不能恢复旧/删除正文。002升级后不直接降到只认识001的旧版本，保留兼容层或前向修复。

真实切换/重启证据见[生命周期评测](evals/index-lifecycle-v1/README.md)，完整边界见[DEV-006](docs/tasks/DEV-006.md)。默认API/Worker尚不调用这些接口。


## 本机TXT任务导入（DEV-007）

显式迁移前停止旧Worker，新版本禁止与仅支持noop的旧版本混跑。安装本地编码依赖 `uv sync --locked --group embedding`，权重已按[固定清单](evals/bge-m3-cpu-v1/assets.json)准备；程序不会自动下载。配置专用VKA_DATABASE_URL，创建清单文件，例如：

```json
{"documents":[{"source_id":"my-doc","path":"/absolute/document.txt"}]}
```

```sh
uv run --locked vka-import-jobs migrate --output /absolute/new-migration.json
uv run --locked vka-import-jobs submit --owner-id local --scope-id topic-one \
  --manifest /absolute/manifest.json --key import-001 --output /absolute/new-job.json
uv run --locked --group embedding vka-worker --imports --once \
  --model-root models/bge-m3-5617a9f --assets evals/bge-m3-cpu-v1/assets.json
uv run --locked vka-import-jobs get --owner-id local --scope-id topic-one \
  --task-id TASK_UUID --output /absolute/new-status.json
# cancel提供相同owner/scope/task-id和新output；完成后的索引由vka-index获取租约检索
```

TASK_UUID取submit回执。一次提交该主题全部当前未删TXT（1–16文件、原始/归一化各≤64KiB、总≤64块；包含全空白块的输入提前拒绝），不能通过漏文件暗中删除来源。提交时保存归一化快照和raw hash，不保存原文件路径，不保证原始字节还原。Worker不会重读之后变化的原文件。正文/索引/成功事件同事务发布；资料或索引期间变化则失败，按当前完整批次显式重提，不自动合并。

每主题最多4个queued/running任务、3次租约尝试、600秒总期限；编码子进程墙钟120秒、采样RSS4GiB，心跳5秒、租约30秒。独立监督避免阻塞DB心跳让计算失控；取消/停止/丢租不会发布迟到结果。正常停止清理自建子进程/私有临时正文；SIGKILL/断电残留可能需手工清理。监控依赖本机`/bin/ps`，不可观测时失败关闭，不能当成未受限执行。

终态清任务payload，状态查询只含元数据；`result_current=false`表示历史结果已经失效。旧事实/物理向量表保留，八代满返回静态失败，不做自动GC。提交相同key和归一化内容恢复原任务；输入已变或提交回执丢失时使用`get --key 原提交key`（同时提供owner/scope）查询，不需要原文件或manifest；已知task-id也可查询，不能换key盲重试。CLI 0为新回执保存、2为操作失败（DB提交可能未知）、3为已提交但回执不可用；所有输出都必须是新文件且父目录存在。未来API需要鉴权和上传限制；本CLI只面向受信本机。

[DEV007任务票](docs/tasks/DEV-007.md)记录实际开发者、返工与签收；[真实导入报告](evals/import-pipeline-v1/README.md)记录合成TXT/真实模型和两次PG重启。模型无答案质量门禁仍未通过，不将这个管线smoke算作完整RAG验收。


## 本机HTTP上传与任务管理（DEV008）

默认关闭，显式配置项目数据库、本机token和服务端owner后启用。完整请求Schema、限制、错误恢复与启动说明见[API指南](apps/api/README.md)。HTTP上传只保存内容快照入队，由既有Worker编码并发布；无需服务器文件路径，不加载模型，不自动迁移。

```sh
# 只在自建私有PG、临时本机API与固定本地资产上测试，不调用供应商
uv run --locked --group embedding python scripts/test_pg_queue.py \
  --http-import-report /absolute/new-http-report.json \
  --model-root /absolute/model-root --assets evals/bge-m3-cpu-v1/assets.json
```

证据与失败记录见[HTTP验证](evals/http-import-v1/README.md)；合成闭环不代表模型无答案门禁或完整MVP验收。

## 本机Web工作区（DEV011）

先构建apps/client，再用既有强token、数据库和本地模型配置显式开启workspace；浏览器打开同源/app/。操作与启动见[API工作区指南](apps/api/README.md#本机web工作区dev011)和[前端说明](apps/client/README.md)。主题元数据与任务历史存PG，凭据只在页面内存。支持TXT/Markdown完整批次、受限Obsidian vault文件夹导入、未知提交按key恢复、取消、候选检索与引用前重验；没有生成回答或自动外呼。

真实浏览器验证使用自有临时PG/API与合成TXT，命令与已执行结果见[DEV011](docs/tasks/DEV-011.md)及[验证证据](evals/workspace-v1/README.md)。独立安装的Python wheel不包含前端dist，必须另行构建并配置绝对路径。


## 网页与PDF来源（DEV014）

[API来源说明](apps/api/README.md#有界来源采集dev014--v0150)包含政策、二进制上传、进度、溯源与回滚。默认仅本地，用户可上传TXT/Markdown/静态HTML/文本PDF；指定HTTPS需显式精确主机和有效期授权。分别启动`vka-worker --sources`与`vka-worker --imports`，采集完成不等于索引发布。页面和任务都保留原key用于未知结果恢复。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.42.9-doc|2026-12-03|Codex；Bernoulli（终审P0–P3=0，只读）|DEV-125保持唯一常驻记忆状态区；聚焦8 passed/19 skipped，Node24.22.2 TypeScript/Vite49 modules和diff通过；实现提交`4e76c7d`对应Actions run204通过24项Linux PostgreSQL17迁移矩阵。PR #42保持Draft；真实读屏、M8/MVP仍开放|
|v0.42.8-doc|2026-12-03|Codex；Huygens（终审P0–P3=0，只读）|DEV-124提交`88f54c7`已同步PR #42；聚焦回归6 passed/8 skipped、TypeScript、Vite49 modules和diff通过；Actions run202通过24项Linux PostgreSQL17迁移矩阵。PR保持Draft；M8/MVP及真实读屏仍开放|
|v0.42.7-doc|2026-12-03|Codex；Huygens（终审P0–P3=0，只读）|DEV-124知识审核确认空列表状态只播报一次；聚焦6 passed/8 skipped，TypeScript和Vite49 modules通过，终审发现P0–P3=0。PR同步/new-head CI待核；M8/MVP及真实读屏仍开放|
|v0.42.6-doc|2026-12-03|Codex；Peirce（终审P0–P3=0，只读）|DEV-123已推送PR #42；五项聚焦回归5 passed/43 skipped，Node24.22.2 TypeScript/Vite构建与diff通过；Actions run199（head d5a5cf6）和run200（文档head 2b870a2）均通过24项Linux PostgreSQL17迁移矩阵。M8/MVP真实读屏仍开放|
|v0.42.2-doc|2026-12-03|Codex|登记DEV-122提交`3292e7c`对应GitHub Actions run197成功（Linux PostgreSQL17迁移矩阵24/24）；独立CI证据不替代客户端回归、读屏或M8/MVP验收|
|v0.42.1-doc|2026-12-03|Codex + Banach|DEV-122终审P0–P3=0，补齐会话列表group无障碍语义；1项聚焦回归、Node24.22.2 TypeScript/Vite构建与diff通过。DEV-121前一PR head run196的24项Linux迁移矩阵通过；当前PR仍Draft，M8/MVP仍开放|
|v0.42.0-doc|2026-12-03|Codex|DEV-122为聊天会话选择列表补充分组可访问语义；1项回归修复前失败、修复后通过，Node24.22.2 TypeScript/Vite构建通过，独立复核发现的任务票证据缺口已补、终审待回；R-074/M8/MVP仍开放|
|v0.41.9-doc|2026-12-03|Codex|DEV-121补充会话目录加载与已核实空态，覆盖未知创建、选中会话刷新和分页失败；四项聚焦回归、Node24.22.2构建与独立终审通过，M8/MVP仍开放|
|v0.41.8-doc|2026-12-03|Codex|记录DEV-120主工作区当前来源空态/数量反馈、隐私页返回后重新读取、5项聚焦回归及独立终审；M8/MVP仍未验收|
|v0.41.7-doc|2026-12-03|Codex|记录DEV-119提交对应GitHub Linux PostgreSQL 17迁移矩阵run 192成功（24/24）；不把CI等同于M8或MVP验收|
|v0.41.6-doc|2026-12-03|Codex|DEV-119让来源列表读取失败在主工作区提供刷新恢复指引，并记录锁定/恢复回归；不代表M8或MVP验收|
|v0.41.5-doc|2026-12-03|Codex|更正GitHub仓库为公开状态，并说明尚未配置开源许可证；公开可见不等于授权复用或分发|
|v0.41.4-doc|2026-11-30|Codex|DEV-109最终静态终审P0–P3=0，测试证据由Codex执行；保留Draft PR与MVP未验收边界|
|v0.41.3-doc|2026-11-30|Codex|DEV-109更新至返修后98项相关回归，记录3项静态发现已修和最终复核待回；保留Draft PR与MVP未验收边界|
|v0.41.2-doc|2026-11-30|Codex|更新DEV-109至返修后97项相关回归，并记录静态复核待回；保留Draft PR与MVP未验收边界|
|v0.41.1-doc|2026-11-30|Codex|增加DEV-109显式日期与引用时刻的工程状态及本机真实评测等待项；保留Draft PR与MVP未验收边界|
|v0.15.0|2026-11-05|Codex|补来源模块和运行入口、PG原文取舍；区分工程签收、发布待办与MVP最终验收|
|v0.15.1-doc|2026-11-05|Codex|更新DEV014工程签收与最终证据入口，保留发布和完整MVP未完成边界|
|v0.15.4-doc|2026-11-05|Codex|同步已发布/草稿实际边界，增加DEV016模拟优先与分层评测入口；0.15.2/3在DEV015分支|
|v0.15.5-doc|2026-11-05|Codex|新增运行时0.15.1中文追问与隔离/失效边界，保留旧评测和完整MVP门禁|
|v0.16.0-doc|2026-11-05|Codex|补登记DEV018证据分类/规范拒答/资料入口及0.16.0已发布状态；真实语义质量未验收|
|v0.17.0-doc|2026-11-05|Codex|新增DEV019指定来源问题补采入口与范围，修正当前任务说明|
|v0.18.0-doc|2026-11-05|Codex|增加DEV020本地有界摘录、失效与授权入口，保留语义总结/质量门禁|
|v0.21.0-doc|2026-11-06|Codex|补预授权自动补采与空主题入口、限额/不自动收费边界及操作契约|
|v0.22.0-doc|2026-11-06|Codex|增加完整本机启动/停写备份与恢复删除重放入口，保留旧异常签收/跨版本升级和真实质量限制|
|v0.23.0-doc|2026-11-06|Codex|增加显式模拟试用和通用首次使用引导入口，明确临时数据与真实质量边界|
|v0.24.0-doc|2026-11-06|Codex|增加上传前可读性和POST后恢复分界入口|
|v0.25.0-doc|2026-11-06|Codex|增加恢复状态导出/比较入口及等值不自动解锁的边界|
|v0.26.0|2026-11-06|Codex|增加模拟启动检查/双击入口与M1–M9用户试用导航|
