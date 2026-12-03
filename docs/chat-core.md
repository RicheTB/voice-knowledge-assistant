# 持久对话、记忆与证据问答核心

版本v1.13.0，2026-11-26，Codex。DEV012提供内部核心与本机管理CLI；网页接线、授权与费用账本已在DEV013签收发布，运行说明见authorized-chat.md。DEV046补充partial assessment/snapshot与原问题绑定、旧根迁移及读取兼容要求；DEV055增加与memory隔离的主题知识提案审核。普通本机根支持显式、带确认和持久迁移基线的002/003→004升级。DEV042 receipt-bound旧003目标尚无004后继回执路径，必须继续留在兼容版本；当前迁移命令会明确拒绝，不能把旧003报告当作004已验证。另明确history审计文本与当前响应、快照、SSE重放的校验边界。长对话摘录验收读[DEV-020](tasks/DEV-020.md)；本票证据见[DEV-055](tasks/DEV-055.md)。

## 数据与运行路径

`vka_chat`独立迁移只接受项目显式DSN；已有vector主题是会话父级。迁移不自动执行，不修改历史queue/vector迁移，不操作其他用户库。完整user/assistant文本按单调seq保存在PG；状态为running/succeeded/failed/cancelled，终态不可复活。相同会话/key和问题返回既有response，改问题冲突，同会话第二在途请求busy。

调用顺序：持久user/response→最近6个有效轮次、较早摘录和显式记忆→当前主题检索→初始snapshot一致性校验→有界提示→来源/记忆重验→实际SDK单次调用→JSON/引用原文校验→再次resolve→PG同scope锁核对snapshot及context revision→assistant和成功状态同事务落库。任何变化丢弃迟到正文，已取消response不被恢复成成功。过期running由显式恢复命令标process_interrupted，不重发模型请求。

提示最多30,000 UTF-8字节，当前问题和证据优先，记忆及历史有界；被截断时记录context_limited，不假装完整记住。短追问可带上一用户问题辅助本地检索，最多256字符；该确定性改写不调用外部搜索。答案引用只有本次chunk_id与其连续原文允许，服务端补版本/来源/字符span。机械匹配不能证明完整蕴含，真实拒答/忠实度仍须单独评测。

DEV017支持“这份/那份、这些/那些、这段/那段、这条/那条、这项/那项”等指代及原触发词。规范化后问题不超过48字符才拼接当前有效上下文中最近一条用户问题（前160字符），不拼assistant或profile记忆；模型仍收到原始规范化问题。无有效上一问、问题与上一问相同或没有匹配指代时不拼接。上下文由PG按owner/topic/conversation、revision和snapshot筛选，忘记或来源失效后不从完整审计历史找回旧指代。有限词法规则不能保证所有指代和同会话中隐含的话题切换；调用方不得把任意未筛选历史直接传给改写函数。

记忆只有用户显式写入的topic/profile条目，key及expected_version控制链头纠错；profile不由主题自动晋升。纠错、删除记忆或删除会话会推进owner上下文revision，旧轮次保守退出模型上下文。引用资料snapshot失效时保守清空相关旧轮次，避免用户旧消息重新携带已忘内容；完整历史是审计路径，不直接无限拼入提示。DEV020增加下述本地摘录；LLM语义摘要与全历史召回仍未实现。

## 长对话摘录（DEV020 / 0.18.0）

完整文本仍是PG事实源。每次context在owner→scope→conversation锁内最多返回19个成功轮次（最近6、较早12、溢出哨兵1），不把完整历史加载到Python。数据库查询执行成本仍取决于历史量与索引，19是结果/上下文上限，不是扫描行数承诺。仅当前owner/topic/conversation及owner revision可用；最近6轮有过期snapshot时保持保守清空，更早部分只取当前snapshot连续有效的后缀，遇到失效即止。首次6轮内没有旧摘要；超过6轮不再静默假装历史完整。

较早轮次按新到旧选，按seq递增交付：每轮原文问题前160字符、回答前240字符，最多12轮、2400文本字符及6000紧凑JSON UTF-8字节（包含内部作用域/版本元数据），包含response_id/user_seq/assistant_seq和truncated。它是**有限原文摘录**，不是LLM归纳、事实确认、完整语义记忆或永久记住最初一轮。裁切可能丢失句尾限定，系统提示禁止猜补；模型语义质量仍需后续评测。近期6轮仍受原4000字符/消息1500字符/12条上限约束。

