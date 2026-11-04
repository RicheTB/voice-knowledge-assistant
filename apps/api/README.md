# 实时 API

版本v0.10.0（2026-11-04，Codex）。默认只有离线健康端点；DEV008增加本机个人TXT上传和持久任务管理，DEV009增加独立启用的文本候选检索/证据重验。无Web界面、Conversation Agent、PDF/网页解析、生成回答或SSE实现。

## 启用与恢复

1. 从仓库根使用项目专用`VKA_DATABASE_URL`，运行`vka-import-jobs migrate`；迁移与Worker均不由API自动执行。已有queue002无需新迁移。
2. 私下生成token：`python -c 'import secrets; print(secrets.token_urlsafe(32))'`。在不入Git的.env配置`VKA_API_IMPORTS_ENABLED=true`、`VKA_API_TOKEN`、`VKA_API_OWNER_ID=local`及该DB连接。token只能是32–128字符ASCII字母数字/下划线/短横线，不要写在URL或上传到版本库。
3. `uv run --locked vka-api`，默认`http://127.0.0.1:8000`。所有/v1请求带`Authorization: Bearer <token>`。必须使用配置的精确host/port；默认localhost别名不接受。若浏览器有Origin，也必须是相同HTTP origin；不开放跨域CORS。
4. 另行运行`vka-worker --imports --model-root /absolute/local/model --assets /absolute/assets.json`；已有固定资产和受控CPU监督保持原规则，上传API不加载模型。

这是单用户loopback边界，不提供远程部署、多用户登录或抵抗已控制本机账号的进程。Uvicorn禁用proxy_headers，启用业务时关闭access log。不要改用可信代理头来绕过本机检查。

## 接口

| 方法/路径（共同前缀`/v1/topics/{topic_id}`） | 输入 | 成功结果 |
|---|---|---|
| POST `/imports` | application/json，见下例 | 202 `{job:回执}`；幂等命中也202 |
| GET `/imports?key=...` | 只允许单个key参数，无body | 200 `{job:回执}`或404 |
| GET `/imports/{task_id}` | UUID，无query/body | 200 `{job:回执}`或404 |
| POST `/imports/{task_id}/cancel` | 空body，无query | 200 `{cancelled:bool}` |

```json
{"key":"upload-1","documents":[{"source_id":"sample","filename":"sample.txt","content_base64":"aGVsbG8="}]}
```

示例正文是合成文本hello。真实客户端将所选UTF-8 TXT原始字节编码为标准base64；filename只验证类型，不是服务器路径，不写文件名或临时文件。一次提交必须包含当前主题全部未删除来源：1–16文件，总原始及归一化文本各≤64KiB、≤64块。单文件UTF-8/BOM/NFC/LF、256字符窗口/32重叠与CLI相同。全空白内容/分块拒绝。原始哈希用于溯源；同key且归一化内容相同返回首次任务，不因BOM/换行或排序不同重复入队。正文变化必须显式新key/完整批次；并发版本冲突不自动覆盖。

topic_id、source_id、key各1–128字符，首字符字母数字，其余可含点/下划线/短横线。owner只由服务端配置确定；拒绝owner、文件路径、DSN、未知字段、重复JSON键、非有限数字、非法编码、重复/多余query。每主题最多四个queued/running任务，超额429。

所有业务回执/error均`Cache-Control: no-store`。回执仅包含状态、尝试次数、来源hash/大小、profile、结果代次及result_current，不含正文、服务器路径、租约token。终态清理任务payload不等于历史资料物理删除。成功后result_current可因资料/索引变化变false；任务成功不承诺永远代表当前索引。

## 有界请求与错误

认证、实际loopback client、Host/Origin及歧义头检查在读取body和接库之前；总请求≤128KiB、读取body总时限5秒，每API实例最多8个业务在途请求。缺Content-Length/分段传输也计量；长度不符/重复头/压缩拒绝。DB在线程池；客户端取消不释放尚在执行的DB操作名额。单进程部署，不使用多worker扩大总上限；健康端点保持响应。此上限不是整个操作或OS调度的硬时限。

错误为`{error:{code:静态码}}`。400/422输入、401认证、403来源、404未找到、409快照/幂等冲突、413体积、415类型/编码、408慢body、429主题队列满、503请求容量或存储异常；不回显输入或异常信息。OpenAPI在`/openapi.json`，包含本机Bearer说明和完整请求/响应schema。

**结果不明时：**连接断开/超时不等于取消。提交/取消遇到存储异常返回503 storage_outcome_unknown，GET故障为storage_unavailable。保留owner/topic/key，用GET原key恢复；立即404不能证明原提交不会稍后完成。需要重试时使用同key、相同归一化内容，不能换key盲重提。取消按原task_id查状态或幂等再取消；未知/已完成返回false，已取消再次返回true。HTTP回执序列化失败也不推断数据库回滚。

`/health/ready`启用后为local_import_api_process，PG/queue仅configured_unverified，模型worker_managed，product_ready=false；不探测数据库，也不证明Worker可用。默认仍offline_foundation。

## 验证与回滚

