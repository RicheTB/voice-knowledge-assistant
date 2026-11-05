# DEV014 独立 HTTP / Worker 集成复核

2026-11-05。仓库 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`，源码版本 0.15.0。

结论：在下列精确快照与测试边界内，未发现新增需要返工的 HTTP / Worker 集成缺陷。主已发现并修复的 `cancelled` / `lease_expired` 回执 500，经独立真实 PG + 实际 socket 两终态复验通过。此结论不是 DEV014 整票完成或持久层/进程监督整体签收。

## 范围与约束

- 已读 AGENTS、README、CONTRIBUTING、ARCHITECTURE、docs/tasks/DEV-014.md，以及 Lagrange 回执 `/private/tmp/vka-dev014-http/RECEIPT.md`。
- 主要只读复核 source_routes/test_source_routes、config、API main/LocalHTTP、source_worker/Worker main、test_source_http_limits、integration/test_source_pipeline_pg。
- 仅为接口语义和错误映射，窄读 import_routes、source_jobs/import_jobs、queue、source SQL 终态触发器及 fetch_supervisor 回调异常边界；没有重复审核 PG 库或进程监督整体实现。没有读未冻结 UI。
- 没有调用 Git/BM、安装依赖、读取 .env/密钥/个人资料、访问真实 provider 或真实外网。探针、日志、报告仅写本目录；临时 PG 为独立 `/private/tmp/vka-pg-dev014-review-http-*`，只开私有 Unix socket。HTTP 仅 127.0.0.1 随机端口，全部自行创建与清理。
- Python 主测试使用 `-B` / `PYTHONDONTWRITEBYTECODE=1`，pytest 禁 cacheprovider；未修改仓库源码、Git 或依赖。实际解析使用已安装的原入口；复核结束检查其已有 source_parser/source_extract 字节码时间早于本次探针。

## 背景问题与最终快照

Lagrange 原冻结 source_routes 为 `1a16e486fc84cceb9b932edd522fe96475850f8734232b0ffe2f3b31650a99ee`。主在真实 smoke 的取消恢复阶段发现：SQL 会输出 `cancelled` 和 `lease_expired`，原 SourceReceipt Literal 漏掉这两码，导致 GET by-key 500。作者 430 项以纯 mock 的 FAILURES 集合覆盖，未包含 SQL 产生的两码。此问题归属主既有发现，**没有重复列为本次新增未修缺陷**。

主修复后的 source_routes 与新增 pipeline 测试 hash 与通知完全一致。首次 PG 探针期间，持久实现由主继续修订；末次在新的 source_jobs/import_jobs 上完整重跑限定 8 + 12 项，`hashes-before.json` 与 `hashes-after.json` 全部相同。以下为该轮前后均一致的 SHA-256：

```text
21954cc104ee46278178f0124c43368c13ede6a752b55e5f9bc5b201daa57e84  apps/api/vka_api/source_routes.py
186e10dbb8722b7bd0e8c2f19f9e9aab2f7b5efe38827685fa2b3cb371177ee9  tests/test_source_routes.py
89ba0aac3dd7e299b2c8d0f306037d13f863856789d9f89a1628ce07b4bd3a14  packages/core/vka_core/config.py
f04c69e00675b5da5ba999fb7097cdf405d9a5483c3e60283c2db2be0f476d1d  apps/api/vka_api/main.py
61e2dca37d57d29f593a8a1ccab4ed6865cb25b12009c88bad871e709611d124  apps/api/vka_api/local_http.py
70513bd6274d7b01db8fa3eeb1992bad73b21aa07bd2f4b978f1ec3202236fd6  packages/core/vka_core/source_worker.py
a781e587acf8d999c6086cb7b184984a38182c292f82f7c540404f93e0534c1f  apps/worker/vka_worker/main.py
1ad0bf027a1e5e25c547f4c79433b60b0450d4dbda5b125f1d3cecee327525c3  tests/test_source_http_limits.py
6665081e96e6224ed2d8079eeb4a8a43c42489425ecde9390f4985ba7754167f  tests/integration/test_source_pipeline_pg.py
d05f9228ba770f3ed5cc547bbce67a9e698b8cd35f08715b9b133430c0e2df8a  packages/core/vka_core/source_jobs.py
bb92423f510b59b37e91ea081397ab9e6e25eb6f94152abc7481dc7cb9942c95  packages/core/vka_core/import_jobs.py
```

首次只读依赖 hash 为 source_jobs `f520cf47340210aea61c67abc64d279e3e2161d65a55c060ed1ba3bc382d4d38`、import_jobs `2b196e40ddb048a718456322ca9bc7071c988a4732ad4a14c61cef29337bd4fd`；不把首次组合测试当最终依赖快照的证据。

Archimedes 已通知的“最终 lease SQL 跨授权自然到期仍可 publish”P1 与“BOM 二次 normalization 溯源 hash 不一致”P2，由主处理持久范围。本复核未重做这两个专用反例，也不以组合回归通过宣称其独立签收。

## 实际执行的命令与结果

下列工作目录均 `/private/tmp/vka-dev014-review-http`，使用仓库现有 .venv，未 uv sync/install。

### 基线

```sh
env -i HOME=/private/tmp/vka-dev014-review-http TMPDIR=/private/tmp/vka-dev014-review-http PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev014-review-http/pytest-baseline /Users/zyb/Desktop/mcp/voice-knowledge-assistant/tests/test_source_routes.py /Users/zyb/Desktop/mcp/voice-knowledge-assistant/tests/test_source_http_limits.py
```

exit 0：**444 passed in 6.93s**，其中作者 430、主容量 14。本轮 source_routes 已包含两码修复。此轮结果为工具回执，未另生成原始日志文件。

### 自建 PG + 实际 socket + Worker 组合

```sh
env -i HOME=/private/tmp/vka-dev014-review-http TMPDIR=/private/tmp/vka-dev014-review-http PATH=/opt/homebrew/opt/postgresql@17/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 LC_ALL=C LANG=C /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B /private/tmp/vka-dev014-review-http/run_review.py
```

包装脚本 `run_review.py` 保留完整 initdb/pg_ctl/pytest 参数；每轮新建临时集群，每测试新建数据库。PG 为 Homebrew PostgreSQL 17.11。pg_ctl start/stop 均 exit 0，最后删除自建集群。最后一轮外层命令省略 HOME 赋值，其余参数相同；脚本内部仍显式构造隔离环境。

内部实际测试命令（绝对路径，环境由脚本构造）：

```sh
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B -m pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev014-review-http/pytest-pipeline /Users/zyb/Desktop/mcp/voice-knowledge-assistant/tests/integration/test_source_pipeline_pg.py
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B -m pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev014-review-http/pytest-independent /private/tmp/vka-dev014-review-http/test_independent.py
```

首次成功轮：8 passed in 2.98s；12 passed in 4.28s；均 exit 0。

第二成功轮：8 passed in 3.04s；12 passed in 4.21s；均 exit 0。随后交付 hash 检查发现主再次修改 import_jobs，从 `ea865e840c6b1d9f3061b5e11167b2b6f969274240677893b431e8e186923286` 变为上表 `bb9242…`，因此再跑同一限定组合，而非把旧结果套到新源码。第二轮记录 `*-second-pass.log`、`hashes-second-pass.json`。

最终快照轮：**8 passed in 4.43s；12 passed in 4.22s；均 exit 0**。原始日志 `pipeline.log`、`independent.log`；首次保存在 `*-first-pass.log`。最终轮前后 hash manifests 相同。

### 独立 ASGI 与响应边界

```sh
env -i HOME=/private/tmp/vka-dev014-review-http TMPDIR=/private/tmp/vka-dev014-review-http PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev014-review-http/pytest-asgi /private/tmp/vka-dev014-review-http/test_asgi_boundaries.py
```

exit 0：**4 passed in 0.60s**。其中 URI 项是明确记录当前可信边界的 characterization，不是声称恶意 URI 被 HTTP 拒绝。

合计不同 pytest case 为 **444 + 8 + 12 + 4 = 468 项通过**，独立新增探针为 16 项；额外两轮复跑共 40 项不重复计入这个总数。部分 case 内含多种反例循环（如全部 19 个 Source FAILURES）。没有应用测试失败或 skip。

### 失败尝试

- 首次使用无 LC_ALL/LANG 的隔离环境在默认沙箱执行同一 run_review.py：initdb exit 1，`shmget(...): Operation not permitted`。记录 `initdb-sandbox-denied.log`，集群目录已清理。
- 按已授权本机 PG 范围提权后，initdb exit 0，但缺少 LC_ALL 的两次启动均 pg_ctl start exit 1。保留诊断后确认 `postmaster became multithreaded during startup`，PG 明确提示设置 LC_ALL。记录 `postgres-locale-failed.log`。两次自建失败目录均已清理。
- 给自建环境显式设置 LC_ALL=C、LANG=C 后，三轮成功执行以上全部 8+12 项。上述失败是本机 PG 启动环境失败，不是产品测试通过，也没有通过连接既有 PG 绕过。
- 交付前的独立 hash guard 曾 exit 1（AssertionError: Source drift since last verified snapshot），对应主正在修订 import_jobs，未继续声称旧快照为最新；保留 `hashes-final-observed.json` 并再次通过最终轮 8+12。
- 只读定位曾对不存在的 migrations 路径/glob 查询失败；后改读 vka_core/sql。末次 shell glob 检查自建 PG 目录时无匹配（exit 1），与清理完成一致；不将这些查询算成测试。

## 独立关键反例及真实边界

|检查|实际执行与结论|
|---|---|
|20MiB 精确例外|真实 Uvicorn + TCP HTTP：20MiB 原始 body 202，仓储 stub 收到精确长度 bytes；20MiB+1 仅发送请求头得到 413。错误尾斜线保留 128KiB 上限。ASGI 无 Content-Length 流累计 20MiB+1 拒绝，精确 20MiB 放行。大体积成功项使用 stub，**没有声称 20MiB 正文能成功解析或索引**。|
|auth before body|实际 socket 发送 20MiB Content-Length + Expect:100-continue、无 token、不发送正文，立即收到最终 401，没有 100 Continue，仓储未调用。敏感头重复亦在 ASGI receive 前拒绝，既有测试覆盖该断言。|
|断连与 shield 容量|实际 TCP 上传进入同步仓储后关闭客户端 socket；阻塞期间第二上传静态 503，政策读仍 200；释放后原 key 读取 queued。另独立 ASGI 同时取消 8 个真实线程池仓储调用的外层 transport task，8 槽仍占用，第九请求 503 且不 receive；同步线程退出后全部归零。半包后 http.disconnect 不入库且释放两槽。|
|未知提交恢复|实际 PG submit_upload 提交完成后由包装器抛 QueueError；socket POST 返回 503/storage_outcome_unknown，原 key GET 200 可读原 queued 任务；同 body/key 重试得到同 task_id，换内容 409，数据库仅一条任务且 attempts=0。|
|两种 SQL 终态|独立 socket 上传后 POST cancel；另上传后真实 claim，独立 SQL 使自有任务租约过期，再调用实际 recover_sources。两种状态按 key/id 均 200 且相等，码分别 cancelled/lease_expired；无再次 claim。主新增两项 TestClient+PG 测试亦通过。|
|其余失败映射|在真实 claim 后从 payload 注入全部 19 个 SourceJobError/FAILURES，使用实际 fail_source 持久化，再实际 HTTP by-key 读取；均 failed、静态码可读、无重派和 success 日志。这是异常注入+真实持久化，**不等于 19 种解析/网络故障均实际发生**。SQL 独有两码另测，不再只信 FAILURES 集合。|
|owner/路径/query/媒体|实际 socket 与 ASGI 重复 Content-Type、重复 Authorization、重复 MIME 参数、编码换行路径、额外 owner query、重复 provenance digest query 均拒绝且不调用对应仓储。真实 owner=other 的独立 create_app 读不到 owner 的已提交 key；跨 topic 404；错误 token 401。其余 JSON 重复字段与媒体矩阵由 430 项复跑支持。|
|Worker 取消/停止/撤权|实际上传进入真实解析后，在调用 store_result 前通过 HTTP cancel、通过 HTTP 刷 policy revision、或设置 stop。poll 返回 2；没有子索引、没有 succeeded。取消回执可读 cancelled，撤权 authorization_required；停止保留 running 租约供后续恢复，不伪造已取消/成功。|
|URL 准入撤权|注入受控 fetch（绝不真实联网），先用实际 HTTP 撤权，再调用真实 on_attempt；包装成 FetchProcessError(monitor_failed) 后，worker 保留原 authorization_required，真实 request_count=0、无子索引。覆盖被 supervisor 静态错误包装后，业务授权原因仍保留的接线。|
|Worker 索引提交未知|真实解析与 prepare_index 已提交后抛 QueueError，经过实际 Worker main --sources --once 返回 2，日志无注入 secret/成功提示；HTTP 恢复 phase=index_queued、result_current=false。第二次 poll 为空，prepare 仅一次，真实库恰一 source_collect + 一 txt_import。没有盲 fail/retry，也没有把排队当可检索。|
|响应 whitelist/schema/日期|实际 router+LocalHTTP 投影移除 raw/DSN/lease_token 等额外字段，公开 Provenance required 集合与返回键一致；aware datetime 输出 UTC Z。naive datetime、上游误给日期字符串、带换行 digest、bool raw_size、超页数和带换行 parser_version 静态 500，无值泄漏。index.inputs 递归 whitelist 亦由作者测试实际复跑。|

## 明确的响应 URI 可信边界（非新增已证实漏洞）

`source_routes.py:216-217` 的 original_uri / resolved_uri 仅为有长度限制的 str，不在 HTTP 响应层重做 scheme、userinfo、控制字符或 upload:source_id 对应检查。独立合成仓储回执分别返回 javascript:、file:、带 userinfo 的 HTTPS、另一 source 的 upload URI、末尾换行 HTTPS，实际 HTTP 都是 200。原始记录 `response-uri-boundary.json`。

正常写入路径的 SourceRepository.store_result 对 upload URI 精确比对，对 URL 调用 canonical 校验并要求匹配提交目标、allowlist、已准入请求；因此本次**没有证明上述坏 URI 能经公开来源输入写入并读出**，不将纯坏仓储回执等同外部可利用问题，也不要求主据此返工。HTTP whitelist 保护的是字段集合，不是全部字段语义；若将来要把仓储损坏/替代适配器也作为 HTTP 不可信输入，应补 URI 响应校验。未读 UI，不能对最终链接渲染安全作结论。

## 不覆盖的结论与清理

- 没有复跑真实 BGE/source_smoke；主的 3 来源检索与 2 次 PG 重启是主自己的证据。本次 pipeline8 使用真实 PG/实际解析和 Worker CLI，其中索引向量为合成，不声称模型质量通过。
- 没有实际 provider/外网抓取、SSRF 全套复审、PG 内部事务证明、自然到期发布专用故障注入、BOM 专用反例或监督器资源/杀进程全套复审。由既定独立负责人覆盖。
- HTTP 主入口的 access_log=False / proxy_headers=False 为静态接线审阅；独立 socket 服务同样关闭 access log，但不是部署代理拓扑测试。
- 客户端断开不意味着撤销已提交任务；只有显式 cancel 改任务状态。采集 succeeded 且 index_queued 不等于可检索。
- 三轮成功与全部失败尝试均清理自建 PG 目录；实际 Uvicorn 线程在 finally should_exit/join，全部退出。`pg-stop.log` 为退出成功证据。未保留运行中的自有 PG、socket 服务或任务。pytest 临时目录已清理，仅保留探针源码、日志、hash 和报告。

主可依据本报告收取 HTTP/Worker 限定范围复核结果；整票是否完成仍由主结合持久层、进程监督、UI 和最终 smoke 决定。