context.summary包含kind=extractive-v1、owner/topic/conversation、context_revision、snapshot和entries；每次从同一事务读到的事实重新构造，不落第二份表、不缓存到Redis、不自动晋升profile。关闭/重启后由PG记录重建。用户纠错/忘记推进revision，旧文本只留审计，不再被重新提炼；源文字更新、删除或索引激活改变snapshot，同样排除旧摘录。删除会话仍返回not_found。旧snapshot=null轮次仅在没有任何来源行（含已删除）且从未建索引、index/data revision均0的主题使用；资料一旦变动，无法证明版本的旧轮次退出上下文。

提示优先级：本次问题/证据→显式记忆→近期历史→较早摘录。总计不超过30000 UTF-8字节，摘录只按完整项纳入；存在摘录、历史裁切或版本过滤时context_limited=true，网页沿用已有提示。模型只收到可选conversation_summary={kind,entries}；内部scope/revision/snapshot不外发。摘要仍属history数据，即使近期history数组为空也必须有history授权；不额外调用摘要模型，实际单次问答token量仍可能增加。未知费用不重发，预留/结算规则不变。

读取上下文后若检索snapshot改变，直接evidence_changed，不让旧摘录与新证据共同外发；发送前、持久准入、完成和重放仍执行既有重验。历史response_id和seq只是溯源，不能作为当前citation；答案仍必须引用本次检索到的chunk原文。当前检索指代只用最近有效用户问题，不自动用摘要猜测“开头说的那个”。

没有迁移、依赖或公开HTTP结果字段变化；停止API后恢复0.17.0可撤回摘录能力，保留所有PG历史与结果。SDK内部payload增量不能交给旧严格适配器混用；同步替换Python包即可。

## 证据状态与规范拒答（DEV018 / 0.16.0）

成功结果新增可选 `evidence_assessment`；由执行路径派生，模型不能指定它。`provided_count` 是实际纳入有界prompt的片段数（0–5），不是置信度、证据覆盖率或全库匹配量。

| outcome | 条件 | 对用户的含义 |
|---|---|---|
| no_candidates | 0片段、insufficient_evidence、零usage/无model_id | 本次检索未返回可用片段；不等于全库或互联网不存在答案 |
| model_abstained | 1–5片段、模型返回insufficient_evidence、无引用 | 模型未能依据片段作答；拒答是否正确仍需质量评测 |
| location_unverified | 1–5片段，新回答的位置陈述缺少完整引文支持 | 保存固定拒答、已用模型与用量。可核对来源或限定具体时期后再问 |
| possible_conflict | 2–5 个提供片段、conflicting_evidence、两条不同来源的有效原引 | 回答区保留两种说法，供用户核对日期、对象和适用范围 |
| citations_validated | 1–5片段、answered或partially_answered、合法原文引用 | 引用的原文位置与来源版本已核验，不保证断言被引用支持 |

对于同一问题中难以确定优先级的两种说法，Conversation 可以返回 `conflicting_evidence`。服务要求恰有两条来自不同来源、不同块的原引，按本次快照核验版本及字符区间。规范化后相同的引文会被拒绝。服务仅用核对提示、来源 ID 和引文组装存档正文。history接口读取持久化的对话文本，作为历史审计记录；它不表示这些文本在读取时再次通过了当前资料版本校验。当前响应、重连snapshot与SSE重放分别按各自接口契约重新校验，不能将三者的保证概括为history的保证。结构化结果还保留模型、用量及可定位的引用。只有零候选路径能触发自动补采。

DEV046的四种模型输出状态为：`answered`表示整题有证据支持并至少有一条引用；`partially_answered`表示部分内容可答、部分不可答，需至少一条引用并提供`unanswered_questions`；`insufficient_evidence`表示本轮不能依据证据回答，引用为空；`conflicting_evidence`表示资料存在需要用户核对的冲突，服务要求两条来自不同来源、不同块的有效原引。只有`partially_answered`可以带`unanswered_questions`：必须是1–5条互不重复的字符串，每条为2–160个Unicode code point（Unicode码点），且逐字连续出现在原问题中。位置未核验等`evidence_assessment`属于服务端评估结果，不是第五种模型输出状态。