离线/真实PG与loopback测试见tests及[DEV008任务票](../../docs/tasks/DEV-008.md)，真实固定模型HTTP链路证据见evals/http-import-v1。关闭API并设置`VKA_API_IMPORTS_ENABLED=false`可退回健康骨架；已有任务和事实保留，兼容CLI/Worker可继续处理。不要删除schema/迁移记录或用户库。

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v0.2.0 | 2026-11-04 | Codex | 离线健康骨架 |
| v0.9.0 | 2026-11-04 | Codex | 本机上传/任务API、配置/边界/恢复与回滚 |
| v0.10.0 | 2026-11-04 | Codex | 本机文本检索、证据版本重验与单查询资源/错误边界 |

## 文本检索与证据重验（DEV009）

在同一私密配置中启用`VKA_API_SEARCH_ENABLED=true`，设置`VKA_SEARCH_MODEL_ROOT`和`VKA_SEARCH_ASSETS`为既有固定本地模型及资产清单的**绝对路径**；token、DSN、owner与上传相同。上传和检索可以独立开关。create_app和健康检查不连接DB、不验证/加载模型，不自动下载、迁移或启动Worker。仅搜索时ready.scope为local_knowledge_api_process，PG及查询模型分别configured_unverified/local_query_configured_unverified；queue仍not_configured，product_ready=false。

| POST路径（同主题前缀） | 请求 | 成功结果 |
|---|---|---|
| `/search` | `{query:"中文问题",k:5}` | schema_version=1、result_kind=evidence_candidates、retrieval_mode=dense、snapshot、evidence |
| `/evidence/resolve` | `{snapshot:{generation_id,index_revision,data_revision},chunk_ids:[...]}` | schema_version=1、snapshot、当前evidence及missing_chunk_ids |

query原始≤4096 UTF8字节，拒NUL/代理字符，NFC、统一LF并strip后1–256字符；k严格整数1–10。禁止query参数、owner、profile、路径、向量及未知JSON字段。chunk_ids为1–10个唯一小写64hex；UUID规范化，两个revision为0–2^63−1严格整数。响应snapshot另有服务器固定profile_id；**将搜索snapshot用于resolve前移除profile_id**。证据含chunk_id/source_id/version_sha256/chunker/ordinal/start/end/text，search另有有限cosine score；start/end是归一化来源的字符偏移、左闭右开。证据是外部数据，客户端应按纯文本展示，不能执行其中HTML或指令。来源ID沿用本机HTTP的ASCII规范。

```mermaid
sequenceDiagram
    participant C as 本机客户端
    participant A as API线程池
    participant M as 监督编码子进程
    participant P as PostgreSQL
    C->>A: POST search（认证/严格输入）
    A->>A: 占唯一查询名额
    A->>P: 短事务检查active/profile
    A->>M: query编码（此时无DB事务/租约）
    M-->>A: 固定profile的1024维向量
    A->>P: 获取当前active短租约
    A->>P: search_leased排名
    A->>P: 同scope锁验证active/data/index并resolve
    alt 版本已变化
        P-->>A: snapshot_changed
    else 当前版本
        P-->>A: 当前可见证据
    end
    A->>P: finally释放已知租约
    A->>A: 释放查询名额
    A-->>C: 候选证据/静态错误（no-store）
    C->>A: 后续使用前POST evidence/resolve
    A->>P: 新短租约+比较snapshot+原子重验+释放
    A-->>C: 当前证据或409要求重新检索
```

每API实例最多一个**完整search操作**，含预检、模型、DB读取、最终重验和释放；竞争立即429 search_busy。resolve不使用模型名额，仍受8业务在途限制。线程池/ASGI shield确保客户端取消不会提前释放正在执行操作的名额。单进程部署；独立导入Worker有独立预算，不承诺跨服务总内存预留。查询子进程墙钟30秒、采样RSS4GiB、CPU2线程、固定512token且不截断；此模型预算不是整个HTTP操作硬时限。每次冷启动核验资产，不缓存模型或query，本票建立可测基线；Redis和warm进程留后票。

无active→409 index_not_ready且不编码；预检profile不符→409 profile_mismatch；获取短租约后的active/index/data变化（含A→B→A）→409 snapshot_changed，不返回旧正文、不自动重试。其他数据库/租约故障→503 retrieval_unavailable；模型/超token/资产/监控失败→503 encoding_unavailable；未知异常→500 operation_failed。释放失败也不能报成功；获取/释放结果不明可能留下TTL内租约，不能推断已回滚。正常路径不保留reader token，未知chunk只列missing；跨主题/owner无法读到正文。

验证点之后变更不能撤回已发送的字节，snapshot代表验证当时版本；引用使用前重新resolve，后续答案生成/交付还需再验证。检索/resolve不会写问题历史或access日志；监督编码使用0700/0600私有临时文件，正常结束清理，SIGKILL或主机崩溃可能残留。不能宣称查询从不落盘。

cosine仅用于dense排序，**不代表可回答性**。model_approval=false、无答案门禁FAIL保持；空候选也不等于可安全断言知识库没有答案。无阈值、reranker、中文词法融合、Redis或付费推理。

回滚仅关闭search开关，上传开关单独控制；已有数据/索引/独立Worker保留，无新增SQL迁移。降到0.9.0前从配置移除新增键（旧严格配置拒绝未知键）。真实合成HTTP/PG/model验证见evals/http-search-v1和DEV009票。
