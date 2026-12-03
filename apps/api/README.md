# 实时 API

版本v0.38.0（2026-11-20，Codex）。默认只有离线健康端点；显式开关启用TXT导入、检索/Redis、同源Web及DEV013授权对话/持久SSE。DEV014来源已发布，DEV019增加指定来源的问题补采；准确验收状态读任务票。

聊天结果支持 `conflicting_evidence`，对应 `possible_conflict` 分类。DEV046在Draft PR #42增加`partially_answered`和仅在该状态出现的缺证子问题列表；服务端将缺证项绑定到锁定原问题并要求有效assessment、完整引用和当前snapshot。旧根迁移将SQL006行/目录审计与003聊天schema升级拆开：`migrate-sql006`后必须显式运行receipt绑定的`migrate-chat`，激活报告需绑定并重新核对chat ledger、触发器函数和数据保全证明。普通0.38本机根另提供`migrate-chat-local`：先inspect，再用root路径和baseline ledger hash确认；执行前要求服务停止、无额外PG客户端，并持久化迁移前数据摘要。当前包版本仍为0.38.0，DEV046未合并发布。合成契约验证不代表真实模型部分回答质量通过。完整契约和迁移回退要求见[问答核心](../../docs/chat-core.md)及[DEV046任务票](../../docs/tasks/DEV-046.md)。