部分回答还必须有有效证据评估和非空索引快照。持久化前按锁定响应绑定原问题；当前响应、snapshot与SSE重放分别按各自契约重新校验，不以history中的持久审计文本代替当前证据验证。位置陈述仍走现有严格检查；不支持时保守降级为`insufficient_evidence`并清除缺答列表。存档assistant正文在回答后附加“本次未能回答”及缺答项。新增`003_chat_partial_answer_events.sql`只更新事件触发器，不改表结构或重写001/002。旧DEV042迁移流程中，`migrate-sql006`只审计其SQL006目录与行数据；随后必须显式运行`migrate-chat`。该命令绑定当前verified migration receipt，校验003账本、触发器函数与迁移前后聊天数据哈希，并写入`migration-chat-audit.json`；激活报告绑定该证明并在激活时重验。旧SQL006审计回执仍可用于恢复/中止，但没有聊天迁移证明时禁止激活。离线Python/UI与私有PG17定向回归通过，但只证明合成契约，不证明真实模型能正确拆分子问题、识别过时资料或保证答案语义忠实；语义质量仍待真实评测。

分歧标签表示模型提请核对。两个不同月份的公告可能同时有效，真实识别率和来源优先级仍需另行评测。若回滚，先停止生成新状态，保持已有 `conflicting_evidence / possible_conflict` 结果可读，再安排读端降级。[DEV039](tasks/DEV-039.md)

DEV038 仅在新模型结果通过原始引用校验后检查“位于、坐落于、坐落在、地处”。包含这些词的句子须与已提供片段中的独立原句逐字一致，每句由同一条有效引文覆盖。陈述句可省略句末“。”。问句、否定、条件和归属参与比较。服务按来源ID与版本拼接从开头可见的连续片段，不跨缺口；引号、括号内的句末符不切断外层归属。缺上文、片段截断或正确信息被改写时也可能保守拒答。原文自身的准确性、其他措辞及跨句推理仍待语义评测。

history保留当时持久化的分类与文本，供审计读取；这不代表旧结果在读取时重新核验。当前响应、snapshot与SSE重放按各自契约校验。回滚时应先保留对 `location_unverified` 的读取支持，再撤生成检查；旧版本的严格枚举可能无法解码新版已保存结果。费用按正常模型回执结算。该结果不触发基于零候选的自动补采。

原模型输出仍严格为status/answer/citations。合法拒答在模型schema及usage验证后改为服务端固定提示，再一次性持久化结果、assistant正文与文本事件；原模型拒答正文不会作为事实交付。计费仍按原调用真实usage处理，不能把拒答当免费。非法引用或供应商错误仍走失败路径，不改成“证据不足”。零候选不创建模型operation、不需要外发授权；其检索本身仍执行既有本机资源限制。

旧结果字段缺省或null表示“当时未记录分类”；不猜测、不回填历史。history返回已持久化审计文本；当前响应、snapshot与SSE事件重放分别执行各自契约要求的context、snapshot、授权及结果绑定校验，新增元数据不绕过失效检查。Web提供缩小问题、明确对象和时间范围、进入当前主题资料页的显式入口；用户补资料并完成索引后自行发起新问题。按钮不会创建采集、外呼或重发；自动问题驱动补采另票实现。

DEV018/038当时没有DB迁移；其新增结果字段可省略以读取旧JSON，但旧0.15.x严格API不识别后续保存的新状态。因此回退不能只切旧API：先关闭聊天并保留数据；要继续读取须保留兼容读取层并独立验证。DEV046另新增只替换事件触发器的003前向迁移。回滚不得删除`003_chat_partial_answer_events.sql`对应的migration ledger，也不得伪造回到001/002状态。旧构建只有在仍识别003且能读取已保存结果时才可用于回退；否则必须恢复到已验证的pre-003备份，再使用与该备份匹配的兼容构建。若已有`partially_answered`结果，读取路径还须识别该状态。Web构建与Python包同步部署；禁止删除迁移记录、清库或删元数据来伪造回退。

## 本机管理CLI

先由已有项目启动方式显式配置VKA_DATABASE_URL。所有输出必须是未存在的文件，创建权限0600，不覆盖或跟随同名符号链接。输入JSON使用本机文件，避免把记忆/标题正文放在shell历史参数中。以下ID和路径均为占位示例，不自动执行：

