# 架构与设计入口

版本v0.41.0-doc，2026-11-26由Codex更新开发入口。本页是带来源的简要入口，不替代完整开发准备契约。

模型在现有 Conversation 与检索流程中提出两来源分歧，由服务核验两条当前引文并写入原有聊天事务。历史和 SSE 使用相同正文。沿用现有服务与 PG schema。[DEV039](docs/tasks/DEV-039.md)

DEV040 在有两条核验引文的分歧回答上提供本机定向补采建议。只读接口复用原响应的事务快照与授权复核，选中问题后交接给现有指定网址补采流程。[核对建议契约](docs/automatic-research.md#从分歧答复定向核对)

DEV041 把原文中明确标记的关系声明与来源版本、Unicode字符区间、引文一起写入PostgreSQL活动索引代次。实体查询走subject/object组合索引，最多返回16条边、12条路径，并在锁内复核来源仍当前且未删除；不依赖扫描全文片段，也不做语义抽取。新增vector migration 006 后，0.38.0本机正式运行器仅支持新数据根；跨schema旧根迁移与回退仍未交付。[任务与证据](docs/tasks/DEV-041.md)

DEV055沿用DEV041持久关系事实，新增显式导入的主题审核提案。只复制当前ready代次的结构化关系，并绑定source/version/chunk/quote位置；CAS审核与有效时段用于协助人工核对。提案不进入profile/topic memory或回答prompt，时间冲突不自动仲裁。新chat migration 004加入提案表；普通本机根以inspect+baseline SHA显式升级，使用v2 intent/report保证可恢复。DEV042已激活的receipt-bound旧003目标尚无004后继回执，当前命令拒绝并保留旧报告，不能视为可升级。[DEV055范围、验收与回执](docs/tasks/DEV-055.md)

当前DEV001–014已发布，DEV015原任务仍在草稿PR13，DEV024整合正常交付工具并接入当前迁移/隐私。用户选择先使用模拟资料：[DEV016](docs/tasks/DEV-016.md)固定中文语料、真实BGE/PG检索、模拟SDK契约分层评测。数据命中不代表生成正确，未知问题候选、未使用前文的追问及真实引用配错误断言均保留报告；不改变产品架构或真实质量门禁。

[DEV017](docs/tasks/DEV-017.md)将“这份/这些”等短追问纳入当前会话的本机检索改写；只读已按scope/revision/snapshot过滤的上一有效用户问题，不新增独立记忆库或外部改写调用。原q13未使用前文属于DEV016历史，现行规则/PG隔离和新BGE结果见DEV017。自然语言语义质量和无答案门禁未因此解除。

DEV018增加可选证据路径元数据与固定拒答：区分本次零候选、模型主动拒答及原文引用核验，在PG提交前规范化拒答，保留费用和失效校验。Web显式进入当前主题补资料，不自动搜索/采集。只改善工程交付，不解除语义质量门禁；旧严格API回退兼容限制见docs/chat-core.md。

DEV019复用PG source_collect→txt_import加入指定来源的问题补采：问题/缺口与额度持久化、规范URL稳定身份、无文字版本变化时停止。未新增服务或运行时Agent；Planner/Quality/Organizer仍是规划，现有实际SDK运行时为Conversation。自动搜索/语义缺口判定/多轮研究不在此切片。

DEV020在现有PG聊天事实源上按请求重建较早轮次摘录，附revision/snapshot/轮次溯源并按版本失效；不新增服务、记忆框架或模型调用。近期6轮与更早最多12轮仍受提示字节预算，摘要作为history需授权，不成为证据。范围/工程验收见docs/tasks/DEV-020.md；LLM语义总结与完整长记忆质量不在本切片。

DEV048 在现有主题目录创建事务中可选仅本机资料或渐进网页授权；主题、名称与新策略使用原PostgreSQL事务，策略沿用 `vka_source.policies`。DEV049 在Web创建表单允许可选填入最多3个精确主机范围内的初始URL；URL仅作为当前页面状态传递到来源面板，创建请求不携带它们，也不创建采集任务。用户复核并显式提交后，沿用原来源队列、授权检查和恢复 key；没有新增服务、Agent、队列、schema或供应商。

DEV023增加零候选完成事务内的确定性自动补采，预授权精确URL、固定一轮、次数和请求额度持久预占；研究协调器不发模型/搜索调用，执行仍是原PG队列/Worker。空主题由原件/待索引正文与vector事实共同判断；不能把检索失败当资料缺口。详细流程见[自动补采](docs/automatic-research.md)。

DEV024整合专用前台运行器与FORMAT3停写备份/同版恢复。inventory精确核对七schema，包含privacy/research数据；新增或缺失schema拒绝，避免新模块静默漏验。恢复保持hold，删除清单重放通过独占生命周期锁仅启动PG、固定owner且禁dotenv，不启动业务和收费调用。受限跨版本新根恢复由DEV029补齐；原DEV015异常信号限制保留。操作入口见[本机手册](docs/LOCAL-RUNBOOK.md)。

DEV025提供显式--trial本机临时入口，TrialSettings仅接受init值，不继承process环境/dotenv。真实PG/API/SDK/任务配固定网络与向量替身；自动Worker遇到已失效领取只丢弃该claim，其他未知错误停止。Web副本顶端提示与通用七步引导不改变产品API/授权/预算。见[首次试用](docs/FIRST-TRIAL.md)。

DEV026在SourcePanel显式提交后、恢复key/POST之前进行有界本机FileReader读取；成功后以同字节内存Blob沿用原二进制API。15秒读取完成检查（单调与墙钟）、20MiB、取消/迟到栅栏；页面暂停时提示可能延后，不解锁真正POST后的未知状态。只改前端，不新增服务/依赖/迁移。

DEV027提供受停机锁保护的财务/主题删除投影导出，同一REPEATABLE READ READ ONLY事务验证迁移并固定owner。比较为纯文件，检查实例/身份/摘要和汇总，报告差异及未决操作，不改变账目/hold。两快照相等不是权威尾账或RPO证明；无新服务/依赖/迁移，详见本机手册。

DEV028提供标准库只读准备检查与macOS入口，满足条件后exec现有trial进程，保持stdin/正常停止生命周期；不引入服务/网络/模型授权。预检对齐API资源路由与试用构建复制约束，仍不保证运行健康。

DEV029显式upgrade-restore在独立全新根恢复已知FORMAT3旧版，普通restore继续严格同版。纯策略限定SQL/迁移、Python/外部发行包、模型和snapshot helper不变，仅允许审计本项目Python/启动器/Web等变化；同字节manifest摘要及版本变化确认后导入，前后runtime和完整事实/catalog核验，写私有回执才ready。原库/备份不变，hold和unknown继续保留；不是任意schema迁移或恢复上线授权。

DEV030为同一模拟流程增加显式保留工作区；独立trial.json与正式local.json分离，私有路径/锁、精确运行绑定、PG配置/身份检查复用既有正常工具。只有API/Worker及PG完整正常停止才stopped；API异常、EOF、版本变化等拒绝继续。重开不seed、不改账或未知结果，轮换本机令牌。入口清PG*/VKA_环境，模拟供应商/来源仍固定替身，不新增服务或模型授权。

## 已确认架构

一个monorepo，三个应用模块，两个后端业务服务。实时文本走FastAPI，研究走独立Python Worker；Agent通过受控工具执行，不各自部署为微服务。

```text
Web → FastAPI → PostgreSQL事实/授权/预算、Redis缓存、混合检索
           └→ 已授权文本模型 → 文本批次落库 → SSE
           └→ PG研究任务队列 → Python Worker
                                  └→ 计划/采集/质量/整理/索引
                                  └→ PG状态/outbox → API进度
```

PG队列以短事务领取、租约token、幂等提交及有界重试/恢复实现；至少一次尝试不等于外部调用exactly-once。用户取消、撤权/删除、Worker失效和费用unknown分别处理。Redis不是预算权威或任务broker。暂不引入RabbitMQ。

API和Worker复用领域规则。未来语音媒体与控制分离；SSE不传双向音频。当前文本MVP没有视频/OCR、完整软件同步、Neo4j、LangGraph、Milvus或移动端交付。

## basic-book现行入口

项目：`basic-book`。共享文件按`项目/语音知识助手MVP/架构设计/`、`开发规范/`分类，不要访问个人Agent检查点来猜当前架构。

| 文档 | 本次核对基线 | 稳定permalink |
|---|---|---|
| MVP 开发准备：目标与技术架构 | v4.1.26 | `basic-book/项目/语音知识助手-mvp/开发准备/mvp-开发准备目标与技术架构` |
| MVP 开发准备：流程、契约与验收 | v4.3.26 | `basic-book/项目/语音知识助手-mvp/开发准备/mvp-开发准备流程、契约与验收` |
| MVP 技术栈与服务划分 | v1.2.1 | `basic-book/项目/语音知识助手-mvp/开发准备/mvp-技术栈与服务划分` |

开始任务前读取实际版本/status；上表是初始化基线，不保证以后仍最新。协作交接见流程§1.1–1.3，任务队列见§5.2，任务依赖见§10，门禁见§12；请求/补采/故障图见技术栈§5。basic-book不是产品运行依赖。

## 尚未解除的门禁

- DEV-001～004已完成API/Worker离线骨架、noop持久队列、TXT/评测工具与BGE-M3真实合成评测。Python3.11.16及uv.lock已验证；用户正式业务库尚未建立。
- 开发统一Codex多模型子Agent；旧Qoder/ZCode CLI问题不阻塞开发。实际开发/测试贡献及任务状态以仓库docs/tasks和basic-book共享参与索引为准。
- BGE-M3 FP32合成题集有答案召回通过，无答案门禁FAIL；reranker/INT8和真实主题验证未完成。DEV005/006在隔离开发范围完成入库、显式generation检索和原子active指针/读者租约；不同profile不可混查，正式业务库尚未部署。
- DeepSeek具体模型/端点、有限费用授权、搜索供应商等未全部落实；公开资料外发原则不等于任意调用授权。
- UI体验、试采主题/边界、安全恢复、真实端到端验证和用户验收仍未完成。

## 版本记录

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v0.2.0 | 2026-11-04 | Codex | 更新共享目录/流程版本及Codex协作边界，保留产品门禁 |
| v0.6.0 | 2026-11-04 | Codex | 更新真实模型/向量工程进展及业务、选型未完成边界 |
| v0.7.0 | 2026-11-04 | Codex | 登记索引原子激活/租约切片与事实版本边界，保留业务接线门禁 |
| v0.8.0 | 2026-11-04 | Codex | 增加有界TXT任务原子发布路径及监督、快照和未交付边界 |
| v0.9.0 | 2026-11-04 | Codex | 追加默认关闭的本机HTTP上传/任务管理及资源/认证边界 |
| v0.10.0 | 2026-11-04 | Codex | 追加文本候选检索、当前快照交付校验和独立查询预算 |
| v0.11.0 | 2026-11-04 | Codex | 追加固定词法索引/实验混合与Redis缓存，保留默认dense及质量门禁 |
| v0.12.0 | 2026-11-04 | Codex | 本机同源Web、PG主题目录与受限任务/来源列表；保留问答与质量门禁 |
| v0.13.0 | 2026-11-05 | Codex | PG对话/显式记忆与真实SDK问答核心；正式外呼仍由后续授权账本接线 |
| v0.14.0 | 2026-11-05 | Codex | DEV013授权准入/费用回执、持久事件与网页接线；工程验收仍读任务票 |
| v0.14.1 | 2026-11-05 | Codex | 同步两主稿4.1.13/4.3.13工程签收入口，发布仍待远端恢复 |
| v0.15.4-doc | 2026-11-05 | Codex | 同步已发布/草稿边界及两主稿模拟优先版本；索引DEV016评测，保持质量门禁 |
| v0.15.5-doc | 2026-11-05 | Codex | 增加DEV017有界中文指代与当前有效上下文范围，区分原评测历史 |
| v0.16.0-doc | 2026-11-05 | Codex | 新增证据分类/拒答持久一致性与人工补资料边界，不解除语义质量门禁 |
| v0.16.1-doc | 2026-11-05 | Codex | 同步本轮写后核对的两份basic-book准备文档版本4.1.20/4.3.20 |
| v0.17.0-doc | 2026-11-05 | Codex | 增加有界指定来源补采及实际Agent边界 |
| v0.18.0-doc | 2026-11-05 | Codex | 有界本地对话摘录、来源/记忆失效及history授权，保留语义质量边界 |

## 本机HTTP接入（DEV008）

上传内容→loopback/Host/Origin/token校验→128KiB/5秒/8在途限额→严格JSON与归一化→线程池PG submit→202任务回执。已有独立Worker消费持久任务；断开不代表取消，按原key恢复。服务端配置owner，API默认关闭且不自动迁移/启动模型。详见apps/api/README.md；DEV009/010追加候选检索与缓存，DEV011接本机Web，DEV013已接通授权问答。

## 本机文本检索（DEV009）

独立search开关→同一本机HTTP安全边界→唯一完整search名额→active/profile预检→事务外监督query编码→当前active短租约→dense候选→同scope锁校验active/index/data及resolve→finally释放→白名单证据。新增evidence/resolve在引用使用前按snapshot重新检查；版本变化409，不自动重试、不把旧reader租约当当前交付许可。历史resolve_leased继续支持retired reader，返回结构不变。固定BGE-M3、本机30秒模型墙钟/4GiB采样RSS，无自动下载；查询冷加载成本明确留待warm模型/Redis优化。详细时序与配置见apps/api/README.md。

这两个确定性工具没有运行时Agent推理；DEV013的Conversation通过Agents SDK调用它们并接授权文本模型；检索接口自身只返回候选，生成和无答案质量另行验收。中文词法/Redis增量见下节。

## 混合检索与缓存（DEV010）

固定jieba0.42.1及字典SHA，search/HMM关闭、安全编码词项→PG simple FTS/ts_rank32。新物理代tsvector+GIN与lexical profile绑定；vector003只补兼容元数据，旧代仍dense，混合需显式新key完整重建。dense50/FTS50各自排名后RRF60融合；不同量纲的原始分数不相加，引用仍原字符span。

Redis可选cache-aside最多10个ID/分数，HMAC键/载荷绑定上下文、token和快照，无query/正文/答案。专用当前用户Unix socket、无持久化、内存驱逐限制；工厂无IO、操作前只读检查策略，失败回源。命中仍获取当前租约、核对快照并原子resolve；空结果也重验，PG故障不返回缓存。详尽时序和启动/回滚见API说明。

默认dense/cache off。固定17题中dense Recall@5/10=1、MRR=.922222；FTS及hybrid Recall=.933333、MRR=.933333，q10注入识别题落出top10，不能宣传普遍提升。两道无答案均未空返，model_approval=false；混合仅显式试验，精排/拒答与真实主题评测后续处理。缓存可独立用于dense，不要求切换混合模式。

## 已实现的索引读取路径

```mermaid
flowchart LR
    A[构建ready代及事实版本快照] --> B{当前data_revision与完整覆盖通过?}
    B -->|是| C[短事务CAS激活新代 / 旧代retired]
    B -->|否| D[拒绝并重新构建]
    C --> E[新读者获取active代租约]
    C --> F[旧读者保留旧代有界租约]
    E --> G[查询前后检查租约]
    F --> G
    G --> H[仅当前正文且未删除的证据]
    H --> I[交付前resolve再检查]
```

事实版本data_revision和索引版本index_revision各自单调递增。索引切换不恢复事实；过期读者、过期候选、错误profile或部分来源覆盖都拒绝。长推理在数据库事务外；当前所有scope读写短事务串行，吞吐/连接池与大数据量优化留后票。旧代物理表暂不物理回收，八代上限不能自动突破。


## 本机导入业务路径（DEV007）

```mermaid
sequenceDiagram
    participant C as 本机导入CLI
    participant P as PostgreSQL
    participant W as Worker
    participant E as 本地编码子进程
    C->>P: 完整主题快照、幂等键、base版本、queued事件
    W->>P: 领取txt_import租约
    W->>E: 私有临时文本，核验固定权重
    loop 计算期间
        W->>P: 同步5秒心跳，检查当前版本
        W->>E: 独立watchdog检查时间/RSS/stop
    end
    E-->>W: 有界1024维向量
    W->>P: 同连接事务：scope锁→任务锁→租约/版本检查
    W->>P: 来源事实、generation、active指针、成功事件
    W->>P: 最后SQL后再检查stop/原租约，提交或整体回滚
    C->>P: get无正文回执，再用vka-index租约读取
```

这一有界业务事务复用原仓储，不再独立提交事实/任务；DEV005/006受信开发CLI仍保留独立行为。完整主题小批快照简化并发语义；资料/索引改变需显式重提，不能偷偷覆盖。任务终态清正文但不等于物理删除历史。DEV007本票无HTTP；DEV008已追加受保护的HTTP上传入口，但无研究外呼或正式用户库部署；原模型/费用/问答门禁不变。

## 本机Web与持久目录（DEV011）

React/TypeScript/Vite构建由同一个FastAPI在/app/提供，运行时无需Node服务；公开静态壳仅精确路由例外，全部业务仍走原loopback/Host/Origin/Bearer边界。页面凭据仅内存；PG目录为用户选择主题提供入口，独立topic_labels不改变事实/索引revision。目录每页50、来源50、任务20，旧未命名scope与待导入主题可见。

```mermaid
sequenceDiagram
    participant U as 本机浏览器
    participant A as 同源API
    participant P as PostgreSQL
    participant W as Worker
    U->>A: GET /app/ 静态壳
    U->>A: 内存Bearer，创建/读取主题
    A->>P: 服务端owner目录元数据
    U->>A: 完整TXT批次 + 幂等key
    A->>P: 快照入队
    A-->>U: 202回执；丢失则仅按key查询
    W->>P: 领取、监督本机编码、原子发布
    U->>A: 有界单在途任务轮询/显式取消
    U->>A: search query
    A-->>U: 当前快照候选证据
    U->>A: 使用前resolve snapshot与IDs
    A-->>U: 当前正文，或409清旧并提示重搜
```

取消网络请求只停止页面等待，不声称取消后台任务；迟到响应按页面生命周期丢弃。完整批次最多16TXT/64KiB/64块，须包含全部当前来源，不能隐式删除。未引入聊天生成、网页/PDF或自动收费调用，未来Agents SDK调用既有受控工具。

## 证据问答核心（DEV012）

详见docs/chat-core.md和docs/agents-runtime.md。PG独立chat schema持久会话/response/完整消息及显式记忆链头；owner上下文锁→vector scope锁→会话/response固定锁序，交付核对source snapshot和context revision。只把当前有效最近6轮放入有界提示；删除/纠错不从旧历史复活记忆。

GroundedChatService以注入依赖运行本地检索、实际Agents SDK和引用校验；没有直接开放HTTP外呼。SDK适配器固定依赖，零重试/禁trace/无工具，严格usage与大小/时间边界；传输测试明确使用合成HTTP。正式外呼需要DEV013授权、数值费用账本与未知结果处理，不能凭密钥或构造参数直接放行。DEV012无流式token展示，下一票按既有文本持久化/恢复契约接网页。


DEV013实现入口：[授权对话与恢复](docs/authorized-chat.md)。PG事实/账本先提交再向浏览器交付；当前SDK非流式，SSE只重放已验证持久事件。usage先结算、内容拒绝不免单；unknown保留原月预留，显式核账。模型/key/config与业务外发许可分开，所有授权/费用和任务恢复由本机PG决定。网页/API工程验收不替代真实DeepSeek或最小MVP整体验收。


## 来源、授权与索引交接（DEV014）

个人本机第一版原文适配器使用PG bytea（每件20MiB、每主题200MiB），与任务/元数据同事务；S3为未来替换方向，当前不新增存储服务。原件hash和规范化正文版本分离。不同来源共享相同字节也保留各自URI/版本；逻辑删除不承诺历史字节或备份擦除。

```mermaid
sequenceDiagram
    participant U as Web用户
    participant A as FastAPI
    participant P as PostgreSQL
    participant S as Sources Worker
    participant X as 抓取/解析子进程
    participant I as Imports Worker
    U->>A: 明确上传或指定URL + 原key
    A->>P: 校验政策/快照，持久source_collect
    A-->>U: 202采集回执
    S->>P: 领取原租约及授权快照
    S->>X: 有界下载/提取（事务外）
    X->>S: 每次HTTP准入请求
    S->>P: 重验授权/期限，提交请求计数
    S-->>X: ACK后才能HTTP/TLS连接
    X-->>S: 原字节及纯文本/元数据
    S->>P: 保存原件与版本；完整快照提交txt_import
    P-->>U: 采集完成，索引排队（尚不可检索）
    I->>P: 领取子索引，重验原Run授权
    I->>I: 本地BGE编码（事务外）
    I->>P: 同事务核对版本/授权/最终时钟并发布
    P-->>U: complete + result_current
    U->>A: 检索、resolve、当前版本溯源
```

默认local_only；渐进政策本版仅允许用户给定精确HTTPS主机/期限，自动搜索与问题驱动补采没有已选供应商。DNS验证可在HTTP ACK前发生，父watchdog限时。无自动网络重试，最多5来源/20请求/600秒；Redis不承担采集计数、任务或原文。大正文只对精确二进制上传路由放宽，旧TXT完整快照入口保留。操作、容量与回滚见API/Worker说明；来源独立复核/最终签收见DEV014票。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.15.0|2026-11-05|Codex|同步4.1.14/4.3.14、PG原文适配器和来源授权/队列/索引时序，修正历史问答未接线文案|
|v0.15.1-doc|2026-11-05|Codex|同步两主稿最终DEV014工程签收入口，保留DEV015恢复与真实质量门禁|

## 普通移除与重建（DEV021）

Web确认原来源版本→workspace事务scope锁→墓碑/data revision→取消过时采集/导入及outbox→SQL005独立移除记录→剩余完整快照入原txt_import队列。回执只认本操作实际创建的task_id；候选key被普通导入占用时保留移除并提示rebuild_required。检索/对话摘录按原版本失效，完整文本审计、raw和备份保留。会话移除复用原PG取消与context revision，网页清空旧视图。彻底隐私删除/恢复对账属于下一阶段。

|版本|日期|成员|内容|
|---|---|---|---|
|v0.19.0-doc|2026-11-05|Codex|资料与会话移除、SQL005映射及隐私清除的交付边界|

## 主题隐私清除（DEV022）

同一PG事务owner→scope→下属行锁，撤销外发/在途工作、删除原文/历史/索引并写vector005永久标志及最小删除凭据。通用scope锁拒绝旧Worker发布和新topic写入；保留金额/未知占额与稳定费用关联。清单及停业务重放沿用原实例身份，不新增服务/框架；详细保留/恢复限制、SHA非签名、回执摘要可猜测与升级回退见[操作契约](docs/topic-privacy.md)。

|版本|日期|成员|内容|
|---|---|---|---|
|v0.20.0-doc|2026-11-06|Codex|主题隐私清除/封存、费用关联与删除重放架构入口；核对两主稿4.1.23/4.3.23|
|v0.21.0-doc|2026-11-06|Codex|增加自动补采事务/双授权/空主题判定，核对两准备文档24版本|
|v0.22.0-doc|2026-11-06|Codex|接入七schema完整备份、当前初始化及受锁hold删除重放，保留独立动态异常和跨版本升级边界|
|v0.23.0-doc|2026-11-06|Codex|增加隔离模拟入口、前端引导及失效领取边界，无新服务/依赖/迁移|
|v0.24.0-doc|2026-11-06|Codex|明确上传前本机读取与POST后未知状态的分界，不改变原API|
|v0.25.0-doc|2026-11-06|Codex|增加恢复财务/删除投影核对与保留hold边界，未据等值报告授权恢复上线|
|v0.26.0-doc|2026-11-06|Codex|模拟试用入口、准备检查与进程替换边界|
|v0.27.0-doc|2026-11-06|Codex|增加同schema跨版本隔离恢复策略与原事实/hold保留，不放宽普通restore|
|v0.29.0-doc|2026-11-06|Codex|增加与正式实例分离的保留模拟工作区、正常重开与环境/API错误边界|
|v0.30.0-doc|2026-11-06|Codex|记忆读回显式恢复、范围状态命名空间及Jobs单在途/回执校验；无新服务或协议|

DEV031只优化现有Web交付：采集首轮500ms/后续2s、后台暂停和单请求；完成回执触发来源/任务刷新与旧检索失效。高级导入折叠不卸载；期限快捷保存绝对instant，不扩大权限或自动调用。没有新服务/schema/外部依赖；完整合成流程与性能证据见[DEV031](docs/tasks/DEV-031.md)。

DEV032强化现有Web只读恢复：Memory写后读回失败可显式刷新但不解锁新写入；Memory/Jobs回执先校验范围/结构。主题与个人状态使用互斥key命名空间，切换清除旧编辑/删除确认。Jobs跨可见性/刷新效果等待旧fetch/JSON结束，不重叠查询或重发取消。无服务/协议/schema变化，见docs/tasks/DEV-032.md。


DEV033新增[完整验收入口](docs/MVP-ACCEPTANCE.md)；basic-book项目/质量验收维护独立需求/测试两页。DEV034仅校验会话读取/创建回执，按主题与会话身份、实际分页协议拒绝异常数据；首屏恢复前不沿用旧游标。无新服务/schema，真实模型和用户验收门禁不变。

|版本|日期|成员|内容|
|---|---|---|---|
|v0.31.0-doc|2026-11-06|Codex|完整验收索引与会话回执/首屏恢复边界|
|v0.32.0-doc|2026-11-06|Codex|DEV035仅在显式模拟试用注册只读预览接口，候选目录与模拟Fetcher共享资料。确认URL后复用来源队列、授权和索引。|
|v0.33.0-doc|2026-11-06|Codex|DEV036 复用当前PG证据解析，在请求内从声明构造有界关系视图，关系表与全库路径待后续实现。|
|v0.34.0-doc|2026-11-06|Codex|DEV037 通过当前PG代次、作用域锁和租约核对最多64个可见片段。在请求内构造根实体两跳关系，优先直接边，引用按事实方向排列。|
|v0.35.0-doc|2026-11-06|Codex|DEV038 在提交前以本次已提供引文核验明确位置陈述，跨句引用保留外层归属。新拒答保留模型和用量。|
|v0.36.0-doc|2026-11-06|Codex|说明模型提请核对与服务核验引用的职责|
|v0.37.0-doc|2026-11-06|Codex|补充基于分歧答复生成、复核与选择问题的只读流程|
|v0.38.0-doc|2026-11-20|Codex|补充按索引代次持久化显式关系和0.38.0新数据根/旧根迁移限制|
|v0.39.0-doc|2026-11-25|Codex + Laplace + Aristotle|记录DEV048在主题创建流程显式持久化渐进网页授权的边界；不自动采集、不增加服务或schema|
|v0.40.0-doc|2026-11-26|Codex|记录DEV049首采URL仅在Web内存交接、用户显式提交后复用现有采集队列的设计；不改API、schema或服务拓扑|
|v0.41.0-doc|2026-11-26|Codex|记录DEV055证据绑定的主题知识审核、memory隔离、隐私清除及普通根chat 004升级边界|