读取 `GET /v1/topics/{topic_id}/responses/{response_id}/supplement-plan` 可预览分歧回答的两项核对建议，或逐字恢复部分回答中的缺答子问题。接口返回当前答复和建议列表，沿用快照与授权检查；选择后只进入用户可编辑的手动补采草稿。[请求及错误码](../../docs/automatic-research.md#从分歧答复定向核对)

## 当前候选原文的关系视图

启用检索后，`POST /v1/topics/{topic_id}/evidence/relations` 复用 resolve 请求体及本机鉴权。请求传检索得到的 snapshot（generation_id、index_revision、data_revision）与 1–10 个候选 chunk_ids。响应包含当前 topic_id、完整 snapshot、有向 edges、引用边下标的两跳 paths 和 truncated 标记。每条边保留 quote、chunk_id、source_id、version_sha256、源文本的 Unicode 码点区间。证据缺失或索引变化返回409，主题清除返回410。

来源正文写入完整的 `【关系：主体｜谓词｜客体】` 后，两个声明可通过相同实体名连接。仅在当前候选内投影，最多16条边、12条两跳路径。重叠片段中的相同声明按来源版本及字符区间去重。选用时仍可核对原始证据。[DEV036](../../docs/tasks/DEV-036.md)

## 按实体查看主题关系

`POST /v1/topics/{topic_id}/relations/explore` 接收 `{"entity":"合成城市","direction":"incoming"}`。可用方向为 `incoming` 和 `outgoing`。输入名称精确匹配，去除首尾空白后最多64码点，拒绝标注分隔符及控制字符。服务从当前 owner、主题和活动索引代次的持久关系事实读取边，并在同一作用域锁内复核来源版本仍为当前且未删除。该查询不扫描全文片段，也不受旧的64片段扫描上限限制；仅输出最多16条边和12条路径。当前代次的关系事实未就绪返回409 `relation_index_not_ready`，代次变化返回409，已清除主题返回410。

结果含实体、方向、快照、最多16条边和12条两跳路径，以及这些边实际引用的证据。先选直接边，再选其相邻边。入向路径依然按声明方向排列，最后一条边指向所查实体。输出截断由 `truncated` 标记。持久仓储及来源版本过滤见[DEV041](../../docs/tasks/DEV-041.md)；实体关系面板沿用DEV037契约。

## 主题知识提案审核（DEV055）

现有关系事实不会自动成为长期记忆或答案上下文。用户可在Web“知识审核”面板显式调用以下接口，把**当前有效索引代次**中的显式关系标记复制到独立审核队列：

|方法/路径|作用|
|---|---|
|`POST /v1/topics/{topic_id}/knowledge-proposals/import`|显式导入当前代次已发布的关系事实；无body，精确重复导入幂等|
|`GET /v1/topics/{topic_id}/knowledge-proposals`|读取提案、来源原文、版本/字符位置、有效时段、当前证据状态及潜在冲突|
|`POST /v1/topics/{topic_id}/knowledge-proposals/{proposal_id}/review`|携带`expected_version`与`accepted`/`rejected`决定；可同时设置`valid_from`/`valid_until`|

候选只来自`【关系：主体｜谓词｜客体】`的既有结构化事实，不运行模型或重扫资料。同一generation中的source version/offset重复导入幂等；活动代次变化后旧候选标为失效，用户再次显式导入才为新代次创建新候选。审核使用CAS；完全相同的已完成请求可幂等读回。冲突只提示同主体/谓词、不同客体且时间可能重叠的提案，不自动仲裁。未知时间边界按可能重叠显示。

提案与profile/topic memory、对话提示、自动回答依据保持分离。每主题最多保留500条提案历史；到达上限后拒绝新候选导入，已有列表和审核仍可用，清除主题会移除该历史。主题隐私预览会计入提案，purge在同一事务删除提案与证据关联，不触及profile memory或其他主题。新表由`004_knowledge_proposals.sql`显式追加迁移；API启动不迁移数据库。

## 启用与恢复

1. 从仓库根使用项目专用`VKA_DATABASE_URL`，停止旧API/Worker后运行`vka-import-jobs migrate`；迁移与Worker均不由API自动执行。DEV014需要新增queue003及vka_source结构，不能与只认识queue002的旧进程混跑。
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

示例正文是合成文本hello。真实客户端将所选UTF-8 TXT/Markdown原始字节编码为标准base64；filename仅验证 `.txt`、`.md` 或 `.markdown` 类型，不是服务器路径，不写文件名或临时文件。一次提交必须包含当前主题全部未删除来源：1–16文件，总原始及归一化文本各≤64KiB、≤64块。单文件UTF-8/BOM/NFC/LF、256字符窗口/32重叠与CLI相同。全空白内容/分块拒绝。原始哈希用于溯源；同key且归一化内容相同返回首次任务，不因BOM/换行或排序不同重复入队。正文变化必须显式新key/完整批次；并发版本冲突不自动覆盖。

DEV-080起，网页完整批次入口也接受Markdown basename。Obsidian目录选择由客户端筛选 `.md` / `.markdown`；无论选择vault根目录还是直接选中 `.obsidian` / `.trash`，对应内容均排除。服务端不接收路径，文件名拒绝路径分隔符和C0/C1控制字符；导入任务仍按source_id和完整快照语义处理。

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
| v0.11.0 | 2026-11-04 | Codex | 混合检索、候选缓存、旧代升级、故障回源及专用Redis配置 |
| v0.12.0 | 2026-11-04 | Codex | 同源Web静态壳、主题目录/来源/任务列表，内存凭据和完整批次交互 |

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

cosine仅用于dense排序，**不代表可回答性**。model_approval=false、无答案门禁FAIL保持；空候选也不等于可安全断言知识库没有答案。无阈值、reranker或付费推理；混合/Redis增量见下节。

回滚仅关闭search开关，上传开关单独控制；已有数据/索引/独立Worker保留，无新增SQL迁移。降到0.9.0前从配置移除新增键（旧严格配置拒绝未知键）。真实合成HTTP/PG/model验证见evals/http-search-v1和DEV009票。

## 混合检索与候选缓存（DEV010）

**hybrid仅实验，质量未放行；默认保持dense。** 固定合成题集混合Recall@5/10=.933333，低于dense的1.0，q10漏召回；两无答案仍FAIL，不能把分数当置信度。

本节覆盖DEV009图中的排名/缓存步骤；query和请求JSON不变，模式由服务器配置，响应`retrieval_mode`为`dense`或`hybrid`。dense score是cosine；hybrid是RRF排序分数，均非答案概率。固定jieba0.42.1词典hash、search模式/HMM关闭、不删除否定词；词项安全编码后用PG `simple` FTS / `ts_rank`（normalization32）召回50条，与dense50等权RRF60融合后取k。不是BM25；分词位置不替代原始字符引用位置。策略详见任务票。

升级先停止旧API/Worker，执行`vka-import-jobs migrate`（增加vector003），安装新版本后再启动。003仅增加代次的可空词法profile，新代才建立tsvector/GIN；旧代不会被偷偷回填。默认`VKA_SEARCH_RETRIEVAL_MODE=dense`兼容旧代。要开启hybrid，先以**新幂等键**重新提交完整主题资料并等待新代激活，再设置`VKA_SEARCH_RETRIEVAL_MODE=hybrid`。旧代或不匹配词法profile返回409 `lexical_index_not_ready`；本机分词资产错误503 `lexical_unavailable`，不自动退回另一模式。旧key重试只恢复原回执。

```mermaid
sequenceDiagram
    participant C as 本机客户端
    participant A as API查询操作
    participant P as PostgreSQL
    participant R as 专用Redis
    participant M as 本地编码子进程
    C->>A: 认证后的search
    A->>P: active/profile/词法能力及版本预检
    A->>R: HMAC上下文键GETRANGE（可选）
    alt 有效缓存命中
        R-->>A: 仅候选ID和分数
        A->>P: 获取当前租约并比较缓存快照
    else 未命中、策略不合规或Redis故障
        A->>A: 分词（hybrid；无DB租约）
        A->>M: 有界编码（无DB租约）
        A->>P: 当前租约、dense50与FTS50
        A->>A: RRF60融合（hybrid）
    end
    A->>P: 同scope锁重验active/data/index、resolve正文
    A->>P: finally释放租约
    opt miss且检索、释放均成功
        A->>R: 实际快照键SET EX；故障忽略
    end
    A-->>C: 当前证据或静态错误
```

Redis默认关闭。专用实例必须满足：当前用户0700直接父目录、0600 Unix socket、无TCP、`appendonly no`、`save ""`、`allkeys-lru`、0<maxmemory≤配置上限；检查只读，每次get/put执行。不要连接其他软件的Redis。以下在单独前台终端启动已有redis-server，目录须由本项目新建且保持私有：

```sh
umask 077
VKA_REDIS_DIR=$(mktemp -d /private/tmp/vka-redis-local.XXXXXX)
chmod 700 "$VKA_REDIS_DIR"
printf '%s\n' "$VKA_REDIS_DIR/redis.sock"
redis-server --port 0 --unixsocket "$VKA_REDIS_DIR/redis.sock" --unixsocketperm 600 \
  --save '' --appendonly no --maxmemory 64mb --maxmemory-policy allkeys-lru
```

将打印的绝对socket路径填写私密配置`VKA_SEARCH_CACHE_SOCKET`，设置`VKA_SEARCH_CACHE_ENABLED=true`。TTL默认300秒（1..3600），单次socket读/连接超时.2秒（.05..1），应用允许的Redis maxmemory上限64MiB（1..256MiB）。Redis maxmemory是缓存驱逐限制，不是进程RSS硬上限；单次请求可能含多个有界socket操作。pool最多2、零重试、GETRANGE最多16KiB+1。策略不合规或Redis不可用均回源，不修改Redis配置、不切换到TCP/外部缓存。Ctrl-C停止该前台实例；新建目录可在确认进程退出后移除。重启必须使用仍为0700的同一目录/同一socket配置，缓存丢失后正常回源。

缓存最多10个ID和分数，带HMAC及过期时间，不存问题明文、正文、向量或答案。键绑定owner/topic、query/k、模型/词法/融合策略、generation/index/data及本机token身份。命中跳过编码，但每次都从PG重验并取当前正文；PG失败仍503，绝不能靠缓存回答。删除/更新/切代使旧键不可用，竞争变化409；旧候选可能留至TTL/驱逐，但不再交付旧正文。这不是多用户ACL或物理删除证明。空候选同样重验并可缓存；query历史仍不持久化。

回滚设置dense并关闭cache；已有资料/新列和旧代保留，不DROP。降至旧包前移除新增配置、停旧Worker，不能混版本写入。测试用自有临时服务与合成题集，见`docs/tasks/DEV-010.md`和`evals/hybrid-cache-v1/`。正式问答、拒答质量、Web和真实主题验收仍后续。

实现依据：[jieba官方说明](https://github.com/fxsjy/jieba)、[PG17全文检索](https://www.postgresql.org/docs/17/textsearch-controls.html)、[redis-py连接](https://redis.readthedocs.io/en/stable/connections.html)、[Redis驱逐策略](https://redis.io/docs/latest/develop/reference/eviction/)。

## 本机Web工作区（DEV011）

公共壳和业务路由分派前统一拒绝解码路径中的C0/DEL控制字符，返回400 invalid_path，避免换行路由别名绕过边界；普通不合规topic_id仍是422 invalid_identifier。`/app`根处理器不接收asset查询参数。

先按既有说明配置专用PG、强token和固定本地模型，停止旧API/Worker后显式运行`vka-import-jobs migrate`，追加vector004主题名称表；不会自动迁移或建用户业务库。前端需先构建（精确Node见apps/client/.node-version）：

```sh
cd apps/client
npm ci
npm run build
# 回仓库根目录，配置既有VKA_DATABASE_URL/VKA_API_TOKEN及search模型路径
cd ../..
VKA_API_IMPORTS_ENABLED=true VKA_API_SEARCH_ENABLED=true \
  VKA_API_WORKSPACE_ENABLED=true VKA_WEB_DIST=/absolute/voice-knowledge-assistant/apps/client/dist \
  uv run --locked --group embedding vka-api
```

在同一监听地址打开`http://127.0.0.1:8000/app/`。静态壳可读取，业务接口仍需输入Bearer；凭据只驻留页面内存，刷新重新输入。CSP仅同源脚本/样式，无远程字体/分析；不放宽Host/Origin/loopback，不通过URL或浏览器存储保存token。构建产物不随Python wheel分发，独立安装时仍须提供可信本地dist；缺少文件503 workspace_build_unavailable。npm开发服务器仅用于前端开发，业务验收使用同源构建，不配置跨域代理。

|接口|行为与限制|
|---|---|
|GET /v1/topics|服务端owner；按topic_id字节序每页50，唯一可选after游标；返回topics和next_after，包含旧scope及待导入主题|
|POST /v1/topics|必填topic_id/name，可选首次采集策略（DEV048，见下文）；名称NFC去首尾空白1–80字、无控制字符；旧主题首次命名返回200；已有名称时，同名重放返回200，异名返回409 topic_conflict|
|GET /v1/topics/{topic_id}/sources|最多50当前未删来源，仅source_id/version_sha256/char_count及has_more，无正文|
|GET /v1/topics/{topic_id}/jobs|最近20任务回执及has_more，不读payload/租约字段；无query，未知主题404|

创建主题时，省略 `collection_mode` 或传 `local_only` 表示仅用已有资料，此时必须省略 `allowed_hosts` 和 `ttl_seconds`。渐进采集请求示例为 `{"topic_id":"demo","name":"示例","collection_mode":"progressive","allowed_hosts":["docs.example.org"],"ttl_seconds":600,"consent":true}`。授权需要 1–20 个精确主机，按现有来源规则规范化后必须唯一，有效期为 1–86400 整秒，用户须明确同意。来源 API 关闭时，有效的渐进创建请求返回 404 `not_found`，不会写入主题或授权。参数无效返回 422。新主题、名称和策略在同一事务保存，采集任务数为零。同 ID 同名重放只返回主题，确认当前授权请读取 `GET /v1/topics/{topic_id}/collection-policy`。已存在的旧主题也使用独立策略接口变更授权。

目录只负责元数据，主题创建不触碰data/index revision。旧主题在首次命名前以 ID 作为显示名称，通过创建接口可保存第一个名称。POST响应丢失不能断言没创建；目录刷新或同ID同名查询恢复，不能自动换ID重试。旧资料库超过16来源时不能通过这个有界上传入口全量更新；页面提示边界，不截断提交。

TXT / Markdown导入仍须一次携带主题全部当前未删来源，最多16文件/64KiB/64块。上传文件名只用于校验，资料身份是source_id；Obsidian文件夹选择在本机按vault相对路径派生稳定ID，提交仅含basename、ID和文件字节，不含绝对路径。更新同一文件时保持该ID，漏选不能当删除。页面显示批次内容、现有ID和提交key。结果未知保留key，仅显式GET恢复；404也不证明原请求已取消。queued状态不证明Worker健康，需另起既有`vka-worker --imports`；浏览器关闭/断网不取消任务。任务历史从PG恢复，当前界面只列最近20项，较旧任务可按原key读取。任务完成/取消保持既有fencing规则。

搜索只展示候选证据，不生成答案或宣称可回答。选用证据时再次resolve当前快照；409或missing清除过期内容并要求重新搜索。切主题/退出丢弃迟到响应；客户端Abort不等于停止服务端编码。模型无答案与hybrid质量限制沿用DEV010。

回滚关闭workspace并移除新配置，保留004表与既有事实；原API/CLI仍可使用，不DROP或自动清库。若卸载新包，应同步清除旧包不认识的环境键。


## 授权文本对话（DEV013 / v0.14.0）

新增路由、严格请求/公开响应在chat_routes.py与chat_models.py；仍沿用所有/v1的loopback/Host/Origin/Bearer、128KiB/5秒请求边界与8请求容量。默认关闭、配置与显式迁移见[授权对话说明](../../docs/authorized-chat.md)，完整路径表见[DEV013任务](../../docs/tasks/DEV-013.md)。Key不下发、不做供应商健康探测；缺模型仅限制生成，历史/显式记忆可用。SSE最长30秒、仅已持久文本，不承担音频或模型逐token推理。运行中页面隐藏/退出不等于服务端取消。所有模型调用必须经AuthorizedChatService及AuthorizedChatRepository，禁止公开直接使用未接账本的GroundedChatService。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.14.0|2026-11-05|Codex|增加授权聊天/会话/记忆/费用核账与持久SSE；精确验收见DEV013任务票|


## 有界来源采集（DEV014 / v0.15.0）

先停旧API/Worker，以项目专用DSN显式运行`vka-import-jobs migrate`（包含queue003来源迁移）。设置`VKA_API_IMPORTS_ENABLED=true`、`VKA_API_SOURCES_ENABLED=true`；页面还需workspace/search及可信已构建web_dist。新开关默认false，不自动迁移、联网或调用模型。既有TXT完整快照入口继续保留。

|接口（前缀/v1/topics/{topic_id}）|请求与结果|
|---|---|
|GET /collection-policy|返回已保存策略。渐进创建的新主题首次读取即返回 progressive，network_authorized 反映授权是否仍有效。仅在缺少策略行时初始化 local_only，network_authorized=false。search_provider=not_configured|
|POST /collection-policy|严格JSON mode、allowed_hosts、ttl_seconds；progressive需1–20精确IDNA主机和1–86400秒；local_only只能[]/0。每次修改增加revision并使旧Run失效|
|POST /source-uploads/{source_id}/{key}|原始二进制body，四种媒体text/plain、text/markdown、text/html、application/pdf；不接受query/filename/base64。202返回job|
|POST /collections|JSON key及sources数组，每项source_id/url，1–5不重复来源；只允许用户明确给定HTTPS，202返回job；无搜索服务自动补采|
|GET /collections/by-key/{key}|原幂等key恢复同一任务，404不证明未知提交从未成功|
|GET /collections/{task_id}|公开采集与子索引回执，无正文、token或DSN|
|POST /collections/{task_id}/cancel|空body，级联取消仍未完成的索引；取消结果未知时用GET确认，不自动重发|
|GET /sources/{source_id}/provenance?version_sha256=HASH|当前未删版本且对应索引成功时返回原文hash、字节数、原始/最终URI、媒体、抓取时间、解析器、页数；不返回原文blob|

二进制上传是精确POST路由的唯一大正文例外：20MiB、30秒、最多一个上传在途；鉴权/Host/Origin/重复头检查均先于body。其他JSON继续128KiB/5秒，所有请求共享8槽；客户端断连不释放尚在执行的同步DB任务占槽，也不取消已持久任务。错路径、关闭开关或其他方法没有大正文例外。

采集Run上限5来源、20次实际HTTP准入、600秒、串行执行；首版零自动网络重试。每次HTTP/TLS连接前先提交PG授权/计数，已准入但结果未知也保守计数；DNS可在ACK前验证允许host，由独立监督器限时。只取公开HTTPS443、精确host，逐跳验证全DNS地址并固定IP+原host TLS；拒绝私网/IP字面量/显式端口/登录cookie/代理/压缩响应。每URL抓取与每份解析最多60秒、512MiB采样RSS；这不是解析库本身的安全沙箱或分配时硬内存限制。

原文PG不可变hash存储，单件20MiB/单主题累计200MiB；不自动删除以腾空间。PDF最多200页，不OCR/附件/脚本；提取文本不得静默截断。合并主题完整索引仍限16来源/64KiB/64块，超限整批失败，不误报部分成功。原文hash和索引规范化正文hash分别保存。

启动两个独立Worker：`vka-worker --sources`下载/解析并准备持久索引任务，`vka-worker --imports --model-root /absolute/model --assets /absolute/assets.json`计算/发布。采集succeeded+index_queued只是排队；phase complete且index.result_current=true才可检索。任务original key在请求前显示，未知结果、取消未知、切主题和刷新恢复必须使用原key；不要换key重发。来源政策失效/撤权、删除、版本变化或截止超时拒绝迟到索引发布。完整过期/cancelled/lease_expired状态均可读取。

退出页面只清会话内凭据并停止页面轮询，后台任务是否取消以PG回执为准。逻辑删除只停止当前引用，原文及数据库历史/备份物理擦除未承诺；容量与备份运维在DEV015完成。

回滚：先停sources/imports Worker与API，关闭sources开关并移除旧包不认识的环境键，再降级程序；保留新增表/原文/任务，不DROP。source_collect不可交给旧noop worker；不要混版本写入。任务证据读docs/tasks/DEV-014.md，真实供应商质量未获批准。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.15.0|2026-11-05|Codex及DEV014作者|补来源政策/URL/原始上传/回执/溯源、限额与分阶段状态、运行及无损回滚|


## 指定来源问题补采（DEV019）

启用现有sources开关即可注册POST `/v1/topics/{topic}/supplements`，不自动选择搜索供应商。请求示例仅为合成契约，真实运行仍须先授权精确主机：

```json
{"key":"gap-001","question":"青岚资料室周六几点开放？","gap_kind":"missing_evidence","urls":["https://example.org/hours"],"request_limit":3,"run_seconds":90}
```

question为trim后1–2000字符/8192UTF8字节、不含控制字符，保存在本机，不进入URL。gap_kind支持missing_evidence/stale_evidence/conflicting_evidence，是用户声明的缺口类型，不是系统质量判定。1–5个不同canonical HTTPS URL，生成稳定`web-<sha256>`来源ID；只去除相同URL重复提交，不合并不同URL同文身份。request_limit必填1–20且不少于URL数量，含重定向；run_seconds必填30–600，包括排队、下载、解析和子索引。现有collection-policy仍逐请求核对host/TTL/版本，不因提交问题而扩大权限。

回执仍`{job: ...}`，仅补采增加`supplement:{question,gap_kind,request_limit,run_seconds}`。GET collections/by-key、GET collections/{id}与POST collections/{id}/cancel保持原恢复和取消路径，不自动换key或重试。相同规范URL的当前规范化文字版本全未变化时，`state=succeeded,phase=no_new_information,index=null`，不增加generation；这仅表示本轮无文字版本变化，不证明已能回答。之后事实/索引版本改变，历史phase变为index_stale。部分变化正常准备完整主题索引，只有complete且result_current为true才表示当前可检索。

本切片一次请求只有一轮固定目标采集，不自动发现网址、扩大主题、调用Planner或重新发送收费问题；网页完成后由用户回到对话重新询问。没有新增模型/搜索调用，request_limit是抓取额度，不是完整研究费用授权。开发验证用显式注入的模拟抓取，产品默认无mock供应商。

升级：停API/source/import Worker，使用0.17.0显式`vka-import-jobs migrate`，追加queue004；旧迁移不改写。旧版迁移器拒绝未知004且旧回执读者不能理解新phase，回退须关闭来源/保留兼容读者或前向修复，不能删004、任务、字段或原文冒充兼容。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.17.0|2026-11-05|Codex|补采接口、问题/限额/精确来源停止、共享恢复和004升级回退边界|

## 资料与会话移除（DEV021）

沿用workspace开关、固定owner、loopback/token/Host/Origin/body限额。POST `/v1/topics/{topic}/sources/{source}/remove`只接受`{"expected_version_sha256":"64位小写hex"}`；未知来源404、版本变化409。GET同路径结尾`/removal?version_sha256={原版本}`只读核对，拒绝额外/重复参数、body和末尾换行摘要。200响应字段为source_id、version_sha256、removed、retention（audit_retained）、index_state和index（原ImportJobReceipt或null）。

index_state：未移除unchanged；有剩余资料rebuilding→ready，失败/取消分别failed/cancelled，之后快照改变stale；全部移除empty（可以含较早重建任务回执）；超过16来源/64KiB/64块或内部候选键被历史普通导入占用则rebuild_required，移除仍成功。需要显式整理剩余完整快照再提交，重复移除不创建第二任务。原件/历史版本/旧代向量/备份保留，后续隐私清除不得据此宣称已完成。

SQL005的source_removals将owner/topic/source/version绑定本操作实际创建的task_id，恢复不通过可被用户占用的key猜测任务。scope锁中墓碑、过时工作取消/outbox、映射、可用重建同事务；SQL错误返回未知结果并只读恢复。旧版本任务不能重新发布被移除来源。显式记忆不被自动擦除；旧对话事实上下文和摘录通过snapshot失效。

会话入口复用POST `/v1/topics/{topic}/conversations/{id}/delete`空对象，GET原history核对404。软删除取消在途响应并更新context revision，可能已经收费；历史、审计与备份不物理擦除。网页在操作开始卸载旧回答/流，成功或已不可访问时移除该会话恢复key。恢复ID仅在当前页面连接内存，整页刷新前自行保存；不自动重发POST或换来源版本。

升级必须先停API和全部Worker，用0.19.0执行`vka-import-jobs migrate --output <新的绝对JSON路径>`（显式配置目标库）。新增queue005，既有迁移和行不改写。旧0.18迁移器拒绝未知005；回退只能保留兼容0.19迁移读取/关闭workspace入口并前向修复，或仅回退前端。不删除005、映射、墓碑或来源来伪造兼容；旧备份恢复必须核对恢复点后的删除，尚未完成的隐私恢复流程见连续计划。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.19.0|2026-11-05|Codex|六字段移除/只读恢复、会话入口、来源失效及SQL005升级回退|

## 主题隐私清除（DEV022）

workspace开关增加privacy-preview、privacy-purge（POST/原key GET）、privacy-manifest四入口，固定owner与本机门禁。精确字段、保留范围、确认/409/未知结果行为、vka-privacy CLI及vector005迁移统一见[隐私操作契约](../../docs/topic-privacy.md)，不自动迁移、解除hold或外发。封存主题检索返回410 topic_purged；费用查阅和明确核账保留。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.20.0|2026-11-06|Codex|增加主题清除/回执/清单入口，链接精确契约与005升级回退|

## 预授权网址自动补采（DEV023）

新增GET/PUT research-policy、GET research-runs、GET responses/{response_id}/research、POST research-runs/{run_id}/cancel；均在sources gate和固定owner本机鉴权下，PUT/POST要求application/json。完整请求/返回、预算、失败与queue006升级/回退见[操作契约](../../docs/automatic-research.md)，OpenAPI暴露严格输入schema。仅回答完成事务自动创建，不通过GET创建任务。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.21.0|2026-11-06|Codex|补自动补采五端点/PUT传输边界与006显式升级|

DEV036 / v0.33.0（2026-11-06）：登记当前快照的有界关系读取接口与证据语法。
DEV037 / v0.34.0（2026-11-06）：登记主题实体关系查询、可见性和数量边界。
DEV039 / v0.36.0（2026-11-06）登记两来源分歧响应。
DEV040 / v0.37.0（2026-11-06）登记分歧核对建议的只读接口。
DEV041 / v0.38.0（2026-11-20）登记按索引代次持久化显式关系事实；本机正式运行器的旧数据根跨 schema 迁移尚未交付。
DEV046 v0.5（Draft PR #42，未发布）：修复第三轮发现的旧activation报告续跑、迁移提交后崩溃基线丢失及普通本机根002→003无升级入口；普通根使用显式inspect/ledger确认、私有fsync intent和数据锁。两条定向PG17用例及36项迁移activation/root guard回归通过。最终独立只读复核待完成，详见[DEV046任务票](../../docs/tasks/DEV-046.md)。