```sh
vka-chat migrate --output /private/tmp/chat-migrate-new.json
vka-chat create --owner-id local --topic-id YOUR_TOPIC --conversation-id YOUR_UUID \
  --input /private/tmp/title.json --output /private/tmp/conversation-new.json
vka-chat history --owner-id local --topic-id YOUR_TOPIC --conversation-id YOUR_UUID \
  --after 0 --output /private/tmp/history-new.json
vka-chat memory-put --owner-id local --topic-id YOUR_TOPIC \
  --input /private/tmp/memory.json --output /private/tmp/memory-new.json
vka-chat memory-list --owner-id local --output /private/tmp/profile-new.json
vka-chat recover --owner-id local --output /private/tmp/recover-new.json
```

title.json恰为`{"title":"本次对话"}`；memory.json恰为`{"key":"style","value":"简洁中文","expected_version":0}`。省略memory命令的topic-id代表显式操作跨主题profile；更新使用已读版本。memory-delete输入只含key/expected_version。history最多50条并返回next_after；list最多50会话。取消/get通过response-id，删除会话通过conversation-id。CLI没有模型调用命令。

### 普通本机根的显式chat升级（DEV046）

本命令只升级已初始化、正常运行配置的普通本机根中`vka_chat`的002或003 ledger到当前004；不是整库或跨schema升级。API、Worker、Redis应停止，且PostgreSQL不能有其他客户端连接。命令核验其他已管理schema的迁移版本，并在chat数据投影期间锁定chat表；发现额外客户端、账本漂移或数据变化即拒绝。004新增独立的主题知识提案表，不回填现有资料。

先检查当前账本，再用检查返回的baseline hash和同一绝对root显式确认：

```sh
.venv/bin/python scripts/local_mvp.py migrate-chat-local --root /ABSOLUTE/ROOT --inspect
.venv/bin/python scripts/local_mvp.py migrate-chat-local --root /ABSOLUTE/ROOT \\
  --confirm-root /ABSOLUTE/ROOT --expected-chat-ledger-sha256 HASH_FROM_INSPECT
```

执行前会将私有、原子写入并fsync的v2迁移意图保存到root，固定迁移前账本、行数据摘要、004表结构状态及已有v1回执SHA；004提交后再写验证报告。进程中断后重跑须仍匹配原始意图，不能把迁移后数据重新采样成baseline。文件名为`chat-local-migration-v2-intent.json`和`chat-local-migration-v2-report.json`；旧v1文件保持原样并仅作为字节归档绑定，v2不重新验证旧证明当时是否有效。不得手工编辑或删除来绕过校验。该操作不自动执行，也不提供回退到002/003；回退仍按兼容/备份规则处理。

**已迁移目标根限制：**DEV042 receipt-bound目标根若已有旧003聊天报告，当前`migrate-chat`会验证旧报告后返回`migration_chat_upgrade_required`，不会谎报当前004已验证。004的receipt successor尚未实现；这类根应继续使用能读取003的兼容版本，不要运行新版应用或手工改账本。全新DEV042迁移目标由当前清单从002直接建到004，不受此旧报告限制。此边界记录在DEV055，后续需单独补安全后继回执并覆盖已激活目标的中断恢复。

### 主题知识提案（DEV055）

`KnowledgeProposalRepository`只把当前活动且`relations_ready`代次中的既有`relation_facts`复制到审核表。导入需由用户显式发起；同一generation/source version/offset重复导入幂等，不自动扫描文本、调用模型或晋升长期记忆。代次变化后旧提案失效，用户再次导入会生成新代次候选并保留旧记录。每主题最多500条累计提案，达到上限后新导入被拒绝但列表仍可读取；清除主题后上限归零。提案保留generation/source/version/chunk/quote与码点区间。当前generation、来源版本或原文quote不再匹配时不可接受。

审核结果仅为`pending`、`accepted`或`rejected`；写入必须带`expected_version`，有效时间为半开区间`[valid_from, valid_until)`，未知边界不推断永久有效。结构相似且时间可能重叠只作为冲突提示，不自动仲裁。接受状态不进入prompt、profile memory或topic memory，也不代表已验证事实。隐私清除预览/删除在主题事务内包含提案，不影响profile memory。接口和错误码见[API说明](../apps/api/README.md#主题知识提案审核dev055)。

退出0表示回执已写；2表示输入/配置/操作失败（DB提交结果可能未知）；3表示写入已提交但回执失败。收到2/3先读取当前状态，不盲改key或expected_version。与真实收费有关的unknown结算由DEV013账本负责；取消不等于供应商未收费。

## 启用与回退

现有HTTP/Web行为不自动启用chat，也不会读取模型凭据或运行SDK。适配器细节及实际版本见[agents-runtime.md](agents-runtime.md)。关闭chat配置入口可停止使用chat，保留chat表/历史，不DROP、不清库；这不回滚数据库迁移。若回滚到不识别003的旧构建，必须恢复已验证的pre-003备份，不能删除003 ledger。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|记录对话/记忆核心、CLI操作、证据与隐私边界及后续接线|
|v1.1.0|2026-11-05|Codex|补调用前撤销、begin取消收束和旧key重放重验语义，以及正式回归/包验证入口|
|v1.2.0|2026-11-05|Codex|纠正DEV013已接线后的过时下一票说明，保留DEV012历史验证版本|
|v1.3.0|2026-11-05|Codex|扩展中文指代、明确当前有效用户上下文/48字符边界及未解决的语义限制|
|v1.4.0|2026-11-05|Codex|新增证据路径分类、规范拒答、旧结果兼容和回退限制|
|v1.5.0|2026-11-05|Codex|有界本地较早摘录、重建/版本失效、历史授权与初始检索竞态校验|
|v1.6.0|2026-11-06|Codex|位置陈述引文门禁、固定拒答分类、归属与历史回滚边界|

## 并发与复现

调用前resolve返回后再次核对response状态及context revision/snapshot；旧key重放也在引用resolve返回后复验，避免等待期间忘记/取消已提交却继续外发或交付旧正文。begin在独立线程事务中执行：协程取消后等待本次begin完成，仅清理本次created=true的response/token；重复取消也保持本地slot直到清理结束，不改其他写者的幂等response。

这些检查关闭已确认的等待窗口，持久外发准入已在DEV013按同owner/scope锁补齐，见对应任务票。完整回归见evals/chat-core-v1/README.md；独立探针已纳入tests/test_chat_independent_core.py、test_chat_cancel_settle.py和integration/test_chat_independent_pg.py。模型为实际SDK加明确MockTransport，PG是真实自建隔离集群。

```sh
.venv/bin/python -m pytest tests --ignore=tests/integration -q
.venv/bin/python scripts/test_pg_queue.py
uv build --offline
.venv/bin/python scripts/verify_chat_package.py --report /absolute/new-package-report.json
```

包校验脚本从uv.lock导出无开发依赖集合，在新临时环境离线安装已构建0.13.0 wheel，核对源码/SQL资源，执行9个CLI help、离线Worker及API启停。需要已有uv依赖缓存和本机loopback权限；不启动聊天API或供应商请求。
|v1.7.0|2026-11-06|Codex|两来源原引、保存和回放契约、回滚顺序|
|v1.8.0|2026-11-24|Codex|增加部分可答契约与缺证子问题校验；追加003事件正文兼容迁移，保持历史、快照和SSE同文并记录其真实质量边界|
|v1.9.0|2026-11-24|Codex|补充首轮独立复核后的部分结果再验证、问题绑定、旧根迁移与wire兼容约束；第二轮复核待完成|
|v1.10.0|2026-11-24|Codex|明确history仅为持久审计文本、当前响应/snapshot/SSE各自校验，统一四种输出状态及缺答边界，并补齐003迁移回滚条件|
|v1.11.0|2026-11-24|Codex|将chat 003从SQL006审计中拆分为receipt绑定的显式迁移证明；激活需核验ledger、触发器函数和聊天数据保全哈希|
|v1.12.0|2026-11-24|Codex|增加普通本机根的显式002→003升级流程，要求服务停止、无额外DB客户端、baseline确认与fsync迁移意图；验证报告及重试边界写入任务票|
|v1.13.0|2026-11-26|Codex|增加主题知识提案审核、004表/隐私清除契约、002/003→004普通根v2升级及DEV042 receipt-bound旧003目标的明确限制|
