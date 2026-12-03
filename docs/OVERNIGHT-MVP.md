# 最小可验证MVP连续交付计划

## 当前交付状态（v6.64.0）
DEV-125让MemoryPanel在加载、后台暂停和已确认空态间复用同一常驻`role="status"`节点；删除最后一条记忆时，读回GET等待期间不播报为空。Node24.22.2聚焦回归8 passed/19 skipped，TypeScript/Vite生产构建49 modules和diff通过；Bernoulli终审P0–P3=0。实现提交`4e76c7d`对应Actions run204通过Linux PostgreSQL17迁移矩阵24/24；PR #42保持open/Draft/未合并。真实读屏、R-074/T-074、M8/MVP验收仍开放，详见[tasks/DEV-125.md](tasks/DEV-125.md)。

DEV-124让Knowledge Review仅在成功核实当前主题候选列表为空时播报“尚无候选”；mutation readback使用单一状态区，避免双重live region。返修后`knowledge.test.tsx`聚焦6 passed/8 skipped，Node24.22.2 TypeScript通过，Vite生产构建49 modules通过（构建后生产代码未变），`git diff --check`通过；Huygens终审P0–P3=0。实现提交`88f54c7`对应Actions run202成功，Linux PostgreSQL17迁移矩阵24/24；PR #42保持open/Draft/未合并。此前DEV-123的run199/run200/run201也均通过同一矩阵。真实读屏、R-074/T-074及M8/MVP验收仍开放，详见[tasks/DEV-124.md](tasks/DEV-124.md)。

DEV-122的实现commit `3292e7c`对应run197通过24项Linux PostgreSQL17迁移矩阵；文档收口head `d8f8aba`对应run198也通过24/24。Banach终审P0–P3=0。PR #42保持open/Draft/未合并，真实读屏、R-074/T-074及M8/MVP验收仍开放，详见[tasks/DEV-122.md](tasks/DEV-122.md)。

DEV-121让会话目录状态更准确：首次读取/刷新/分页GET均有状态提示；仅已核实的空目录显示创建引导；未知创建回执和读取失败不再与空态混淆。Node 24.22.2下四项聚焦回归4 passed/55 skipped，TypeScript/Vite生产构建49 modules及diff通过；Linnaeus最终独立只读复核P0–P3=0。仅关闭会话目录状态反馈工程切片；R-074/T-074、M8及MVP仍开放，详见[tasks/DEV-121.md](tasks/DEV-121.md)。
DEV-120在主“当前来源”区显示成功读取后的空态或已核对数量；更多结果时提示目录被截断，零行但服务端标记有更多结果时提示无法确认是否为空。隐私页清除工作区快照后，从聊天返回资料会经过标准导航并重新读取。Node 24.22.2下聚焦回归5 passed/10 skipped；TypeScript/Vite生产构建49 modules、diff通过；Erdos最终独立只读复核P0–P3=0。当前PR head `f4785a8` 对应GitHub Actions run 194在Linux通过24项PostgreSQL 17迁移矩阵。仅关闭当前来源体验工程切片；R-074/T-074及M8/MVP仍开放，详见[tasks/DEV-120.md](tasks/DEV-120.md)。
DEV-119让当前来源读取的加载/失败反馈显示在主“当前来源”区域；即使高级导入折叠，503原因与明确刷新指引仍可见。失败期间完整批次导入、来源移除保持锁定；用户显式GET刷新成功后错误消失、导入与移除恢复。workspace-experience.test.tsx 12/12通过，最后补齐断言后的新增目标回归1 passed/11 skipped；TypeScript/Vite 49 modules生产构建与diff通过。Node 23.11.0，仓库锁定24.22.2；Erdos最终独立只读复核P0–P3=0。GitHub Linux PostgreSQL 17 run 192（ID 47003721572）成功验证24项迁移矩阵。无API/Worker/DB/隐私/模型/provider改动；M8及MVP整体验收仍开放，详见[tasks/DEV-119.md](tasks/DEV-119.md)。
DEV-118补齐部分回答到手动补充草稿的完整合成UI路径：聊天POST正文绑定实际输入；补充计划预览和选择分别对当前响应发起精确GET；未答问题逐字进入missing_evidence草稿，网址为空，选择期间无新增写请求。新增定向回归1 passed/13 skipped，TypeScript/Vite 49 modules与diff通过；Node 23.11.0，仓库要求24.22.2。Fermat（gpt-6.2-astra）最终独立只读复核P0–P3=0。仅关闭M4界面工程切片，语义质量与M4/MVP验收仍开放。另核实GitHub仓库为public并更正README公开状态/许可证说明。详见[tasks/DEV-118.md](tasks/DEV-118.md)。
DEV-117为R-077/T-077补齐知识审核页后台候选读取暂停：隐藏时仅取消GET、清除过期候选并拒绝迟到回执；返回后需显式刷新。导入/审核POST与GET控制器分离；隐藏期间或结果未知时写入继续锁定到显式读回。KnowledgePanel定向套件12项通过（含隐藏读失败重试、两种写路径及未知结果时序）；TypeScript/Vite生产构建49 modules、diff通过。Node 23.11.0，仓库要求24.22.2，差异保留。Tesla初审P2/P3已针对性补齐；McClintock独立最终复核P0–P3=0。GitHub Linux migration matrix run ID 46996149217在实现提交上通过；这是独立PR迁移门禁，不替代客户端验证。本工程切片关闭，R-077/T-077与M8/MVP整体仍开放，详见[tasks/DEV-117.md](tasks/DEV-117.md)。
DEV-116实现M8最近任务失败说明：8种已知任务错误码显示中文原因、处理建议和原始诊断码；格式受限的未来错误码保留任务列表并安全显示通用建议。没有自动重试、重新提交或供应商切换。Schrodinger二审关闭首轮P2/P3，最终P0–P3=0；返修后定向UI回归27 passed，TypeScript/生产构建和diff检查通过。执行环境Node 23.11.0，仓库要求24.22.2，差异保留。GitHub Linux migration matrix run 187（ID 46991061895）在实现提交fdbe16a上通过。本工程切片关闭；M8整体和M1–M9/MVP用户验收仍开放，详见[tasks/DEV-116.md](tasks/DEV-116.md)。
DEV-115新增隐私清除后对同一会话ID重放`begin()`的隔离PG17回归：请求被拒绝，旧响应保持取消和脱敏，幂等新键无响应行，消息/事件不复活，清除tombstone仍在。PostgreSQL 17.11精确回归1 passed，Ruff check/format与diff通过；Boole最终独立只读复核P0–P3=0，未运行测试。无生产代码/provider调用；仅关闭本工程切片，M7/M1–M9/MVP整体仍开放，详见[tasks/DEV-115.md](tasks/DEV-115.md)。
DEV-114补上聊天完成与主题隐私清除的双向事务竞态回归：通过PostgreSQL锁等待证据确认竞争顺序；完成先发生时旧预览失效并须重新确认，清除先发生时迟到完成被拒绝且不能复活内容。隔离PostgreSQL 17.11定向回归1 passed，Ruff check/format与diff通过。Pascal独立只读复核最终P0–P3=0；指出的验收措辞问题经两次修订后确认已精确对应哨兵断言：问题文本等于预期、保留2条消息、对应响应事件至少1条。无生产代码/provider调用。仅关闭本工程回归切片；M1–M9、T-031和MVP用户验收仍开放，详见[tasks/DEV-114.md](tasks/DEV-114.md)。
DEV-113补上同用户不同topic共用source_id时的隐私清除隔离回归：清除目标主题后核验目标scope和物理向量表已清除，同时另一主题source/version/chunks/generation及物理向量行仍在。隔离PostgreSQL 17.11定向回归1 passed，Ruff check/format与diff通过；Laplace最终只读复审未发现具体缺陷（未运行测试或核验运行器）。测试使用合成数据，未调用provider，详见[tasks/DEV-113.md](tasks/DEV-113.md)。
DEV-112修复Obsidian预览指纹遗漏来源`version_sha256`的问题：旧预览随来源内容版本变化失效，来源排序本身不作废预览。导入组件测试23/23通过，TypeScript与diff检查通过；Erdos最终只读复审未发现问题（审查者未运行测试）。本工程切片已完成，不替代DEV-111原生选择器验收或M2签收，详见[tasks/DEV-112.md](tasks/DEV-112.md)。
DEV-111原生目录选择器验收包已建立，已将本轮专用合成目录选择交给用户操作；截至本记录，用户尚未确认选择，导入、索引、检索与隐私清理均未验证。仅用该票内合成资料，应用保持运行；不停止或清空保留工作区。详见[tasks/DEV-111.md](tasks/DEV-111.md)。
DEV-108已完成分题AI辅助预评分（非盲、非人工）：18条非q15可评分答案暂评适用维度通过，q15原答暂评失败，q19排除；不导入官方review。19条人工评分仍待完成，`semantic_answer_quality=not_measured`、`model_approval=false`，T-031/M4/MVP保持开放。
DEV-110完成Obsidian文件夹选择到索引/检索的自动化合成浏览器E2E；Harvey第二轮只读文档复核P0/P1/P2=0、P3=1（复核状态未登记，现已补记；补记后未复审）：19篇候选、3个忽略项、2篇同名笔记按路径区分；本次捕获的单次本机POST请求体未含合成vault根路径，索引后两篇原文可检索。Ego Lite通过文件选择器事件自动注入目录，不等于用户手动OS对话框或真实vault验收。临时工作区与合成vault已清理；无模型/provider/网站调用。详见[tasks/DEV-110.md](tasks/DEV-110.md)。
DEV-109实现有效唯一绝对日期到引文时刻的局部绑定，覆盖ISO/中文日期、日历有效性、多日期歧义、答案日期冲突、逗号跨段错配、日期紧邻场馆名、日期—星期冲突、星期前置于日期及“的闭馆时间是”标签绑定；DEV-109与DEV-107/084/082相关合成回归98 passed/56 deselected，Ruff/diff通过。Mill两轮静态复核共发现3项P2，均已修；Mill最终独立只读静态终审P0–P3=0（未运行测试/构建）。未读取凭据、未调用模型/provider/网站。T-031、M4真实答案质量和M1–M9整体验收仍开放。详见[tasks/DEV-109.md](tasks/DEV-109.md)。
DEV-108完成冻结v4/criteria-v2与reranker Top-5的受限合成DeepSeek评测，q19跳过；最多19次串行请求，SDK请求体发送前不超过6000字节、超时30秒、无重试/工具、最多384输出token，报告0600私有写入。首轮192输出token预算运行4次后停止，1次provider_error；原因未确定。提升预算后19/19次成功、0失败，输入25,384/输出1,927 tokens、usage完整、估算$0.0099276；两轮合计估算$0.0120459；q15单题定向复测另估算$0.0004482，三轮累计$0.0124941。条件成本估算上限$0.0554496，不是账单硬上限。旧报告schema兼容修复后219 passed/1 deselected，Ruff/diff通过；Pascal静态复核P0–P3=0但未运行测试。19条人工评分待完成，语义质量未测、模型未批准；T-031/M4/MVP仍开放。私密报告不提交。详见[tasks/DEV-108.md](tasks/DEV-108.md)。
DEV-108 q15 AI辅助语义复核发现将圆头剪借用规则错误迁移到描线板；已在系统指令禁止跨对象迁移规则，并补充无证据断言应直接弃答。q15单题定向DeepSeek复测返回`insufficient_evidence`、0引用，1,402/23 tokens，估算$0.0004482；提示契约回归、Ruff/diff通过。此结果只覆盖一题且不是人工签收；其余全量评分pending，语义质量未测、模型未批准；T-031/M4/MVP仍开放。详见[tasks/DEV-108.md](tasks/DEV-108.md)。
DEV-107补强周几与时刻的证据绑定：处理每日排除、营业区间、同句跨地点例外及泛化问题中的背景星期；相关合成回归83 passed/56 deselected，Ruff/diff通过。第五至七轮发现的8项可复现问题已修，1项与已执行测试不符；Boyle第八轮独立只读静态终审P0–P3=0；仅关闭本工程切片，不代表真实模型或MVP整体验收。T-031、M4语义质量、FIRST-TRIAL M1–M9与MVP整体仍开放。没有调用模型/provider/网站或读取aaa凭据。详见[tasks/DEV-107.md](tasks/DEV-107.md)。
DEV-103完成受限Obsidian子集的服务端工程闭环：21篇合成Markdown中只提交两篇已选同名笔记，经HTTP、真实Worker函数、PG17.11隔离库和SearchService检索；当前代码1项定向集成通过，Ruff/format/diff通过，Curie独立复核P0–P3=0。固定向量仅证明数据流/来源隔离。Ego Lite浏览器未成功向文件控件注入文件，故原生选择器、客户端选择逻辑、真实vault及语义检索仍未验证；临时模拟工作区已正常停止并删除。详见[DEV-103](tasks/DEV-103.md)。
DEV-102让超限Obsidian vault可按相对路径选择导入子集，只读取勾选笔记。来源ID集合、就绪状态或目录完整性一旦变化，旧预览永久失效；即使集合恢复也须重预览，手选项保留。9项定向回归、TypeScript和diff通过；Mencius最终只读复核P0–P3=0。原生目录选择器、真实vault及M1–M9验收仍开放。详见[DEV-102](tasks/DEV-102.md)。

DEV-101已用完整合成异步状态转换替换“初始即成功”的弱测试，覆盖HTTP 202受理、排队UI、前台两秒轮询到成功、来源列表重读和目录自动刷新；1项定向回归、TypeScript与diff检查通过，Anscombe终审P0–P3=0。未改生产代码，也未复现生产缺陷。详见[DEV-101](tasks/DEV-101.md)。

DEV-100已补齐首次使用引导中的Obsidian文件夹入口、Markdown过滤、请求携带内容边界和完整快照容量限制；受影响UI回归5项和TypeScript通过，Aquinas独立终审P0–P3=0。该切片只改善发现能力，不代表原生OS目录选择器、真实vault或M2/M8整体验收通过。详见[DEV-100](tasks/DEV-100.md)。

DEV-099独立合成holdout与预注册检索诊断已关闭为工程切片：48题/4域/32段经盲审修正4项P2后冻结；character-bigram及一次已缓存BGE-small/reranker离线结果达到预声明候选Recall/MRR gate。两项终审P3已修并由Bernoulli确认P0–P3=0；受影响2项定向测试、Ruff lint、局部格式、摘要来源SHA与diff检查通过。派生可答空率摘要绑定现有排名SHA，baseline通用MRR .80与本票.85门槛已区分（实测.9792均通过）。cosine/reranker raw分数仍重叠，不支持阈值；`model_approval=false`，生成答案质量仍未测；模型没有重跑。提交已推送至open/Draft PR #42；Basic Memory四页已同步并回读。T-031、M3和M1–M9仍开放。详见[DEV-099](tasks/DEV-099.md)、[v5评测记录](../evals/chinese-smoke-v5/README.md)与[派生摘要](../evals/chinese-smoke-v5/retrieval-summary.json)。

DEV-098将已持久化的显式PG关系边用于普通问答的有界证据扩展：只沿当前活动代次、从已检索证据中的完整实体提及起步，要求路径两端完整出现在问题中；两跳证据成组优先进入五块提示预算，超出时整组省略并标记受限。复核提出的中文复合词误匹配和路径拆分问题已修复；8项定向回归、最终隔离PG17端到端1项、Ruff lint/相关文件格式检查及diff检查通过。Socrates首轮发现的两项P2已修，Goodall/Lagrange/Franklin三轮补充回归复核后，Poincare最终P0–P3=0。DEV-098任务、验收记录和PR正文均已同步至open/Draft PR #42；Basic Memory需求、测试、开发参与和协作总览四页已更新并读回确认。仅推进R-036关系问答切片，不代表通用图搜索、T-031或M1–M9验收完成。详见[DEV-098](tasks/DEV-098.md)。

DEV-097经独立复核发现的两项P2已返修：PG17实测恢复能核验并安全停掉同根的空闲遗留实例；stale PID只有在`pg_ctl`确认停止且路径匹配时清除；冻结→隔离源根→开放目标根有事件顺序回归。账本核对失败仍保持prepared，可重新审查。7项CLI单测、隔离PG17备份恢复激活端到端、Ruff与diff通过；Wegener返审最终P0–P3=0。端到端测试以预启动的同根PG实例模拟遗留现场，没有实际SIGKILL CLI。外部费用/删除尾账与M9签收仍开放。详见[DEV-097](tasks/DEV-097.md)。

DEV-096在问题补采表单中预填当前问题作为模拟目录查询建议值；补采问题变化时同步未手动编辑的查询，手动编辑后保留，并清除旧预览、取消在途读取。预填不会触发请求；仍须用户显式预览、检查候选并提交采集。前两轮复核发现的两项P3覆盖缺口已补，4项定向UI、TypeScript和Vite生产构建通过，Hilbert最终复核P0–P3=0。实现提交b72afd9已推送到open/Draft PR #42并更新PR正文；Basic Memory需求、测试、参与记录与协作总览已同步。仅为M3交互便利切片，R-008/M3、T-031及M1–M9仍开放。详见[DEV-096](tasks/DEV-096.md)。

## 版本记录

|版本|日期|修改者|内容|
|---|---|---|---|
|v6.64.0|2026-12-03|Codex；Bernoulli（终审P0–P3=0，只读）|DEV-125在MemoryPanel保持唯一常驻状态区，聚焦8 passed/19 skipped，TypeScript/Vite49 modules/diff通过；实现提交`4e76c7d`对应Actions run204迁移矩阵24/24。PR保持Draft，真实读屏与M8/MVP仍开放|
|v6.63.0|2026-12-03|Codex；Huygens（终审P0–P3=0，只读）|DEV-124提交`88f54c7`通过Actions run202的24项Linux PostgreSQL17迁移矩阵；记录聚焦6 passed/8 skipped、TypeScript/Vite49 modules、diff与终审证据；PR #42保持Draft，M8/MVP和真实读屏仍开放|
|v6.62.0|2026-12-03|Codex；Huygens（终审P0–P3=0，只读）|记录DEV-124知识审核已核实空候选列表的单一状态播报、返修后6 passed/8 skipped、TypeScript/Vite49 modules及最终独立复核；PR同步/新head CI待核，M8/MVP与真实读屏仍开放|
|v6.61.0|2026-12-03|Codex|登记DEV-123 run200通过文档head 2b870a2的24项Linux PostgreSQL17迁移矩阵，并统一M8总表中的测试数量和复核状态；整体M8/MVP及真实读屏仍开放|
|v6.60.0|2026-12-03|Codex；Peirce（终审独立只读复核P0–P3=0）|DEV-123将status语义限定于已核实为空的当前主题列表，修复首屏/主题切换/SearchPanel重复播报，并以null快照门禁覆盖隐藏初始挂载；5项定向回归、Node24.22.2 TypeScript/Vite49 modules构建和diff通过；PR head d5a5cf6对应run199成功，Linux PostgreSQL17迁移矩阵24/24；真实读屏及M8/MVP验收仍开放|
|v6.59.0|2026-12-03|Codex；Peirce（终审独立只读复核P0–P3=0）|DEV-123将status语义限定于已核实为空的当前主题列表，修复首屏/主题切换/SearchPanel重复播报，并以null快照门禁覆盖隐藏初始挂载；5项定向回归、Node24.22.2 TypeScript/Vite49 modules构建和diff通过；终审未执行验证，PR同步及head CI待确认；M8/MVP验收仍开放|
|v6.58.0|2026-12-03|Codex；Peirce（两轮独立只读复核，最终待回）|DEV-123将status语义限定于已核实为空的当前主题列表，修复首屏/主题切换/SearchPanel重复播报，并以null快照门禁覆盖隐藏初始挂载；5项定向回归、Node24.22.2 TypeScript/Vite49 modules构建和diff通过；DEV-122 run197实现head及run198文档head迁移矩阵24/24通过；M8/MVP验收仍开放|
|v6.57.0|2026-12-03|Codex；Banach（最终独立只读复核P0–P3=0）|DEV-122交付commit `3292e7c` 对应run197成功，Linux PostgreSQL17迁移矩阵24/24；Node24.22.2客户端1项回归/TypeScript/Vite49 modules/diff和终审分别记录。真实读屏、M8/MVP仍开放。|
|v6.56.0|2026-12-03|Codex；Banach（最终独立只读复核P0–P3=0）|DEV-122会话列表命名分组切片完成：修复前回归失败、修复后1 passed/59 skipped，Node24.22.2 TypeScript/Vite49 modules及diff通过；DEV-121前一PR head `eed7f0d` 的run196通过24项Linux PG17迁移矩阵。DEV-122新head CI、真实读屏、M8/MVP仍开放。|
|v6.55.0|2026-12-03|Codex；Banach（首轮独立只读复核）|DEV-122添加命名会话分组语义；回归修复前失败、修复后1 passed/59 skipped，Node24.22.2 TypeScript/Vite49 modules及diff通过；Banach未发现P0–P2，P3工作日志证据已补，终审待回；真实读屏、R-074/T-074与MVP仍开放。|
|v6.54.0|2026-12-03|Codex；Linnaeus（最终独立只读复核P0–P3=0）|DEV-121补会话目录读取/已核实空态，保护未知创建结果，覆盖选中会话刷新及分页失败；四项定向回归、Node24.22.2 TypeScript/Vite构建与diff通过。仅关闭M8体验工程切片，整体R-074/M8/MVP仍开放。|
|v6.53.0|2026-12-03|Codex|补记DEV-120当前PR head的GitHub Actions run 194成功（Linux PostgreSQL 17迁移矩阵24/24）；CI单独记录，不代替客户端回归或M8/MVP整体验收。|
|v6.52.0|2026-12-03|Codex；Erdos（最终独立只读复核P0–P3=0）|DEV-120修复隐私→聊天→资料导航未重读、零行has_more误报为空等M8状态缺口；5项聚焦UI回归、Node 24.22.2 TypeScript/Vite构建、diff通过；R-074/M8/MVP仍开放。|
|v6.51.0|2026-12-03|Codex|记录DEV-119 closeout commit `56aefc9` 的GitHub Linux PostgreSQL 17迁移矩阵run 192（ID 47003721572）24/24成功；CI与本地回归/构建分开记载，M8/MVP仍开放。|
|v6.50.0|2026-12-03|Codex；Erdos（最终独立只读复核P0–P3=0）|DEV-119来源列表GET失败主工作区提示、显式刷新恢复和导入/移除锁定；workspace体验12/12、定向修复后1 passed/11 skipped、TypeScript/Vite构建、diff通过；Node版本差异保留。仅关闭工程切片，M8/MVP仍开放。|
|v6.49.0|2026-12-03|Codex；Fermat · gpt-6.2-astra/high（最终独立只读复核）|DEV-118部分回答到未答问题手动补充草稿集成路径；1项定向回归、TypeScript/Vite构建、diff通过，终审P0–P3=0。Node版本差异保留；仅关闭M4工程切片，M4语义质量/MVP仍开放。核实仓库public并更正README状态/许可证说明。|
|v6.48.0|2026-12-03|Codex；Tesla（初审P2/P3，返修关闭）；McClintock（最终独立复核P0–P3=0）|DEV-117暂停KnowledgePanel后台候选GET，隔离import/review POST，隐藏后显式读回；12项定向测试、TypeScript/Vite构建、diff通过；GitHub Linux migration matrix run ID 46996149217在实现提交上通过。Node 23.11.0与锁定24.22.2不一致。仅关闭本切片，R-077/T-077/M8/MVP仍开放。|
|v6.47.0|2026-12-03|Codex；Tesla（初审P2/P3，返修关闭）；McClintock（最终独立复核P0–P3=0）|DEV-117暂停KnowledgePanel后台候选GET，隔离import/review POST，隐藏后显式读回；12项定向测试、TypeScript/Vite构建、diff通过。Node 23.11.0与锁定24.22.2不一致。仅关闭本切片，R-077/T-077/M8/MVP仍开放。|
|v6.46.0|2026-12-03|Codex；Tesla（初审发现P2/P3）；McClintock（最终独立复核待回）|DEV-117暂停KnowledgePanel后台候选GET，隔离import/review POST，隐藏后显式读回；12项定向测试、TypeScript/Vite构建、diff通过。Node 23.11.0与锁定24.22.2不一致；初审缺口已补，最终复核待回。仅关闭本切片后可记工程完成，R-077/T-077/M8/MVP仍开放。|
|v6.45.0|2026-12-03|Codex|记录DEV-116实现提交fdbe16a的GitHub Linux workflow run 187成功；明确其不替代本机27项UI回归和Node 24.22.2锁定版本差异。工程切片关闭，整体M8/MVP仍开放。|
|v6.44.0|2026-12-03|Codex；Huygens（候选任务只读评估）；Schrodinger（DEV-116二审P0–P3=0）|“最近任务”对8种失败码提供中文原因、检查建议和诊断码；未来格式受限的错误码通用降级，不触发自动重试/写请求或模型/供应商调用。首轮P2/P3已返修，二审关闭；返修后27项任务组件回归、TypeScript/生产构建/diff通过。Node 23.11.0与锁定24.22.2不一致，明确保留。仅推进M8可理解性，不关闭整体M8/MVP。|
|v6.43.0|2026-12-03|Codex；Boole（最终只读复核P0–P3=0，未运行测试）|新增清除后重放同一聊天会话`begin()`的PG17回归，拒绝重用且不复活response/message/event，原响应保持取消和脱敏；tombstone保留。隔离PG17.11 1 passed，Ruff/format/diff通过；仅关闭本工程切片，整体M7/MVP验收仍开放。|
|v6.42.0|2026-12-03|Codex；Pascal（最终只读复核P0–P3=0，未运行测试）|新增聊天完成与主题隐私清除两种事务顺序的PG17集成回归，确认数据库锁等待；旧预览失效、迟到完成拒绝、清除后脱敏；哨兵断言限于预期问题文本、2条消息与至少1条响应事件。定向回归1 passed，Ruff/format/diff通过；仅关闭本切片，M1–M9与MVP验收仍开放。|
|v6.41.0|2026-11-30|Codex；Laplace the 2nd（最终只读复审）|新增同owner/同source_id跨topic清除隔离回归；目标chunks/物理表清除和另一topic source/version/chunks/generation/向量保留，PG17.11隔离回归1 passed，Ruff与diff通过；Laplace最终未发现具体缺陷，未运行测试。DEV-111原生目录选择仍待用户。|
|v6.40.0|2026-11-30|Codex；Laplace the 2nd（最终只读复审待回）|新增同owner/同source_id跨topic清除隔离回归；目标chunks/物理表清除和另一topic source/version/chunks/generation/向量保留，PG17.11隔离回归1 passed，Ruff与diff通过。DEV-111原生目录选择仍待用户。|
|v6.39.0|2026-11-30|Codex；Erdos the 2nd（最终只读复审）|修复Obsidian预览快照漏检来源内容版本的问题；来源重排、版本更新、异步竞态和独立就绪/完整状态回归23项通过；Erdos最终审查未发现问题（未运行测试）。DEV-111人工原生目录选择仍待用户。|
|v6.37.0|2026-11-30|Codex|将DEV-111纳入当前推进顺序，显式记录原生对话框仍等待用户选择，后续导入/索引/检索/清理未验证；不把交接视为通过。|
|v6.36.0|2026-11-30|Codex；Hooke the 2nd、Ohm the 2nd（非盲AI辅助预评分）|分题复核q1–q10与q11–q18/q20：18条非q15可评分答案暂评适用维度通过，q15原答暂评多维失败，q19排除。非人工、不导入review；DEV-111原生目录选择验收仍等用户操作，尚无导入/检索/清理结果。|
|v6.35.0|2026-11-30|Codex；Parfit the 2nd（q11–q20只读AI辅助语义复核及返修后静态复核）|登记q15跨对象规则误推断的指令修复与单题DeepSeek复测；`insufficient_evidence`/0引用、估算$0.0004482（三轮累计$0.0124941），提示回归和Ruff/diff通过；静态复核P0–P3=0、未运行测试；19题人工评分及T-031/M4/MVP仍开放。|
|v6.34.0|2026-11-30|Codex；Pascal（实现静态复核）|记录DEV-108受限provider运行19/19完成、人工语义评分仍待完成、模型未批准；更新费用估算和旧报告schema兼容修复测试结果；T-031/MVP开放。|
|v6.33.0|2026-11-30|Codex；Harvey（两轮只读文档复核）|记录第二轮P0/P1/P2=0、P3=1及Codex补记复核状态；M2/M1–M9验收仍开放。|
|v6.32.0|2026-11-30|Codex；Harvey（首轮只读文档复核）|修正DEV-110再次选择时序与路径检查结论范围；M2/M1–M9验收仍开放。|
|v6.31.0|2026-11-30|Codex；Ego Lite 2.2.1|DEV-110合成浏览器E2E覆盖Obsidian文件夹输入至检索；19个候选、3项忽略、选中同名双文件、索引与两条原文检索通过；原生OS人工选择与M2/M1–M9用户验收仍开放。|
|v6.30.0|2026-11-30|Codex；Mill（独立只读静态终审）|DEV-109修复两轮发现的3项P2；15个新参数，相关回归98 passed/56 deselected，Ruff/diff通过；Mill P0–P3=0但未运行测试/构建。T-031/M4/MVP仍开放。|
|v6.29.0|2026-11-30|Codex；Mill（独立只读静态终审）|DEV-109修复两轮静态复核发现的3项P2；15个新参数，相关回归98 passed/56 deselected，Ruff/diff通过。T-031及MVP验收仍开放。|
|v6.28.0|2026-11-30|Codex；Mill（返修后静态复核待回）|DEV-109补日期前置星期目标校验；14个新参数，相关回归97 passed/56 deselected，Ruff/diff通过。T-031及MVP验收仍开放。|
|v6.27.0|2026-11-30|Codex；Mill（独立静态复核待回）|DEV-109加入显式绝对日期—时刻同局部引文绑定；96 passed/56 deselected，Ruff/diff通过。真实模型评测与MVP用户验收仍开放。|
|v6.26.0|2026-11-30|Codex · gpt-6-luna|将DEV-108加入当前任务顺序，明确离线实现已完成、真实评测待凭据路径及T-031开放状态；未运行代码测试。|
|v6.25.0|2026-11-30|Codex · gpt-6-luna；Pascal（独立静态终审）|DEV-108更新至218项离线回归；终审P0–P3=0，但审查者未查看或运行测试。指定密钥文件不存在，未读取凭据或调用DeepSeek；真实评测等待路径确认，MVP仍开放。|
|v6.24.0|2026-11-30|Codex · gpt-6-luna；Ampere、Pascal（独立静态复核）|DEV-108执行器及请求发送前6000字节限制；离线216 passed/1 deselected、Ruff/diff通过，MockTransport实测19个SDK请求最大5094字节。真实DeepSeek调用与人工答案审核待执行，T-031/MVP仍开放.|
|v6.23.0|2026-11-30|Codex · gpt-6-luna；Boyle（独立静态终审）|DEV-107工程切片完成：83 passed/56 deselected，Ruff/diff通过，静态终审P0–P3=0。T-031、M4真实质量及M1–M9用户验收仍开放。|
|v6.22.0|2026-11-30|Codex · gpt-6-luna；Lorentz、Noether、Schrodinger（只读返修复核）；Boyle（复核中）|DEV-107区分背景星期与目标日；泛化查询只接受无日期限制的日程证据。83 passed/56 deselected，Ruff/diff通过。第八轮独立复核待回，T-031与MVP整体仍开放。|
|v6.21.0|2026-11-30|Codex · gpt-6-luna；Lorentz、Noether（只读返修复核）；Schrodinger（复核中）|DEV-107修复每日例外、同日区间、句内地点隔离及目标星期提取；82 passed/56 deselected，Ruff/diff通过。第七轮独立复核待回，T-031与MVP整体仍开放。|
|v6.20.0|2026-11-30|Codex · gpt-6-luna；Lorentz（返修复核待回）|DEV-107补齐每日例外、营业时段区间、跨句排除与背景星期回归；79 passed/56 deselected，Ruff/diff通过。独立返修复核待回，T-031与MVP整体仍开放。|
|v6.19.0|2026-11-29|Codex · gpt-6-luna；Cicero、Curie（调用ID见DEV-103；模型override未指定，实际继承模型名未返回）|DEV-103当前版本合成服务集成PG17.11 1 passed/0.91s，Ruff/format/diff通过，终审P0–P3=0；明确UI/原生选择器/真实语义仍未验证。临时模拟数据已清理，M1–M9开放。|
|v6.18.0|2026-11-29|Codex · gpt-6-luna；Plato、Mencius · gpt-6.2-astra/high（只读评审）|DEV-102 vault子集选择、来源快照提交门禁及手选保留回归；9项定向测试、TypeScript/diff通过，终审P0–P3=0；真实vault/M1–M9验收仍开放。|
|v6.17.0|2026-11-29|Codex · gpt-6-luna；Anscombe · gpt-6.2-astra/medium|DEV-101完整异步导入回归及文档收口完成，定向回归、TypeScript、diff检查通过，终审P0–P3=0；MVP/用户验收仍开放。|
|v6.16.0|2026-11-29|Codex · gpt-6-luna；Anscombe复核中|DEV-101以合成端到端状态转换验证自动目录刷新；首轮P2/P3已返修，独立终审/最终检查中；MVP与用户验收仍开放。|
|v6.15.0|2026-11-29|Codex · gpt-6-luna；Aquinas · gpt-6.2-astra/medium|DEV-100首次引导工程切片完成；5项UI、TypeScript和diff通过，终审P0–P3=0；原生选择器、真实vault和整体验收保持开放。|
|v6.14.0|2026-11-29|Codex · gpt-6-luna；Bernoulli · GPT-6（精确变体不可核验，独立只读复核）|关闭DEV-099工程切片；代码/任务/验收/CHANGELOG与PR #42同步，Basic Memory四页更新并核对；T-031及MVP整体仍开放，不重跑模型。|
|v6.13.0|2026-11-29|Codex · gpt-6-luna；Bernoulli · GPT-6（精确变体未验证，独立只读复核）|按终审修复DEV-099两项P3：补齐显式answerable-empty汇总与派生结果SHA，解释通用baseline .80与预注册.85门槛；受影响定向测试2 passed，独立复查P0–P3=0；PR/Basic Memory同步待完成，不重跑模型。|
|v6.12.0|2026-11-29|Codex · gpt-6-luna；Archimedes · gpt-6-luna（题集作者）；Aristotle · GPT-6（盲审，精确变体未验证）|DEV-099完成v5独立合成题集冻结、v5 benchmark/watchdog白名单、2项专属回归及baseline/BGE-small/reranker本机诊断；候选gate通过但原始分数重叠、不批准阈值；T-031和整体MVP仍开放。|
|v6.11.0|2026-11-29|Codex · gpt-6-luna|完成DEV-098任务/验收记录、PR正文和Basic Memory四页同步；远端PR保持open/Draft，整体MVP仍开放。|
|v6.10.0|2026-11-29|Codex · gpt-6-luna；Socrates、Goodall、Lagrange、Franklin、Poincare · 独立复核|DEV-098显式关系边进入有界问答证据；修复两项P2及预算回归覆盖，8项定向回归、PG17集成通过，Poincare最终P0–P3=0；GitHub/Basic Memory收口进行中。|
|v6.6.0|2026-11-29|Codex · gpt-6-luna|登记DEV-096最终独立复核、GitHub与Basic Memory同步，并保留整体MVP未验收状态。|
|v6.7.0|2026-11-29|Codex · gpt-6-luna|登记DEV-097同schema恢复 review/activate 路径、50项定向测试和PG17端到端证据；保留独立复核、恢复尾账与M9验收开放状态。|
|v6.8.0|2026-11-29|Codex · gpt-6-luna；Wegener · 返审中|返修恢复PG残留/冻结顺序两项P2；7项CLI与1项隔离PG17端到端通过；整体MVP、T-070与M9仍开放。|
|v6.9.0|2026-11-29|Codex · gpt-6-luna；Wegener · 独立返审|返审P0–P3=0；记录未实际SIGKILL注入及M9/整体MVP未签收。|

DEV-095对明确无候选资料的成功回答增加人工问题补采交接：只在原补采决定GET成功并通过结构校验、确认不存在绑定run后显示入口，点击把原问题和`missing_evidence`填入既有草稿，不调用写接口。用户仍须指定网址、核对授权/限额并手动提交；自动补采策略不变。8项定向UI回归通过、113项按测试名筛除，TypeScript noEmit和Vite生产构建通过；Averroes最终只读复核P0–P3=0。实现提交38865cf已同步至open/Draft PR #42并核实head。M3/R-008、T-031及M1–M9仍开放。详见[DEV-095](tasks/DEV-095.md)。

DEV-092从DEV-091全新检出准备入口启动临时模拟实例，浏览器实走登录、青岚种子主题、固定夹具向量dense检索（BGE-M3 profile仅为元数据）、原文快照复核、模拟数据/费用授权、MockTransport对话与响应级引用复核；正常stop后临时数据根已删除、端口已释放。属于工程闭环证据，不测真实模型质量/实际费用，也不签收M1–M9。详见[DEV-092](tasks/DEV-092.md)。

DEV-093补齐M5个人记忆生命周期的结构证据：个人偏好从主题A会话用于主题B会话，主题A专属记忆不泄漏；更正后历史响应不进入新上下文且新值生效；忘记后未来调用不再收到该偏好，审计历史保留。记忆管理页解释范围和授权门槛。隔离PG17仅用合成数据与MockTransport；真实模型多轮语义质量及用户验收仍开放。详见[DEV-093](tasks/DEV-093.md)。

DEV-094补齐PDF引用从精确引文区间到物理页码的工程链路，并复用既有采集JSONB保存版本绑定的页范围，不新增schema migration。旧PDF缺少页范围时返回“页码不可用”，非PDF不显示页码。360项core单测、333项API、1项PG worker/索引/快照全链路、4项引用UI及TypeScript/Vite/Ruff/diff检查通过。Parfit终审P0/P1/P2=0、P3=1；潜在来源历史扫描成本作为待实测性能项记录，未新增迁移。整体M2/M4/M8及M1–M9仍开放。详见[DEV-094](tasks/DEV-094.md)。

DEV-076的v4题集盲审20/20通过。字符bigram基线Recall@5=1.0/MRR@5=0.9583；复用本机INT8权重离线评测Recall@5/10=1.0、MRR@5=1.0，但无答案题候选列表非空8/8（空列表0/8）；旧筛选结果只反映排名非空，不测最终回答拒答。model_approval=false。DEV-076当时未运行BGE-small/reranker（DEV-079随后单独诊断）；生产dense FP32默认不变。评测器33项、3项既有watchdog回归和2项新增CLI回归，Ruff/diff通过。仅关闭评测工程切片，T-031生成阶段拒答质量未测、整体MVP未验收。详见[DEV-076](tasks/DEV-076.md)。

DEV-077已让正式渐进式主题在首采索引完成后准备可编辑的主题概览问题；跨主题恢复后选中会话，概览已进入可编辑输入框，2项定向UI回归和TypeScript通过，Ramanujan最终独立复核P0–P3=0。该动作不自动请求模型；仅关闭正式工作区入口切片，R-008/M3/T-031及MVP整体验收仍开放。详见[DEV-077](tasks/DEV-077.md)。

DEV-078在聊天引用卡片增加按回答快照显式重新核验原文分块，并隔离引用/快照/topic变化、拒绝小数坐标、验证分块边界和阻止旧取消请求改变新忙碌态。前两轮复核共6项问题已返修，12项定向UI回归、TypeScript、Vite生产构建和diff检查通过；Laplace最终独立复核P0–P3=0，工程切片完成。此功能不代表答案充分性、T-031、R-008/M3或整体MVP验收通过。提交[16b2559](https://github.com/RicheTB/voice-knowledge-assistant/commit/16b255932bf2f6e2a6518a91af2a505fd59f330d)已推送并核验为open/Draft PR #42 head。详见[DEV-078](tasks/DEV-078.md)。

DEV-079已在冻结v4上完成BGE-small与reranker的本机离线诊断：Recall@5/10、MRR@5均为1.0，但无答案题候选列表非空8/8（空列表0/8），cosine/raw logit/margin范围均重叠；这些不测最终答案拒答。43项定向回归、Ruff及diff检查通过；缓存卷监控与已校验HF符号链接复用已修，McClintock终审P0–P3=0。T-031答案质量未测，`model_approval=false`，生产默认不变；仅关闭诊断工程切片。详见[DEV-079](tasks/DEV-079.md)和[v4报告](../evals/chinese-smoke-v4/README.md)。

DEV-085完成DEV-076/079的评测语义校正：历史 `unanswerable_empty_rate` 是排名器是否返回候选，不测聊天模型是否拒答。新报告的检索预筛只看Recall/MRR，最终拒答明确未测、模型审批保持false、生产行为不变。66项定向测试、Ruff/diff通过；Ampere最终独立复核P0–P3=0。实现提交[7ca664d](https://github.com/RicheTB/voice-knowledge-assistant/commit/7ca664ddb802fce1d97c9214574dec5d619d16f1)已推送到open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)。只关闭评测工程切片，T-031答案质量与整体MVP仍开放。详见[DEV-085](tasks/DEV-085.md)。

DEV-086修正模拟试用把MockTransport usage/费用标成“真实”的界面文案，明确这些值由运行时回报且模拟试用数值为模拟值。返修后聊天结果回归1 passed/46 skipped；TypeScript、Vite生产构建和diff通过；Euler最终独立复核P0–P3=0。修复后本机合成浏览器验收通过：无授权发送由`grant_required`拒绝；显式模拟授权后显示部分回答、精确引用、未答问题及模拟usage；选择未答问题只写入补采草稿，无额外响应POST；未发生provider请求。服务正常停止，临时PG目录删除、端口释放。实现提交[9a28202](https://github.com/RicheTB/voice-knowledge-assistant/commit/9a2820227bb98086e4dafca895cb3d15d0e77840)已推送至open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)。T-031与整体MVP仍开放。详见[DEV-086](tasks/DEV-086.md)。

DEV-087加入离线mock回答回放、人工编写并冻结的逐题criteria及SHA绑定人工复核。gold映射验证source/document/span/quote，调用失败不能记为拒答通过，报告展示最终引用；报告在0700私有暂存目录完整写入，再以0600权限原子不覆盖发布；拒绝目标符号链接。Noether发现孤立Unicode代理项会中止整份评测，已修复为逐题 `contract_invalid` 并保留分母；Noether返修确认该P2已关闭。12项定向测试、Ruff、compileall、diff和20题负控CLI通过。实现提交[496d8c2](https://github.com/RicheTB/voice-knowledge-assistant/commit/496d8c27142a4625a06af542ae8892345625fc25)已推送到open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)并核实为head。报告仍强制 `model_quality=not_measured`、`model_approval=false`；T-031与整体MVP继续开放。详见[DEV-087](tasks/DEV-087.md)。

DEV-088修复评测报告遗漏最终`unanswered_questions`的缺口：报告保留用户实际看到的部分回答和缺答清单，逐题SHA覆盖展示文本及结构化缺答项；报告/规则/人工回执格式升为v2。新增一条合成双子问回归，不修改冻结v4或生产回答，不调用模型/provider。T-031语义质量和整体MVP仍开放。详见[DEV-088](tasks/DEV-088.md)。

DEV-089完成首版本机合成整合走查：本地资料上传与索引、检索候选和证据核验、模拟授权及聊天缺证据拒答均按预期运行。走查发现上传受理后原生文件框仍保留旧文件名，现仅在受理回执校验成功后清空；未知提交继续保留文件以便恢复。新增一项定向UI回归通过；使用MockTransport，无真实provider/外网请求或实际费用；临时数据已清理。T-031与M1–M9仍开放。详见[DEV-089](tasks/DEV-089.md)。
DEV-090为冻结v4的回答标准新增criteria v2：显式将每个必答子问映射到所需事实，拒绝漏映射/未知事实ID；修正q08遗漏的晨读卡标识位置、精简q14标准，同时保留v1、冻结数据和历史结果。受影响评测测试17 passed，Ruff、compileall及20题mock负控通过（明确不可答拒答7/7、可答题误拒12/12、歧义题排除1题）；review-v3自动将q19标N/A，人工pending与完成门禁只计算19道适用题；criteria-v1/report-v2/review-v2保持兼容。语义质量仍未测、审批false。Noether首轮发现的实现P2/P3已修复，独立最终返审P0–P3=0；提交83bf893已推送并核实为open/Draft PR #42当前head。T-031/M1–M9仍开放。详见[DEV-090](tasks/DEV-090.md)。

DEV-091新增干净Git检出准备本机合成试用的单命令入口：按锁文件建立仓库本地Python/前端依赖，必要时用npm缓存固定Node 24.22.2，构建前端后只运行现有只读预检。25项聚焦测试通过；隔离干净检出在生产NODE_ENV、npm `omit=optional`配置、模型密钥哨兵及外部uv路径重定向下首跑/复跑均通过，复跑跳过npm安装与构建；旧dist中的.env/.npmrc按大小写不敏感文件名发现后强制清洁重建；大写PUBLIC/.NPMRC在构建前拒绝；当前平台optional包完整树/权限摘要识别到lib/tsc缺失或执行位丢失后会触发npm重装。apps/public环境文件/Vite临时目录外链/FIFO状态探针拒绝或安全通过，Vite外链移除后重试成功。Popper前六轮16项发现已修复，第七轮最终窄范围独立终审P0–P3=0；DEV-091工程切片完成。不安装系统软件、不启动或连接数据库、不创建/读取工作区、不读取密钥、不调用真实来源或模型；本票不关闭T-031或M1–M9。详见[DEV-091](tasks/DEV-091.md)。

DEV-080工程切片完成：受限Obsidian Markdown文件夹导入使用不透明相对路径SHA-256来源ID，过滤配置/回收站/附件，拒绝C0/C1文件名，维持完整快照和容量门槛，并隔离恢复成功后的迟到读取。API 228项、两文件20项及最终竞态单文件9项、TypeScript/Ruff/diff通过，Halley终审P0–P3=0。原生OS选择器、任意规模整库与M2/MVP整体验收仍开放。详见[DEV-080](tasks/DEV-080.md)。

DEV-081完成回答引用点击定位与Unicode码点高亮，并按原快照严格校验resolve回执。Pauli与Turing复核发现的全局失效、残缺schema、HTTP状态超时丢失、键盘焦点和迟到回执测试缺口均已修复；聊天46 passed、API 16 passed、DEV-078旧快照回归1 passed/81 skipped，TypeScript/diff通过。Zeno最终独立静态复核P0–P3=0。提交[db2b88c](https://github.com/RicheTB/voice-knowledge-assistant/commit/db2b88cbf2091a330b09eded71156e5a1bf7c693)已推送并核实为open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42) head。此切片定位索引规范化文本，不代表原网页/PDF页跳转；真实浏览器/读屏验收和整体MVP用户签收仍开放。详见[DEV-081](tasks/DEV-081.md)。

DEV-082完成明确时刻引用跨度的窄范围支持检查：时刻问题回答中的ASCII `HH:MM` 必须能在所引跨度中找到，否则拒答并清空引用；保留时间变更请求、清单语境和非时刻问题行为。核心28项、隔离PG/API/历史/SSE 1项、客户端2项定向回归通过，TypeScript/Ruff/diff通过；Huygens最终盲审6/6符合预期且P0–P3=0。错对象的同一时刻仍会漏判；合成检查不解除T-031。任务票：[DEV-082](tasks/DEV-082.md)。

DEV-083按首轮独立复核意见重跑后，以Ego Lite浏览器完成本机合成资料链路：137字节Markdown经“刷新来源→展开授权→显式读取仅本机策略→提交”，PG/Worker索引成功；BGE-M3 `dense` 返回1条候选，相关分数0.6786，当前快照resolve通过并返回18:25/19:10原文。采集任务`9529bd74-4bf6-4c93-a893-ea15a81def44`、索引任务`47cef566-e84f-4c94-8f00-c6a421fde55d`、来源版本SHA-256 `0e4eb73215137dbb267d46bcb2960f91848b0e31dbb1b1ced91726ac2e50818c`。页面外部网页采集计数0/20；聊天页显示模型未配置且创建会话禁用，未调用供应商。`npm run build`、锁定embedding依赖安装和`git diff --check`通过，未重跑全量测试。API返回`stopped, data_retained=true`，随后确认无匹配进程且端口释放，并清理本票临时根及合成文件。该结果不覆盖回答质量、供应商费用、语音、真实网页或M1–M9验收；T-031仍红。详见[DEV-083](tasks/DEV-083.md)。

DEV-084关闭一项窄范围引用漏洞：回答时刻须在同一引用分句内绑定到问句地点的完整名称（含城市/区域）；同名异地不会因共用末尾两字而合并，多地点问题无法映射时拒答。同步识别“闭馆时刻”问法并过滤字母/数字编号中的伪时刻，避免中文逗号断句和常见问询前缀误判。`test_grounded_chat.py` 97 passed，Ruff/diff通过；Newton最终只读复核P0–P3=0，未运行测试。合成验证，不是语义/真实模型质量门；地点识别词表仍有覆盖边界，T-031保持红色，完整MVP仍开放。详见[DEV-084](tasks/DEV-084.md)。

DEV-085修正“检索候选必须为空才能算拒答通过”的指标错位：候选是否为空保留为检索诊断，最终答案拒答质量明示未测；检索预筛通过也不代表模型批准或T-031通过。详见[DEV-085](tasks/DEV-085.md)。

DEV-075完成SearchPanel三类POST只读查询与EntityRelations实体关系查询的后台暂停：隐藏时取消/隔离迟到回执，清空候选、已核验原文和关系结果，保留输入；前台不自动重读。最终8 passed/34 skipped，Client TypeScript/diff通过；Fermat终审P0–P3=0。仅关闭该工程切片。R-077/T-077与T-031仍开放；本票不代表M8或最小MVP用户验收通过。

DEV-074完成聊天页父级会话目录/config GET后台暂停、迟到结果门禁和前台显式刷新；失败重查锁住旧目录，迟到配置不解锁已选会话发送，创建POST/未知ID保持。最终5 passed/21 skipped，TypeScript/diff通过，Godel最终只读复核P0–P3=0；仅关闭本工程切片。DEV-073 TXT导入恢复GET与POST隔离、同topic/key显式重查，以及DEV-072手动恢复by-key GET也已关闭。DEV-071已通过最终独立复核并推送PR #42；DEV-063候选对照已完成BGE-M3 INT8离线推理：复用已存在候选、未重跑量化器；Recall@5/10=1.0、MRR@5=.8889、无答案空结果0/2，质量筛选未通过，model_approval=false且生产FP32不变。R-077/T-077与T-031仍开放；本票不代表M8或最小MVP用户验收通过。后续继续按剩余交付阻断项推进，每个代码切片独立验收。

历史摘要v5.34.0；2026-11-27（Asia/Shanghai）。PR #42保持open/Draft；当前head以[GitHub PR状态](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)为准。DEV-070补齐SourceProvenance详情GET后台取消/显式恢复、旧元数据清理与迟到回执隔离；返修后7项定向回归和TypeScript/diff通过，Carver两轮终审P0–P3=0。DEV-069补齐来源网页授权GET后台取消与显式恢复，分离授权POST并在隐藏时取消本地文件准备，防止旧提交在授权恢复前/后迟到上传；最终6项定向回归、TypeScript/diff通过，Copernicus独立终审P0–P3=0。T-077/R-077和整体MVP仍开放；DEV-068及更早历史见下文。DEV053冻结检索诊断经Parfit终审P0–P3=0，但T-031仍红：冻结排名离线交替回放使q10 gold到第4位，但Recall@5 0.9333→1.0时MRR@5 0.9333→0.9167，无答案空结果仍0/2；拒绝该规则生产化，不调小样本阈值，维持dense默认。DEV054合成答复拒答边界44项及Ptolemy终审通过。DEV056隔离PG提案备份/删除回归通过。DEV057实际执行本机`init/backup/restore` CLI端到端1 passed/6.32s，Ptolemy终审P0–P3=0，已同步PR #42。DEV058修正检索空态错误地只提示TXT、未说明等索引完成；Node24.22.2新增空态回归1 passed，Averroes独立上下文终审P0–P3=0。Ego Lite合成浏览器390×844px：核对视口宽度，登录DOM与工作区截图视觉检查无横向溢出；320×740px：登录页和工作区DOM越界列表为空。DEV059三条并发回归3 passed/22 skipped，TypeScript/diff检查通过，Locke独立终审P0–P3=0；提交4ec2a03已推送，Draft PR #42的GitHub head已核对一致。DEV060一条并发回归修复前稳定复现、修复后1 passed/108 skipped，TypeScript/diff检查通过；Lorentz的两个测试断言缺口已返修，Euclid独立终审P0–P3=0；实现提交4872d4d已同步Draft PR #42。DEV061新增授权保存等待态回归1 passed/25 skipped，TypeScript/diff通过，Rawls独立终审P0–P3=0；覆盖按钮/字段锁定与无重复刷新，T-077仍开放。DEV062首采跨主题恢复回归2 passed/16 skipped，TypeScript/生产构建/diff通过，Ampere终审P0–P3=0；实现提交bace24b已推送并核实于Draft PR #42。全程使用合成数据；DEV063推理进程使用离线环境变量和本机CPU。此次隔离环境从PyPI下载锁定运行依赖；没有系统级抓包/网络审计，不声称系统层零网络。未向模型provider发送查询/用户材料，未调用付费供应商或真实网站，无费用。M9正式用户恢复演练、权威费用/删除尾账、RPO/保留和M1–M9用户签收仍开放；M3/R-008、T-031、T-077与整体MVP验收仍开放。DEV063的small/reranker与INT8对照结果、资源门禁及未解决的T-031无答案门禁见本文件对应章节。profile/manifest绑定、模型快照校验、下载/量化/watchdog门槛及直接INT8入口均已通过既有独立复核；56项唯一相关回归、Ruff、compileall、diff通过，Boole终审P0–P3=0。后续实测在可用空间10,997,776,384 bytes时通过9GiB预检，watchdog completed；无需重复FP32基线。

## 当前阶段与后续顺序

|顺序|范围与状态|交付门禁|
|---|---|---|
|DEV-122 会话列表可访问分组（工程切片关闭）|聊天会话选择容器添加`group`角色和“会话列表”名称，辅助技术可将会话操作作为一组定位|新回归修复前失败、修复后1 passed/59 skipped；Node24.22.2 TypeScript/Vite49 modules和diff通过；Banach最终复核P0–P3=0；交付commit `3292e7c`的run197通过Linux PostgreSQL17迁移矩阵24/24，真实读屏与M8/MVP验收仍开放|
|DEV-121 会话目录加载与已核实空态（工程切片关闭）|首次读取/刷新/分页显示状态，仅成功空读显示引导；失败/未知创建不报空|聚焦4 passed/55 skipped、Node24.22.2 TypeScript/Vite49 modules和diff通过；Linnaeus终审P0–P3=0；前一head `eed7f0d` 对应run196成功，Linux PostgreSQL 17迁移矩阵24/24通过|
|DEV-120 主工作区来源空态/数量（工程切片关闭）|核实成功后显示空态、数量/截断；隐私页经聊天返回时重读|聚焦5 passed/10 skipped、TypeScript/Vite49 modules和diff通过、Erdos终审P0–P3=0；实现提交run194迁移矩阵24/24通过|
|DEV-119 来源读取失败恢复提示（工程切片关闭）|主工作区呈现具体GET错误与刷新引导；失败期间锁住导入/移除|workspace体验12/12及最终新增用例1 passed/11 skipped、TypeScript/Vite49 modules和diff通过；Erdos终审P0–P3=0；run192迁移矩阵24/24通过|
|DEV-117 知识审核后台读暂停（工程切片关闭；整体R-077/M8仍开放）|隐藏期间取消知识候选GET、清空旧证据、返回后显式刷新；Import/Review POST隔离并保持未知结果锁定|KnowledgePanel 12 passed、TypeScript/Vite 49 modules与diff通过；Node23.11/锁定24.22.2差异；Tesla首审P2/P3已返修，McClintock终审P0–P3=0；GitHub Linux run ID 46996149217通过（不替代客户端验证）；仅本票范围，不表示R-077/T-077/M8/MVP整体通过|
|DEV-116 最近任务失败说明（工程切片关闭；整体M8仍开放）|将8种已知import job错误码转成中文原因、处置建议并保留诊断码；未知格式受限码安全降级|Schrodinger二审P0–P3=0；返修后27项定向回归、TypeScript、生产构建和diff通过；Node 23.11.0（仓库要求24.22.2）；无自动重试/重发、额外POST、provider或外部网络调用|
|DEV-113 隐私清除跨主题索引隔离（测试工程切片完成；独立复审无发现）|同owner两个topic索引同source_id；清除目标数据和物理表，保留另一topic的source/version/chunks/generation/vector rows|隔离PG17.11精确回归1 passed，Ruff check/format/diff通过；Laplace最终只读复审无具体缺陷且未运行测试；未改生产代码|
|DEV-112 Obsidian预览版本失效（工程切片完成；独立复审无发现）|预览指纹绑定排序后的(source_id, version_sha256)，来源顺序不使预览误失效|导入组件23/23、TypeScript与diff通过；Erdos最终只读复审无发现且未运行测试；该工程修复不代表M2/MVP验收|
|DEV-111 macOS原生目录选择器合成验收（等待用户操作；未验证）|使用两篇合成Markdown和隔离主题，完成原生目录选择、预览、单次导入、Worker索引、检索与精确范围隐私清除；当前停在原生文件夹对话框|用户选择尚未确认；导入请求、索引、检索、精确topic ID/计数门禁与清理均不得提前记为通过|
|DEV-110 Obsidian文件夹→检索自动化合成E2E（工程集成证据通过；M2用户验收开放）|浏览器目录输入→相对路径筛选→选中预览→一次本机提交→索引→检索；同名文件按vault相对路径生成不同来源ID|19篇候选、忽略3项、选中2篇/89字节；Worker成功，两条原文可检索；本次捕获的POST body为449字节且未含合成vault根路径；Ego Lite自动化文件选择器事件，不代表人工原生OS对话框/真实vault通过|
|DEV-109 日期—时刻引用绑定（工程切片完成；独立静态终审P0–P3=0）|仅覆盖一个有效唯一的ISO/中文绝对日期；所有答案时刻须由同局部片段同日引文支持，错日、非法/歧义日期、日期—星期冲突与跨逗号错配拒答|DEV-109 + DEV-107/084/082相关回归98 passed/56 deselected；Ruff/diff通过。3项P2均已修；Mill只读静态复核未运行测试/构建，不表示真实语义、T-031或M4通过|
|DEV-108 答案评测（受限provider运行完成；人工评分待完成）|冻结v4/criteria-v2 + reranker Top-5；19次串行调用、q19跳过、384输出token、6000字节发送前限制、私密报告|19/19调用成功、0失败，usage 25,384/1,927 tokens，估算$0.0099276；最终219 passed/1 deselected，Ruff/diff通过。19条答案待人工评分；语义质量未测、`model_approval=false`、T-031/MVP仍开放|
|已交付基础|DEV001–014、016–034；Web/API/Worker、持久队列、BGE/PG向量、混合检索/Redis、授权SDK对话、来源/补采、有限历史摘录|每票独立报告/PR可追溯；真实生成质量未据此通过|
|已完成诊断 DEV053|T-031冻结检索分数诊断；逐题dense/FTS/hybrid Top-10原始分数与名次，保留历史与最终报告|独立终审P0–P3=0；8项新单测、隔离PG17同一节点1项通过。T-031检索诊断发现hybrid q10漏gold；两道无答案查询均有候选，生成阶段拒答未测；不改阈值或生产默认，不代表真实回答质量通过|
|DEV054工程切片完成|模拟试用固定目录问答要求全部当前证据属于完整原文白名单；概览仅逐字引用|44项定向回归通过、24项按名称筛除；Ruff/format/diff通过，Ptolemy第五轮终审P0–P3=0。概览两项测试不在本次选择器内，明确未重跑。只改合成试用夹具，不变更正式检索或T-031|
|DEV056 M9提案备份/删除回归完成|新增chat 004提案行进入FORMAT3 inventory，隔离PG真实dump/restore后删除清单重放清零且API仍拒读|PG1项与目录/漂移17项通过；Ptolemy最终P0–P3=0，推送PR #42。正式CLI/尾账/用户验收仍开放|
|DEV057 本机备份恢复CLI工程回归|实际执行init→backup→restore，比较提案完整状态和原文引用；恢复根保持restore_hold，普通run拒绝|隔离PG17/e2e新节点1 passed/6.32s；合成CLI封装验证PG/Redis/Web和资产manifest，仅跳过未安装的推理包导入；Ptolemy终审P0–P3=0，已推送PR #42，不代表M9整体验收|
|DEV058 M8检索空态与窄屏工程修正|空态准确指向本地文件/指定网址，要求等待索引；在390×844、320×740 CSS px检查登录页和工作区|新增空态回归Node24.22.2下1 passed；Averroes独立终审P0–P3=0。390px核对视口宽度并作登录DOM/工作区截图视觉检查；320px登录页/工作区DOM越界列表为空。R-076/T-076仍部分通过，M8整体用户验收开放|
|DEV059 模型设置并发状态保护|旧config/policy读取迟到或撤权被新加载取消后，不得提前解除新操作忙碌态/覆盖当前结果|新增回归先复现旧加载缺陷；修复后乱序结果、读取与撤权场景3 passed/22 skipped，TypeScript和diff检查通过。保存授权并发未单独构造；Locke终审P0–P3=0，已同步PR #42；T-077仍部分通过|
|DEV060 自动补采列表并发加载|旧响应详情读取被新列表刷新取消后，不得提前解除新列表busy或误报空列表|新增回归先复现旧finally提前解除busy，补齐取消/完成态断言后1 passed/108 skipped；TypeScript/diff通过，Euclid终审P0–P3=0；实现及文档已同步至Draft PR #42|
|DEV061 模型授权保存等待态|保存授权请求未返回时锁定刷新/保存按钮、预算和同意字段，回执后提交新授权状态|合成UI定向回归1 passed/25 skipped，TypeScript/diff通过，Rawls终审P0–P3=0；未改生产代码；T-077其他读取面和后台暂停仍开放|
|DEV062 首采跨主题恢复|首次浅采集回执未知时在登录Session按topic ID保留key；切换到B不泄漏A的key，回A只读恢复，登出清除|合成A→B→A定向回归2 passed/16 skipped，TypeScript、Vite生产构建、diff检查通过；Ampere最终只读复核P0–P3=0；提交bace24b已同步Draft PR #42，R-008/M3整体仍开放|
|DEV-072 手动恢复by-key GET后台取消|独立GET通道；隐藏时取消和忽略迟到结果，key不变；回前台需显式重查|2 passed/75 skipped，TypeScript/diff通过；Godel最终只读复核P0–P3=0；本工程切片关闭，T-077/R-077仍部分覆盖|
|DEV-073 TXT导入恢复GET后台取消|恢复GET与提交POST隔离；隐藏时取消并忽略迟到结果，保留key；回前台由用户显式以原topic/key重查|2 passed/4 skipped，TypeScript/diff通过；Godel最终只读复核P0–P3=0；本工程切片关闭，R-077/T-077仍部分覆盖|
|DEV-074 聊天页父级目录/config GET后台暂停|隐藏时取消/隔离迟到结果；前台显式刷新；旧目录失败锁定；已选会话在配置未核验时保持禁发；创建POST/未知ID保持|5 passed/21 skipped，TypeScript/diff通过；Godel最终只读复核P0–P3=0；仅关闭本工程切片，R-077/T-077与MVP验收仍开放|
|DEV-075 检索证据与实体关系POST只读查询后台暂停|SearchPanel三类与EntityRelations一类只读查询隐藏取消并拒绝迟到回执，清除已有结果、保留输入；回到前台不自动请求，显式新检索不恢复旧关系|8 passed/34 skipped，Client TypeScript/diff通过；Fermat最终独立只读复核P0–P3=0；仅关闭本工程切片，R-077/T-077与MVP验收仍开放|
|DEV-076 检索排名独立合成留出集|双向空排名指标、盲审通过的20题合成留出集、v3排名回放及v4字符bigram/BGE-M3 INT8候选|评测器33项、3项既有watchdog回归+2项新增CLI回归及Ruff/diff通过；盲审20/20；INT8 Recall@5/10=1.0、MRR@5=1.0；无答案题候选非空8/8（空列表0/8），仅是检索诊断、生成阶段未测；model_approval=false，T-031答案质量未验收|
|DEV-079 v4排名信号诊断|在冻结v4运行固定revision BGE-small粗排与reranker精排；比较可答/无答案分数范围并保留watchdog回执|43项定向回归、Ruff、diff通过；Recall@5/10和MRR@5均1.0；无答案题候选非空8/8（空列表0/8），三种raw分数范围重叠；均为检索诊断、未执行生成模型；缓存卷监控与合法HF符号链接复用已修；模型未批准，T-031答案质量未测|
|DEV-085 检索排名与答案拒答评测分层|无答案空排名率仅作候选检索诊断；新报告明确最终答案拒答未测，Recall/MRR预筛不等于模型审批|66项定向测试、Ruff、diff通过；Ampere最终只读复核P0–P3=0；仅关闭本工程切片，T-031与整体MVP仍开放；不调用provider、不改冻结数据或生产行为|
|DEV-086 模拟试用usage文案准确性|运行时usage与模拟试用usage/费用在结果、操作和授权页中准确标注|定向UI回归1 passed/46 skipped，TypeScript/Vite构建和diff通过；Euler终审P0–P3=0；修复后合成浏览器流程通过：授权门禁正确、回答/引用/未答草稿/模拟usage正确、无多余响应POST、零provider请求；临时环境已清理。实现提交9a28202已推送至open/Draft PR #42；T-031/MVP仍开放|
|DEV-087 离线回答回放与人工判定|冻结v4逐题重放证据/原始回答；使用人工编写的伴随criteria文件固定逐题预期事实/子问/gold/禁止推断项；报告显示最终答案及引用且权限0600，回执绑定评分标准和最终结果|复核发现的gold映射、回执绑定、调用失败评分、引用显示、报告权限和孤立Unicode输出问题均已修复；12项定向测试、Ruff/compileall/diff与CLI负控通过，返修确认待回；仅mock，语义质量未测且模型审批false|
|DEV-082 明确时刻引文支持校验|回答中的ASCII `HH:MM` 必须出现在当前引用跨度；新增`time_unverified`并贯通存储、历史、SSE、API与客户端|核心28项、隔离PG持久化/历史/API/SSE 1项、客户端2项定向回归通过，TypeScript/Ruff/diff通过；Huygens独立盲审6/6、P0–P3=0。错对象时刻仍漏判，T-031未通过|
|DEV-077 正式首采概览交接|正式渐进主题的首采索引完成后可显式准备概览问题；选择会话后填入可编辑聊天草稿；复用现有授权/预算门禁|正式路径跨主题恢复回归断言输入框可编辑，另有SourcePanel入口回归；2 passed/93 skipped、TypeScript通过，未发响应POST或运行模型推理；首轮3项P3及测试标题P3均修复，Ramanujan终审P0–P3=0|
|DEV-071 初次采集恢复by-key GET后台取消|初始隐藏不读；隐藏/卸载/主题切换取消专用GET、拒绝迟到回执；前台由用户显式按原key核对，保护pending key/task ID和POST边界|16 passed/59 skipped，TypeScript/diff通过；五轮复核返修后Beauvoir终审P0–P3=0；代码019bfe8、交付文档c65b2ed、任务票收口0ff833d已推送PR #42；T-077/R-077仍部分覆盖|
|DEV-070 来源溯源详情GET后台恢复|隐藏时取消详情读取并清除旧元数据/错误；丢弃迟到成功/失败；恢复前台不自动GET，订阅前恢复可见也提示手动重读|返修后7 passed/62 deselected，TypeScript/diff通过；Carver两轮独立终审P0–P3=0；DEV-071随后补齐初次by-key GET；只关闭本票切片，T-077/R-077及整体MVP仍开放|
|DEV-069 来源授权GET后台恢复|隐藏时取消`collection-policy` GET、清空快照并要求显式刷新；POST继续运行且不得绕过核验；挂起文件准备跨后台周期不发上传|返修后6项定向回归通过/58 deselected，TypeScript/diff通过；Copernicus终审P0–P3=0；只关闭本票切片，T-077/R-077及整体MVP仍开放|
|已交付 DEV021|来源/会话逻辑移除、剩余索引与只读恢复|版本隔离、旧任务迟到栅栏、独立key冲突复验、真实浏览器合成闭环、SQL005升级/回退|
|已交付 DEV022|隐私清除、保留策略和恢复后的删除对账|与逻辑移除明确区分；原件/事实/索引/对话/缓存范围、不可逆确认、备份删除义务、迟到写回及恢复重放证据|
|已完成工程 DEV023|预授权精确URL零候选自动补采|双授权、同事务调度、完整请求预占、同问题停止、重配取消、空主题/待索引区别；独立复核与真实Web模拟流程通过；开放搜索/语义研究仍待后续|
|已交付 DEV024|本机启动/停写备份/同版新根恢复、完整七schema、删除重放和hold|正常PG及真实BGE HTTP通过；独立静态/离线和主证据核对通过；旧异常信号探针仍禁止且未验证|
|DEV025工程完成|临时模拟入口、七步引导，实际Web完成问答/上传/自动补采/记忆/清除/恢复回执|有界替身仅验流程；上传Desktop浏览器读文件挂起原失败保留，/tmp文件走通|
|DEV026工程完成|上传前读取/双时钟截止/取消、一次内存Blob发送；主真实Ego/PG上传成功|155定向检查、构建、独立P2返工与字节一致验证完成；浏览器属修复前正常路径|
|DEV027工程签收|恢复费用/删除状态导出比较；主正常PG备份恢复与125/129定向检查|独立37项及既有PG快照重算通过；完整尾账/解除hold仍不据此通过|
|DEV028工程签收|模拟启动检查/双击入口，FIRST-TRIAL已有M1–M9用户操作表|主正常启动/HTTP/stop通过；R1–R5预检与资源映射差异已修，独立42项通过|
|DEV029工程签收|同schema跨版本显式新根恢复，保留原库/备份及hold|独立200离线、实际0.26→0.27正常PG/完整事实/已有删除回执、开发环境还原；不含跨schema升级或自动上线|
|DEV030工程签收|模拟试用正常退出后保留数据、再次打开继续操作|独立环境/API线程发现已修，Fix1实际双正常启动保持九组状态/模拟unknown、轮换令牌；临时默认保留，不调用真实模型或外站|
|DEV031体验优化|主实际全流程发现并修复刷新、手机检索顺序、首查询等待和授权提示；合成模式正常重开验证|实际测量与独立复核证据见任务票，不外推真实模型性能|
|DEV032缺陷修复|记忆读回失败恢复、范围确认隔离，Jobs单在途和回执校验|独立16场景及最终页面同键同版本跨范围检查通过，写入不重发；证据见任务票|
|DEV033清单交付|12模块92需求/测试映射，137文件基线，后续DEV034新增1文件|真实供应商未执行、语义质量失败和后置项明确分开；缺失验收入口已补齐|
|DEV034会话读取修复|非法目录/历史回执与旧分页游标恢复|全前端499、独立5项通过，最终类型检查/构建通过；仅合成回执，不代替浏览器/真实模型验证|
|DEV035 模拟候选发现|用户在试用目录搜索、预览并选择，再授权提交指定URL|真实供应商选型、额度与真实中文搜索质量另行验证|
|DEV036 候选证据关系|重验当前PG片段，投影显式关系与两跳路径|每条关系可回到原文版本与位置；全库关系仓储和语义抽取仍待实现|
|DEV037 按实体查询主题|查询完整已发布索引内显式关系，从实体出发或指向实体|DEV041已将声明持久化到PG活动索引代次；独立PG覆盖>64片段、来源替换/删除、回填及隐私级联。关系仍是原文显式标注，不做语义抽取|
|DEV038 位置陈述核验|原始火星反例已重放并拒答，跨句引号归属纳入检查|有限谓词与逐句引文检查通过；一般语义忠实度及真实模型仍待验证|
|DEV039 两来源分歧|回答附两个当前版本的可定位引文，历史、快照和文本事件一致|合成资料经过一次实际本机数据库和网络 API 验收。真实模型冲突识别与过时、部分可答情形待评测|
|DEV040 分歧证据定向补采|从当前两条分歧引文生成两项可选核对问题，复核后转手动补采草稿|本机固定规则覆盖生效日期与适用范围，用户填写网址后确认。开放语义规划、多轮研究待开发|
|DEV043 补采后恢复原问题草稿|索引完成后从持久回执恢复问题到聊天框；只填草稿、由用户检查并手动发送|两文件121项定向前端测试、类型检查、生产构建通过；Pascal只读复核P0–P3=0；已纳入Draft PR #42，未合并|
|DEV044 历史响应补采回执恢复|索引变化后历史响应严格409；仍按原response绑定只读读补采回执，恢复草稿不发送，刷新历史后再由用户手动发送|`chat.test.tsx`16项通过、生产构建通过；合成浏览器流程通过，实际fixture请求1、真实模型调用0、费用0。Kant只读复核边界|
|DEV045 历史核验并发锁|旧 SSE/GET 被替换后不能通过迟到`finally`清除新操作的忙碌锁|新定向回归1项、类型检查/生产构建通过；Gibbs最终复核P0–P3=0|
|DEV046 部分可答与缺证问题|仅回答有引用支持的部分；将锁定原问题中逐字可定位的缺证子问题明确列出|Maxwell对迁移恢复兼容性差异独立只读复核P0–P3=0；迁移重点PG17组合4 passed/99.75s，扩展smart-shutdown入口/teardown竞态回归1 passed/8.50s，195项迁移单测和静态检查通过。旧mode-000目录恢复由单测模拟，并非真实残余pid文件集成用例。DEV046与M4整体仍开放：真实模型部分拆问质量、用户体验及M1–M9未验；旧CLI只支持receipt formats 1–3，格式4写入后不可直接用旧CLI回滚|
|DEV047 部分回答缺答项计划|把已校验`unanswered_questions`逐条提供给用户选择，只预填普通手动补采草稿|API/Web新增定向回归各1项、客户端类型检查和生产构建通过；不改写缺答、不查找网址、不触发模型/队列/网络；M3/M4整体仍开放|
|DEV048 主题采集模式入口|创建主题可选仅本机资料或渐进式授权；精确host、期限和绑定主题ID的同意同事务保存；unknown恢复匹配ID/name，冲突保留草稿且显示已有授权|API/Web/PG定向回归、第一轮集成发现修复和最终审查状态见[任务票](tasks/DEV-048.md)；R-008初始概览及M3整体仍开放|
|DEV049 主题首次浅采集|最多3个显式HTTPS URL校验授权主机，创建后预填资料页；用户复核并显式提交，沿用现有任务额度与unknown恢复|Web端到端合成路径；10项主题引导、51项来源回归及构建通过；Newton首审的P2/P3已修复，返修复核P0–P3=0；页面刷新会丢弃未提交URL草稿，R-008/M3整体仍开放|
|DEV041 持久关系事实|关系事实随PG索引代次存储；实体查询不扫描64片段；对失效来源做当前版本过滤|546定向Python、2隔离PG、27前端用例与静态独立复核通过。旧根跨schema迁移已由DEV042完成固定profile显式新根流程；M1/M9产品验收仍开放；自动降级不在R-071当前范围|
|已完成 DEV042 v0.77|仅过滤PostgreSQL内部`pg_attver`键并保留`attoptions=NULL`；PG回归直接执行生产SQL|Ubuntu run [45302336392](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45302336392)：24 passed/194.26s，24 unique/0 skipped；同SHA PR run [45302343400](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45302343400)成功。Dalton最终复核P0–P3=0；DEV042代码与Linux门禁完成，PR #42仍Draft。|
|下一关：FIRST-TRIAL剩余验收|按模拟数据继续补未覆盖的M1–M9工程路径，并由用户填写首次验收记录|DEV042固定profile迁移与F2 serve/run-reconcile工程门禁已有隔离PG17/Linux证据；不预填用户验收、不重复已通过验证。权威费用/删除尾账及RPO/保留确认、真实模型质量仍是独立门槛|
|最终 M1–M9|新安装启动→建主题→采集→问答/追问→补采→纠错/删除→重启/恢复|全部需求矩阵有证据、无阻塞缺陷；真实模型质量与用户最终验收单列，未满足不标整体done|

```mermaid
flowchart LR
  A[DEV020 已交付：有界对话摘录] --> B[DEV021：逻辑移除与重建]
  B --> C[DEV022：隐私清除与恢复对账]
  C --> D[DEV023：有界问题采集编排]
  D --> E[交付工具整合与M1–M9流程验收]
  E --> F[真实供应商质量与用户验收]
```

## M1–M9覆盖核对

|项|现有工程入口|仍需补齐/确认|
|---|---|---|
|M1 本机安装与配置|DEV024运行工具、全新Python环境wheel安装/初始化、锁定依赖；DEV028模拟准备检查；0.38.0支持新数据根；DEV042 E及F2 run生命周期实现|0.37.0→0.38.0隔离迁移、激活/中止、F2有序启停与run-reconcile已有PG17/Linux工程证据；M1产品流程和用户验收仍待完成；系统依赖需预先准备|
|M2 来源与溯源|DEV014网页/URL/文本PDF/上传；DEV080受限Obsidian Markdown批次；DEV-094按精确引用区间显示PDF物理页码；DEV-110自动化合成浏览器覆盖Obsidian目录选择→子集→单次提交→索引→检索|DEV-110只证明本机合成E2E及本次捕获请求体不含合成vault根路径；人工OS对话框、真实vault、最终操作脚本与M2整体用户验收仍开放；不加入视频|
|M3 渐进采集|DEV048建立主题时选择本机/渐进授权；DEV049预填最多3个首采网址并由用户显式启动；DEV051在问题补采中从固定模拟目录追加草稿；DEV052从固定目录选择最多3条首采候选，显式授权/采集/索引后手动准备概览草稿，并由用户显式发送；DEV062验证跨主题后按原key只读恢复概览入口、登出清除会话key；DEV019指定URL补采、DEV040分歧核对草稿|候选选择/概览准备不发起采集或聊天POST；沿用精确授权、期限、请求/耗时限额、unknown恢复、数据范围/费用门禁。合成回答仅取当前证据且无证据拒答；无搜索/爬链，Worker不自动调用模型。集中研究、自动Planner、真实搜索/语义质量与整体M3仍开放|
|M4 中文证据回答|DEV016固定语料/检索/SDK替身、DEV018拒答分类、DEV039两来源分歧、DEV046部分可答契约、DEV087离线mock回放/人工评审模板|DEV087复用现有契约复算执行路径并绑定人工复核SHA，不调用模型；v4缺逐题参考答案、拆问、部分可答和冲突判定标准。真实生成的事实正确性、引文忠实度、拆问、冲突/过时识别仍待授权执行与完整人工评审；整体T-031仍未通过|
|M5 多轮记忆|DEV017指代、DEV020最近6轮+较早最多12轮摘录、显式偏好；DEV-093以合成PG17验证个人记忆跨主题/会话、更正/忘记、主题记忆隔离及审计历史保留|真实模型多轮理解与用户验收仍开放；有限摘录不等于无限历史语义召回|
|M6 持久交付|DEV012/013完整文本/事件、断线恢复、unknown费用不重发；DEV030合成资料正常重开已测|DEV024正常启停/同版恢复已测；不伪造被拒信号探针通过，异常现场不自动续用|
|M7 安全与删除|本机鉴权/授权、SSRF与输入限制、版本栅栏|DEV024恢复保留unknown并重放删除已测；DEV027可核对有界投影差异；参考尾账是否权威/完整和解除hold仍需明确|
|M8 可用Web流程|建主题、导入/采集、检索、聊天、授权、记忆；DEV030本机保留试用入口；DEV050键盘/播报、DEV058检索空态提示、DEV-106草稿保护、DEV-116任务错误中文解释、DEV-117知识审核后台读取保护、DEV-119来源读取失败恢复提示、DEV-120来源空态/数量/截断说明、DEV-121会话目录反馈、DEV-122会话目录分组、DEV-123已核实为空的主题/任务状态播报、DEV-124知识审核空候选单一播报均形成各自工程切片|DEV-124返修后聚焦回归6 passed/8 skipped、Node24.22.2 TypeScript/Vite构建通过、Huygens终审P0–P3=0；PR同步/CI待核。DEV-123五项回归5 passed/43 skipped、Peirce终审P0–P3=0；run199/run200/run201迁移矩阵均24/24。DEV-116覆盖8种已知任务错误码。仍需覆盖其他组件空/加载/失败/超限/partial、真实移动设备/读屏和M8用户验收。移动端/语音不在本期|
|M9 交付与恢复|DEV024同版恢复、DEV029同schema跨版恢复、DEV042跨schema迁移、DEV097普通同schema核对/激活|DEV097返修后隔离PG17残留实例恢复和restore→review→activate通过，账户/授权冻结并保留账目；独立返审、外部费用/删除尾账、RPO/保留期及M9用户验收仍开放；不支持原地schema降级|

## 授权和执行纪律

主Codex冻结接口和共享文档，限定文件的子Agent实现，独立上下文复核；完整调用ID/模型/实际贡献同步basic-book参与记录。只运行与变更及明确风险相关的验证；通过后进入发布和下一阶段，不为提高测试数反复跑全套。真实模型/搜索缺配置时用显式隔离替身继续工程工作，不读取其他应用凭据，不自动换商或外发。07:00免打扰约定不代表收费授权。

任何隐私不可逆操作须由产品用户明确确认精确范围；开发只操作有标记的自有合成库。恢复旧备份不能宣称保留最新删除/费用事实；缺少恢复点后的权威记录时保持受限，不自动恢复外呼或可见内容。DEV015平台拒绝的异常信号动态探针保持未验证，不绕过，不据此暂停其他已授权实现。

## 版本记录

历史缺号说明：现存版本表未找到v5.20.0的可核实记录，无法判断该版本是未分配还是漏记；保留缺号，不推断或补造历史内容。

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|依据夜间自主授权制定阶段、完整MVP证据标准和实际凭据缺失边界|
|v1.1.0|2026-11-05|Codex|按DEV020已交付/DEV021在验更新时序与M1–M9缺口；保留完整目标和模拟/质量/平台限制|
|v1.2.0|2026-11-06|Codex|更新DEV021已交付、DEV022当前隐私清除与复核、后续DEV023次序|
|v1.3.0|2026-11-06|Codex|DEV023工程验收通过，进入交付工具整合；更新M3/M7/M8已补范围并保留语义/真实质量门禁|
|v1.4.0|2026-11-06|Codex|更新DEV024正常运行/同版恢复、hold删除重放和全新Python环境安装初始化；下一首次使用整合，保留升级/尾账/异常探针/真实质量门禁|
|v1.5.0|2026-11-06|Codex|DEV025合成首次试用工程通过，进入发送前文件读取改进；真实语义质量/最终验收仍分列|
|v1.6.0|2026-11-06|Codex|DEV026进入最终签收；下一补恢复后的费用/删除核对工具，保持原范围与免打扰授权|
|v1.7.0|2026-11-06|Codex|DEV027恢复投影比较及独立返工，下一按M1–M9整理用户可操作测试入口并补实质缺口|
|v1.8.0|2026-11-06|Codex|DEV027已交付，DEV028启动入口和用户M1–M9操作表进入独立返工复验|
|v1.9.0|2026-11-06|Codex|DEV029同schema跨版本恢复工程签收，保留尾账/hold/异常/真实质量范围；下一补模拟试用正常重启续用|
|v2.0.0|2026-11-06|Codex|DEV030补齐合成资料正常跨启动继续，转用户M1–M9操作阶段；真实质量/完整MVP仍分列，不反复扩张测试阶段|
| v2.1.0 | 2026-11-06 | Codex | DEV031实际完整模拟流程与有据体验/等待优化 |
| v2.2.0 | 2026-11-06 | Codex | DEV032实质缺陷修复及独立/最终页面验证，保持用户试用与真实质量门禁 |
|v2.3.0|2026-11-06|Codex|DEV033独立清单与DEV034会话恢复签收，按需求缺口推进开发并保留用户验收|
|v2.4.0|2026-11-06|Codex|更新模拟网页发现工程进展及真实搜索的剩余范围|
|v2.5.0|2026-11-06|Codex|记录当前候选显式关系切片与全库关系仓储之间的范围|
|v2.6.0|2026-11-06|Codex|记录独立于候选检索的主题实体查询与已发布索引失效处理|
|v2.7.0|2026-11-06|Codex|登记已关闭的位置反例及尚待验证的一般语义质量|
|v2.8.0|2026-11-06|Codex|登记 DEV039 分歧答复和 M4 剩余语义验收范围|
|v2.9.0|2026-11-06|Codex|登记 DEV040 分歧核对建议与 M3 手动补采交接|
|v3.0.0|2026-11-20|Codex|登记DEV041持久关系事实交付及旧数据根跨schema迁移/回退作为下一阻塞切片；同步M1/M9状态|
|v3.1.0|2026-11-20|Codex|登记PR41合并与DEV042跨schema迁移任务包；添加只读架构审查、状态机和设计复核门禁|
|v3.2.0|2026-11-20|Codex|根据Ramanujan二审修订DEV042：限定为schema profile符合性、明确不认证来源二进制；细化逐对象SQL006差异算法、激活契约、失败回执和有界回填；等待新一轮独立复核|
|v3.3.0|2026-11-20|Codex|根据Noether三审补旧profile独立校验、source_removals和隐私尾账、根路径身份/旁路客户端边界、流式解析及一致phase模型；账户冻结、grants停用后等待新复核|
|v3.4.0|2026-11-20|Codex|回应Anscombe对v0.4设计复核的2项P1/2项P2：定义纯catalog比较器、备份清理操作员输入格式、跨版本PG/双锁交接和phase转移表；等待v0.5独立复核|
|v3.5.0|2026-11-20|Codex|根据Anscombe对DEV042 v0.5的复核，细化删除/备份清单绑定、旧FORMAT3配置映射、catalog序列化和激活中断守卫；记录复核摘要与正文P2计数差异，等待v0.6独立复核|
|v3.6.0|2026-11-20|Codex|根据Parfit对DEV042 v0.6的3项P1/3项P2复核，固定预检/备份/回绑顺序、迁移backup与历史副本hash绑定、分阶段restore_hold及显式重启规则；待v0.7独立复核|
|v3.7.0|2026-11-20|Codex|协调者自检DEV042 v0.7发现激活后重新授权与每次启动要求grants inactive冲突；v0.8明确冻结仅为迁移/激活门禁，追加授权后重启验收；待独立复核|
|v3.8.0|2026-11-20|Codex|记录Parfit对DEV042 v0.8的2项P1/4项P2；v0.9加入显式account-resume、安全的source hold崩溃对账、catalog引用编码、current generation公式和运行进程身份清单；待独立复核|
|v3.9.0|2026-11-20|Codex|记录Parfit对DEV042 v0.9的1项P1/2项P2；v0.10明确expected held SHA先写intent并fsync、账务恢复确认绑定额度、service-run状态转移与显式run-reconcile；待独立复核|
|v4.0.0|2026-11-20|Codex|记录Parfit对DEV042 v0.10的1项P1；v0.11固定Worker/API/Redis/PostgreSQL正常关闭顺序、pg_ctl和PID/socket确认后再标run stopped；待独立复核|
|v4.1.0|2026-11-20|Codex + Cicero|Parfit对DEV042 v0.11复核P0/P1/P2全零并批准实现；进入v0.12，拆分账务恢复、源profile预检、恢复/差异核验、激活恢复、服务run和合成端到端验收；只用合成数据|
|v4.2.0|2026-11-20|Codex + Cicero + Turing + Russell|记录DEV042 v0.13实作与独立复核：profile固定校验29项通过；账务恢复及service-run状态模块首轮测试通过但各有独立复核项待修；细化B1/B2、F1/F2实施顺序|
|v4.3.0|2026-11-20|Codex + Cicero + Turing + Russell + Franklin + Linnaeus|记录DEV042 v0.14：B2 80项相关测试通过、初轮复核待回；F1首轮修复后171项通过、独立复核待回；A待独立返修；未执行迁移|
|v4.4.0|2026-11-20|Codex + Franklin + Turing + Linnaeus|记录DEV042 v0.15：B2首轮复核发现3P2/1P3，修复后90项测试通过；F1发现PGID唯一性与CAS同步证据缺口并退回；未触碰真实数据|
|v4.5.0|2026-11-20|Codex + Franklin + Turing + Linnaeus + Cicero + Hegel|记录DEV042 v0.16：B2 92项通过并获静态复核签收；F1 175项通过且获模块级静态签收，尚未接线；A复核仍发现COMMIT确认后中断分类P2并退回Cicero。PG17端到端迁移验收未做|
|v4.6.0|2026-11-20|Codex + Cicero + Hegel + Ampere|记录DEV042 v0.17：A修复经Hegel签收，作者报告35项单测/10项PG17隔离用例通过；B2代码/文档提交170200e已推送；C1快照器首版因legacy projection偏差退回Ampere。未执行DEV042端到端迁移|
|v4.7.0|2026-11-20|Codex + Ampere + Franklin|更新DEV042 v0.18：C1二修关闭旧投影问题但独立复核发现deparse GUC P2；加入固定GUC要求，将B3备份校验和源状态绑定置于C目标恢复之前。未执行迁移|
|v4.8.0|2026-11-20|Codex + Ampere + Franklin|记录C1代码b19f762及8项作者测试，Franklin第三轮静态复核无发现并签收；B3备份校验/源状态绑定为下一开发切片。未执行PG17端到端迁移|
|v4.9.0|2026-11-20|Codex + Ampere + Franklin|记录B3目录摘要兼容边界、cleanup文件输入方式及null error_code语义；仅B3可用旧FORMAT3快照器回滚临时catalog对象，C1 comparator保持纯SELECT。开始B3实现，未运行迁移|
|v4.10.0|2026-11-20|Codex + Franklin|明确B3复核0.37 FORMAT3旧catalog并产出源投影；C阶段独立使用C1纯SELECT对比源与新目标，两个catalog契约不混用。|
|v4.11.0|2026-11-20|Codex + Ampere + Franklin|拆分B3a prepare-cleanup与B3b最终备份绑定，确保操作员可先获得每个purge manifest SHA；B3事务模式定为RR/READ WRITE，失败不发布报告。|
|v4.12.0|2026-11-20|Codex + Ampere + Franklin|实现B3a/B3b CLI、privacy Q复核、inventory/catalog绑定和私有回执；3项定向mock/事务测试、Ruff/format/diff通过。最新静态复核待回，未连接PG17或迁移真实数据。|
|v4.13.0|2026-11-20|Codex + Ampere + Mill + Franklin|按首轮审查补client末检、Q/R时序、Q/R字段契约及源漂移后的held门禁；4项定向mock/事务测试通过。Mill复核P0–P3=0，Franklin返修复核待回；未连接PG17或真实数据。|
|v4.14.0|2026-11-20|Codex + Franklin|将Q/R时间戳检查改为严格递增，补相等时间戳拒绝回归；5项定向mock/事务测试通过。返修复核待回，未连接PG17或真实数据。|
|v4.15.0|2026-11-20|Codex + Mill + Franklin|B3a/B3b实现完成并经Mill、Franklin静态签收（P0–P3=0）；5项定向mock/事务测试与Ruff/format/diff通过。PG17集成留在G，下一切片C恢复新目标。|
|v4.16.0|2026-11-20|Codex + Sagan|DEV042 C2只读快照和差异比较器初版完成；28项迁移快照/catalog定向测试、Ruff与format通过，等待独立复核收口。未连接PG17。|
|v4.17.0|2026-11-20|Codex + Sagan|按静态复核优化大快照比较内存占用，拒绝超32层catalog嵌套；修复catalog行标量投影与JSON布尔/整数误判，33项定向测试、Ruff与format通过；最终独立复核待回。未连接PG17，下一切片C3新目标恢复及held回执接线。|
|v4.18.0|2026-11-20|Codex + Sagan|C2最终静态复核无可执行发现（P0–P3=0），33项定向测试、Ruff与format通过；未连接PG17，下一切片C3新目标恢复及held回执接线。|
|v4.19.0|2026-11-21|Codex + Confucius|完成C3新根恢复接线、身份绑定held回执、源侧持久marker、源/目标数据库登录闸门、只读RR catalog/逐行比较与失败人工恢复标记；107项定向测试、Ruff/compile及临时PG17双集群相等/差异/并发登录验证通过。Confucius最终静态复核P0–P3=0并签收C3静态模块；完整恢复端到端留在G。|
|v4.20.0|2026-11-21|Codex|记录C3提交`d930ac5`已推送至功能分支；DEV042下一实现切片为D SQL 006，完整恢复端到端与故障注入仍留在G。|
|v4.21.0|2026-11-21|Codex|D1关系事实流式回填按有序游标与500条写批实现；6项定向单测及1项临时PG17 SQL006回填集成通过，Ruff/format/compile通过；独立静态复核待回，下一步D2 catalog差异fixture/比较器。|
|v4.22.0|2026-11-22|Codex + Aristotle + Meitner|D2固定catalog delta fixture在真实PG17源profile与SQL006下复现，比较器绑定实际迁移账本与live target；Aristotle最终P0–P3=0。D3补旧列逐行、序列、账务/删除与回填关系事实验证；36项相关离线与1项克隆目标PG17迁移集成通过，Meitner独立复核待回。D4命令/回执门禁及E/G仍未完成。|
|v4.23.0|2026-11-22|Codex + Aristotle + Meitner|D3新增`template1`新鲜准入探针与RR快照过期回归，补非空序列和重叠chunk关系去重测试；38项定向离线与D2/D3两项PG17隔离集成通过。Meitner最终P0–P3=0签收。SQL006已持有连接执行基元通过PG集成；D4 CLI/marker/报告回执、E/G仍未完成。|
|v4.24.0|2026-11-22|Codex + Epicurus（最终只读复核待回）|D4接入SQL006目标迁移、审计与verified receipt；修复C3 marker持久化调用，新增双文件receipt/config fsync intent和`migrate-recover`中断恢复。106项迁移相关离线测试、Ruff/compile、5项PG17迁移/恢复集成通过；完整G端到端与故障注入未执行。|
|v4.25.0|2026-11-22|Codex + Epicurus|返修D4：覆盖`requested`回执早于`local.json`创建的崩溃窗口，严格验证空初始化目录/无PG产物/无source marker后直接持久失败；有初始化痕迹则拒绝。统一`restored`阶段停库后可原目标重试的恢复说明。108项迁移相关离线测试与Ruff/compile通过；此前5项隔离PG17迁移/恢复集成通过，返修复核待回。|
|v4.26.0|2026-11-22|Codex + Epicurus|Epicurus返修复核确认最早`requested`崩溃恢复P2已关闭，并发现状态图仍将所有`restored`中断指向failed；已增补`restored`安全停库后的同目标重试自转移，P2=0/P3=1待最终确认。108项迁移相关离线测试、Ruff/compile通过；此前5项隔离PG17集成通过。|
|v4.27.0|2026-11-22|Codex + Epicurus|进一步限定状态图：`restored`状态的SQL006前置检查失败会保持该阶段；只有开始`migrating`阶段/intent持久化失败且failed回执成功落盘，才直接转`failed`。P2=0，P3边界修订待Epicurus最终确认；108项相关离线测试、Ruff/compile和此前5项PG17集成记录不变。|
|v4.28.0|2026-11-22|Codex + Epicurus|D4返修最终静态复核P0–P3=0并签收。108项迁移相关离线测试、Ruff/compile通过；此前5项隔离PG17迁移/恢复集成通过。下一步E激活/中止及receipt恢复，再做G完整双根合成端到端与故障注入；整票未完成。|
|v4.29.0|2026-11-22|Codex|记录D1–D4交付提交`7d08289`已推送到功能分支，E激活/中止与崩溃恢复为下一切片。|
|v4.30.0|2026-11-22|Codex + Planck|记录E激活/中止与恢复框架、返修2P1/2P2和步骤4状态边界、45+4项相关测试；Planck最终复核P0–P3=0，G完整双根/故障注入仍待完成。|
|v4.31.0|2026-11-22|Codex + Huygens + Harvey + Boole + Einstein|记录DEV042迁移G切片在隔离PG17的38项集成通过及30参数/28物理位置故障矩阵；同步目录/sequence锁定与锁后读取契约、source DDL竞态防护、步骤4准入及Python解释器识别返修。相关离线159项通过，末次正则调整后定向28项及静态门禁通过。Einstein确认剩余测试harness动态端口TOCTOU P3；F2服务生命周期仍待实现，任务未完成。|
|v4.34.0|2026-11-22|Codex + Tesla|修复DEV042 F2第三轮复核的5项边界：跨chdir run-id argv扫描、effective UID、原始回执重放完整性、目录fsync屏障和F1历史format=1读取兼容；新run manifest format2绑定context SHA。状态机/F2定向258项和Ruff通过；最终返审待回，正式serve生命周期未接线，DEV042未完成。|
|v4.35.0|2026-11-22|Codex + Volta|修复DEV042 F2第四轮复核5项：有效UID与完整进程枚举、精确run marker/路径边界、启动门关闭时never_launched证明、封闭回执schema与时区时间戳、恢复块前驱SHA。263项定向测试、Ruff、compileall与diff检查通过；最新返审待回，serve生命周期未接线。|
|v4.36.0|2026-11-22|Codex + Pauli|处理DEV042 F2第五轮复核4项：macOS原始argv、含`=`的Linux路径、F1锁内最终快照复核及lsof stderr回归断言。定向265项和静态检查通过；最终只读复核P0–P3=0。serve生命周期仍未接线。|
|v4.37.0|2026-11-22|Codex|DEV042 F2首个serve接线片完成：持久endpoint context和run/process身份、启动登记闸门、Redis→API→Worker启动、Worker→API→Redis→PG关闭；不能证明停服时转manual并保留依赖。3项模拟serve生命周期测试覆盖正常停止、Redis启动失败及API停服不确定；F1/F2定向274项与Ruff/compile/diff检查通过。真实PG serve验收和本次接线独立复核仍待完成。|
|v4.38.0|2026-11-22|Codex + Aquinas（窄范围返审待回）|处理F2接线复审发现：pipe创建后再生成监督器argv，历史run以绑定endpoint context校验实际历史API端口，非review Worker放行后检查监督进程存活，并补FD部分分配失败清理。模拟serve集成扩展到非review Worker；279项F1/F2定向测试、Ruff、compileall、diff check通过。最终独立返审、真实PG serve与崩溃故障矩阵待完成。|
|v4.39.0|2026-11-22|Codex + Aquinas（末次返审待回）|补严历史endpoint context逐字段类型校验；启动身份探测异常后清理并证明监督进程组退出，未能证明则显式失败。281项F1/F2定向测试、Ruff、compileall、diff check通过；Aquinas窄范围只读复核无P0–P3且未运行测试。真实PG serve与崩溃故障矩阵待完成。|
|v4.40.0|2026-11-22|Codex + Hooke + Pascal + Maxwell + Ohm + Averroes（本切片最终只读复核P0–P3=0）|真实PG17普通serve/正常SIGTERM、Worker组SIGKILL清理、启动器SIGKILL后的manual接管与SHA绑定run-reconcile通过。修复孤儿非终态manifest、legacy format-1保护与held-gate回执重放；local_mvp/run_state 270项通过，Ruff、compileall、diff check通过。完整故障矩阵、DEV042整体最终返审和G验收仍待完成。|
|v4.41.0|2026-11-23|Codex + James（最终只读复核无阻塞发现）|接入异步PG liveness与关停前身份重核，修复TIME_WAIT端口误报并覆盖loopback/wildcard listener；保留依赖和有据可依的PG退出诊断。真实PG17正常SIGTERM、PG SIGKILL/同根恢复/run-reconcile通过；308项测试及静态检查通过。DEV042剩余故障矩阵、整体返审、G验收和首个可交付MVP仍未完成。|
|v4.42.0|2026-11-23|Codex + Hegel（回执/endpoint定向只读复核P0–P3=0）+ Sartre（只读梳理近限额测量方案）|修复run原子发布、reconcile中断重试、endpoint历史摘要漂移与migrate-restore全程30分钟deadline。302项受影响单测、同一PG17迁移根正常启动/API鉴权/合成账务resume/停机/重启1项集成通过；每行63MiB、2→8行比较2项通过，客户端峰值RSS 654.17→666.33MiB、耗时2.066→8.061秒。完整DEV042故障矩阵、最终返审、G签收与首个可交付MVP仍未完成。|

|v4.43.0|2026-11-23|Codex + Confucius + Curie（复审待回）|修复全diff终审3P1/4P2/2P3；308离线、7种真实PG17 deadline故障通过，E2E清理/代理7项回归通过；修复后同根PG17重开1项32.05s通过，独立复审继续，DEV042/MVP未完成。|

|v4.44.0|2026-11-23|Codex + Curie（复审待回）|继续处理两条PG清理取消路径、首配置写入和速度依赖测试；当前摘要以308项为准，302项保留为前轮证据，DEV042尚未签收。|

|v4.45.0|2026-11-23|Codex + Curie（末次复审待回）|补严PG本次启动所有权登记/身份匹配收回、内核argv空格路径和锁内失败回执；15种真实PG边界已有逐项通过证据，未关闭DEV042。|

|v4.46.0|2026-11-23|Codex + Curie（末次复审待回）|启动尝试、成功与完整身份分开；最后停库复核expected身份；3项真实PG所有权反例及360离线通过，其余15项经14项111.34s及补偿失败mock修正后1项8.64s通过，18种不同PG边界都有当前源码证据，DEV042/MVP未完成。|

|v4.47.0|2026-11-23|Codex + Curie（最后单项复审待回）|最后停机动作绑定登记PID：SIGINT fast shutdown并等待该身份退出，最后核验后替换PG反例通过，其余18种受影响PG用例复验中；DEV042/MVP未完成。|

|v4.48.0|2026-11-23|Codex + Curie（1P2开放）|保存DEV042阶段WIP；多项P1关闭，数字PID复用P2待直接子进程监督解决，不关闭DEV042或MVP；最后2项受影响PG21.50s通过。|

|v4.49.0|2026-11-23|Codex + Confucius（8项单测）+ Curie（待复审）|迁移PG改为直接前台子进程监督和保留未reap句柄；SIGINT-before-wait、并发/重复清理与异常reap状态有单测；9项真实PG17取消、启动竞争及同根替换边界通过。全19项矩阵、Curie复审和DEV042/MVP未完成。|

|v4.50.0|2026-11-23|Codex + Confucius（句柄测试）+ Curie（只读复审待回）|直接子进程句柄修复数字PID复用风险；8项新单测、368项相关离线和全19项PG17迁移矩阵通过。独立复审未回、DEV042/MVP未完成。|
|v4.51.0|2026-11-23|Codex + Confucius（12项句柄单测）+ Curie（最终只读复审待回）|修复READY同根替换竞态、SIGCHLD自动回收、finally入口SIGTERM及短暂空PID文件边界；owned PG统一使用唯一Unix socket端口。375项相关离线、22项PG17矩阵和5项READY/cleanup复验通过；Linux真机和Curie终审仍待，DEV042/MVP未完成.|
|v4.52.0|2026-11-23|Codex + Confucius（进程句柄单测）+ Hubble（DEV042独立只读复审进行中）|READY后同根pg_ctl restart替换实例改用隔离restart_port；pg_restore在首次连接前故障注入后，替代库对象数和准入状态不变。PID部分写入/中文目录解析、SIGCHLD作用域扩展到迁移命令最终status检查。六模块377项离线、完整24项PG17矩阵、Ruff lint/compileall通过；Linux真机与最终复审待完成。DEV042/MVP未签收。|

|v4.53.0|2026-11-23|Codex + Hubble（v0.63独立只读复审）|Hubble发现PG17 `postmaster.opts`程序路径含空格时解析失败及shell特殊字符未转义两项P2，并指出Ruff lint/format措辞需区分。修复精确PG17原行校验、restart命令路径/参数转义及换行拒绝；定向离线3项、PG17 `ready_replaced_target`和`spaces`用例2项通过。返修独立复审待回，完整矩阵不重复运行，DEV042/MVP未签收。|

|v4.54.0|2026-11-23|Codex（v0.65修复）+ Halley（`01a2084b-937c-7363-96a6-62779825b878`，返修前独立复审）|PG cleanup后恢复`postmaster.opts`到稳定5432，并拒绝覆盖未识别内容；修复历史Ruff措辞。4项离线定向及1项PG17真实迁移/双根重启用例通过；Halley返修复审待回，DEV042/MVP未签收。|

|v4.55.0|2026-11-23|Codex（v0.66修复）+ Halley（第二轮只读复审待回）|预登记原子写恢复意图，覆盖临时`postmaster.opts`替换前/后fsync失败；7项离线定向与PG17真实迁移后双根restart 1项通过。完整24项矩阵未重跑，Linux真机未验，DEV042/MVP未签收。|
|v4.56.0|2026-11-23|Codex + Halley（文档一致性窄复核，P0–P3=0）|修正上一复核快照滞后的v0.65/5项描述；当前四份文档统一为v0.66/7项离线与1项PG17.11 `spaces`回归。只读复核未运行测试；完整24项矩阵及Linux真机仍未验证，DEV042/MVP继续开放。|
|v4.57.0|2026-11-23|Codex + Mill（最新测试增量只读复核，P0–P3=0）|新增真实`serve()`启动门闩held期间sources Worker登记前后SIGKILL恢复的合成测试，macOS定向2项通过；Ruff/diff通过。Mill未编辑或运行测试；Linux真机和DEV042/MVP整体验收仍开放。|
|v4.58.0|2026-11-23|Codex + Beauvoir（M3范围只读审查）+ Pascal（DEV043独立代码复核进行中）|新增DEV043：从完成补采回执恢复原问题为可编辑草稿，显式聚焦但不自动发送；前端定向120项、类型检查和生产构建通过。Beauvoir只读审查建议保持零模型调用、精确网址与手动复问边界；Pascal最终代码复核待回。DEV042/MVP仍开放。|
|v4.59.0|2026-11-23|Codex + Pascal（DEV043返修后只读复核）|DEV043绑定完整补采supplement身份、无效草稿保持警示、显式展开会话历史核验；121项两文件定向测试与生产构建/typecheck通过，Pascal P0–P3=0。仅代码复核通过，M3整体、DEV042及MVP未签收。|
|v4.60.0|2026-11-24|Codex + Bernoulli（DEV042启动恢复返修最终只读复核）|postmaster.opts启动哨兵先快照原文件或缺失状态，spawn失败恢复旧状态；目录fsync失败可重试。8项离线、2项SIGCHLD spawn、PG17.11 `spaces`迁移1项和静态检查通过；Bernoulli复核P0–P3=0且未运行测试。未重跑完整24项矩阵，Linux真机未验证；DEV042/MVP未签收。|

|v4.61.0|2026-11-24|Codex + Hilbert（Linux workflow/PGDG最终只读复核待回）|DEV042测试运行器以安全标记根界定清理并处理pytest进程组；macOS/PG17.11的16项受影响回归与完整24项矩阵（150.73秒）通过，JUnit核验24唯一case/0 skipped。新增Ubuntu 24.04 Linux Actions workflow及避免覆盖apt源的PGDG安装逻辑；DEV042/MVP未签收。|
|v4.62.0|2026-11-24|Codex（状态与文档同步）+ Hilbert（v0.70与v0.71文档终检均P0–P3=0；v0.71修复CHANGELOG摘要P3）|确认DEV042 v0.70已推送至功能分支提交`20c47fc52b257f8c3bd4d6a79b833d932e94e4b9`；现有GitHub接口未提供Actions运行记录，Linux结果保持未核验，不宣称通过。DEV042/MVP仍未签收。|
|v4.63.0|2026-11-24|Codex（Linux run复核及失败诊断补强）|PR #42首轮Ubuntu 24.04矩阵11 passed/13 failed/192.72s；PG/pgvector/Redis与锁定环境安装通过。失败为预恢复catalog columns差异（271行，两侧inventory一致）；测试harness新增仅身份/字段标签/SHA的失败诊断，不输出原始字段值。根因待下次Linux run确认；DEV042/MVP保持开放。|
|v4.64.0|2026-11-24|Codex（Linux catalog根因修复）|Ubuntu run [45294531377](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45294531377)失败于11 passed/13 failed；安全诊断将271列差异定位到`attoptions`。引入仅排除内部`pg_attver`的catalog归一化，保留其它属性、FDW选项和行校验。DEV042/MVP未签收。|
|v4.65.0|2026-11-24|Codex + Jason（P1只读复核）|将`pg_attver`过滤从LIKE模式改为精确选项键比较，并增加相似用户键回归；16项catalog单测通过。Ubuntu run [45297495703](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45297495703)结束于22 passed/2 failed/224.45s；两项SQL006成功路径后置catalog检查失败。根因与返修见后续版本。|
|v4.66.0|2026-11-24|Codex（DEV042 v0.75修复与验证；Dalton只读复核发现P2）|run #7两个SQL006后置catalog失败在macOS/PG17.11复现为`attoptions` NULL/空数组表示差异。查询移除COALESCE，保留精确`pg_attver`键过滤；两个故障路径与27项catalog/delta单测通过。Dalton发现测试未执行生产SQL，返修见v4.67。|
|v4.67.0|2026-11-24|Codex（DEV042 v0.76测试覆盖修复）+ Dalton（最终只读复核P0–P3=0）|提取列catalog生产属性过滤SQL为共享表达式，并用PG17直接执行生产SQL，覆盖NULL、空数组、内部键、相似键和普通属性。PG17.11三个场景、27项catalog/delta测试、Ruff、py_compile和diff检查通过；独立复审关闭P2覆盖缺口。新Ubuntu 24项矩阵待推送后执行；DEV042/MVP保持开放。|
|v4.68.0|2026-11-24|Codex + Dalton（DEV042最终只读复核）|提交`785e552`的Ubuntu 24.04 push run 45302336392通过24项/194.26秒并由工作流核验24 unique/0 skipped；同SHA PR run 45302343400成功。Dalton P0–P3=0；DEV042已完成。PR #42仍Draft，M1–M9首个可交付MVP验收继续开放。|
|v4.69.0|2026-11-24|Codex|更新DEV042 Linux门禁完成后的阶段顺序；下一关是复用既有证据、只补未覆盖的FIRST-TRIAL M1–M9合成流程，保留用户签收、真实质量和权威尾账门槛。|
|v4.70.0|2026-11-24|Codex|记录DEV044的历史响应失效后补采回执恢复修复、16项前端回归与零模型调用模拟流程；M1–M9未覆盖项继续推进|
|v4.71.0|2026-11-24|Codex|同步DEV042当前分支Ubuntu 24项矩阵复验及DEV044 Draft PR证据；保持M1–M9用户验收、真实质量和完整尾账为开放门槛|
|v4.72.0|2026-11-24|Codex + Gibbs|记录DEV045历史核验并发锁修复；校正M1/M9 F2工程门禁已过与产品验收仍开放的区别|
|v4.73.0|2026-11-24|Codex|记录DEV046部分可答工程范围、PG事件触发器迁移及已完成的定向证据；独立复核与M1–M9验收仍开放|
|v4.74.0|2026-11-24|Codex|记录DEV046返修Turing首轮发现；focused Python 231项、UI 56项、PG选择8项通过，build/Ruff/diff检查通过；第二轮复核、真实模型质量与M1–M9验收仍开放|
|v4.75.0|2026-11-24|Codex + Lagrange + Helmholtz + Russell|返修Turing二审：SQL006审计与chat 003迁移证明分离；旧verified回执可保持恢复/中止，激活要求receipt绑定聊天证明并重验ledger、函数和行哈希。172项迁移/激活单测、旧002升级、迁移CLI端到端、SQL006行保全PG测试通过；partial引用/前端snapshot和文档边界修复。第三轮只读复核与完整MVP验收仍开放|
|v4.76.0|2026-11-24|Codex|更新DEV046任务票至v0.4并校正交付状态；同步第二轮返修证据和第三轮复核进行中，下一阶段仍是按M1–M9顺序处理未通过工程项，不重复已通过测试|
|v4.77.0|2026-11-24|Codex + Bohr + Dewey + Feynman + Huygens|修复DEV046第三轮迁移与契约问题；新增普通根显式chat升级命令，隔离PG17升级/幂等与旧002 tuple-row用例各1 passed，最新迁移activation/root guard 36 passed，客户端partial契约58 passed；准确区分历史测试和本轮未重跑范围。最终独立只读复核、真实模型质量及M1–M9验收仍开放|
|v4.78.0|2026-11-25|Codex · gpt-6-luna · session `01a0c21b-9bf6-70d3-9896-385321ddb39e` + Kepler只读复核 agent `01a20e4a-2477-7313-973b-a8dbf951de49`|修复旧activated receipt-v2/audit-v2在报告后正常聊天写入时续行绑定的覆盖缺口；补pending且`target_restore_hold_cleared=false`漂移拒绝负例，确认失败不变更receipt SHA。PG17端到端1 passed/37.04s，3项定向单测与静态检查通过；Kepler最终复核待回，DEV046/M1–M9及整体MVP仍开放|
|v4.79.0|2026-11-25|Codex · gpt-6-luna · session `01a0c21b-9bf6-70d3-9896-385321ddb39e` + Kepler只读复核 agent `01a20e4a-2477-7313-973b-a8dbf951de49`|修复chat audit marker摘要未与intent/当前marker绑定问题；两条篡改负例拒绝且receipt SHA不变。PG17端到端1 passed/37.28s、3项单测及静态检查通过；Kepler最终复核待回，PR #42仍Draft，DEV046/M1–M9开放|
|v4.80.0|2026-11-25|Codex · gpt-6-luna · session `01a0c21b-9bf6-70d3-9896-385321ddb39e` + Noether只读复核 `01a20ef8-a331-7913-bd43-13282e5e08a9` + Arendt Web实现 `01a20efc-06b1-7560-a275-08f1336ef9ad`|修复pending恢复前marker副作用、intent-only独立负例、单测fixture、普通启动聊天历史重哈希及Web partial正文校验。PG17端到端1 passed/37.94s、5项迁移单测、前端70项/build和静态检查通过；Noether的1 P1/3 P2/1 P3已返修，下一轮只读复核待回，PR #42仍Draft/MVP开放|
|v4.81.0|2026-11-25|Codex · gpt-6-luna · session `01a0c21b-9bf6-70d3-9896-385321ddb39e` + Aquinas只读复核 `01a20f1a-bbd0-7831-80d2-def881b2c1c8`；Socrates `01a20f2b-4538-7f00-9cba-6afd1cd340aa`派发后因usage limit无回执|修复旧receipt-v2硬退出后的PG接管、无chat报告时report-before-step顺序与准入保留、消费receipt journal前校验绑定activation report SHA。PG17端到端1 passed/43.20s、旧无报告恢复2 passed/31.10s、54项迁移单测与静态检查通过；PR #42保持Draft，MVP开放|
|v4.82.0|2026-11-25|Codex|同步DEV046提交`a160a72`的Ubuntu 24.04 Actions固定24-case迁移矩阵通过证据；独立终审、FIRST-TRIAL M1–M9与MVP验收仍开放|
|v4.83.0|2026-11-25|Codex + Maxwell|收口DEV046迁移恢复兼容性复核：receipt格式4证明摘要、入口/teardown smart shutdown、PG17连接竞态与195项单测；Maxwell P0–P3=0。M1–M9、真实模型质量、权威费用/删除尾账和用户验收保持开放|
|v4.84.0|2026-11-25|Codex|实现DEV047部分回答缺答项计划预览与手动草稿交接；API/Web定向回归和生产构建通过，无外部调用；MVP验收门槛不变|
|v4.85.0|2026-11-25|Codex + Laplace + Aristotle|完成DEV048主题创建采集模式与显式网页授权；来源API关闭时不留下授权；新增前后端/PG定向回归并经独立只读复核，初始概览与MVP验收仍开放|
|v4.86.0|2026-11-25|Codex + Laplace + Aristotle|按集成复核修复主题ID同意绑定、unknown重试冲突、单标签授权读回/撤销和编码host差异；定向UI回归通过，二轮只读复核及GitHub同步待完成|
|v4.87.0|2026-11-26|Codex + Linnaeus|关闭历史IDNA2003授权读回/撤销、特殊主题ID初始策略读取和TTL临界重绘缺陷；最终限定复核P0–P3=0，3文件175项回归、构建与diff检查通过|
|v4.88.0|2026-11-26|Codex + Newton|新增主题创建首采URL校验与页面内存交接，复用现有来源提交/恢复；修复重复首采P2和提示P3，Newton返修复核P0–P3=0；主题引导10项、来源51项和构建通过，仅合成闭环，无真实网络；R-008/M3保持开放|
|v4.89.0|2026-11-26|Codex|DEV050修复M8键盘skip-link与搜索/聊天异步焦点失焦；25项前端定向回归、类型检查/构建和本机模拟浏览器流程通过；独立复核与M8/M1–M9用户验收仍待完成|
|v4.90.0|2026-11-26|Codex|按首轮独立复核修复常驻live region与键盘焦点回归，增加请求挂起重复提交断言；Node24.22.2下25项测试和生产构建通过，最终独立复核待回；MVP与用户签收仍开放|
|v4.91.0|2026-11-26|Codex + Darwin|Darwin只读终审确认DEV050三项P2关闭、P0–P3=0；工程切片关闭，M8/M1–M9用户验收继续开放|
|v4.92.0|2026-11-26|Codex + Pauli（范围建议）+ Erdos（终审）|DEV051实现模拟候选到问题补采URL草稿的显式交接；定向18项、类型检查、构建和diff检查通过；Erdos复核P0–P3=0，R-008/M3整体仍开放|
|v4.93.0|2026-11-26|Codex · gpt-6-luna|DEV052实现渐进主题首轮概览合成路径；UI3项、Python2项、生产构建/diff通过。记录测试实际Node v23.11.0与仓库声明24.22.2的差异；独立复核待执行，集中研究/真实质量/M3及用户验收保持开放|
|v4.94.0|2026-11-26|Codex · gpt-6-luna + Chandrasekhar · gpt-6.2-sol|DEV052终审P0–P3=0并推送至Draft PR #42；最终UI10/69筛除、Python2/48筛除、生产构建/diff通过。记录Node版本差异及mock历史限制；R-008、M3与MVP整体仍开放|
|v4.95.0|2026-11-26|Codex · gpt-6-luna + Nash · gpt-6.2-sol medium|修复候选逐项反馈、普通模式误授权指引、首采超限及URL规范化状态；UI32/32、构建/diff通过，Nash终审P0–P3=0。临时PG+MockTransport浏览器完成全流程与持久历史读回；最新微调后未重跑PG套件或浏览器。零真实外发；R-008/M3/M1–M9仍开放|
|v4.96.0|2026-11-26|Codex · gpt-6-luna + Parfit · gpt-6.2-sol medium|DEV053诊断切片关闭，8项单测、隔离PG17同节点1项通过，Parfit终审P0–P3=0；quality-v2为最终报告。T-031仍红，不进行样本内阈值调参、不切换hybrid默认；首版整体未完成|
|v4.97.0|2026-11-26|Codex · gpt-6-luna|记录M1–M7模拟界面走查与正常重开持久读回，以及DEV054已实现但待定向验证/复核的合成答复拒答边界；不代表用户验收或真实回答质量通过|
|v4.98.0|2026-11-26|Codex · gpt-6-luna + Ptolemy只读复核 `01a2154a-0056-7063-a6bd-0039ccefae72`|记录M1–M7模拟走查及DEV054第三轮复核缺口；部分/分歧夹具改为严格白名单实现中，最新受影响验证和复核待回。M1–M7不代表用户签收，正式MVP仍开放|
|v4.99.0|2026-11-26|Codex · gpt-6-luna + Ptolemy只读复核 `01a2154a-0056-7063-a6bd-0039ccefae72`|DEV054将partial/conflict改为全部证据原文白名单，43项定向测试及静态检查通过；第四轮只读复核待回。T-031红灯与MVP整体未验收状态不变|
|v5.0.0|2026-11-26|Codex · gpt-6-luna + Ptolemy只读复核 `01a2154a-0056-7063-a6bd-0039ccefae72`|修复DEV054普通固定目录路径的关键词盲区并校正参与者记录；最终回归与第五轮复核待回，正式MVP仍开放|
|v5.1.0|2026-11-26|Codex · gpt-6-luna + Ptolemy只读复核 `01a2154a-0056-7063-a6bd-0039ccefae72`|普通目录问答纳入完整证据原文白名单；44项定向回归、Ruff/format/diff通过，第五轮独立复核待回。T-031和MVP整体仍开放|
|v5.2.0|2026-11-26|Codex · gpt-6-luna + Ptolemy只读复核 `01a2154a-0056-7063-a6bd-0039ccefae72`|DEV054工程切片通过，P0–P3=0；44项定向测试通过，概览两项未筛选/未重跑。T-031与MVP整体仍开放|
|v5.3.0|2026-11-26|Codex · gpt-6-luna|DEV056验证chat 004主题知识提案在隔离PG备份恢复与隐私删除中保持/清除正确，PG1项与FORMAT3目录/漂移17项通过；独立复核待执行，M9及MVP整体仍开放|
|v5.4.0|2026-11-26|Codex · gpt-6-luna|DEV056终审P0–P3=0并同步PR；DEV057新增本机init/backup/restore CLI合成端到端用例1 passed/6.32s，独立复核与PR同步待回。M9尾账/用户验收、T-031与MVP整体仍开放|
|v5.5.0|2026-11-26|Codex · gpt-6-luna + Ptolemy只读复核 `01a2154a-0056-7063-a6bd-0039ccefae72`|DEV057 CLI备份恢复与启动hold回归经独立终审P0–P3=0；PR同步待完成。M9正式用户恢复/尾账、T-031及MVP整体仍开放|
|v5.6.0|2026-11-26|Codex · gpt-6-luna|补记DEV057终态：提交f095d39已推送到PR #42并核实远端head；M9用户数据/尾账与T-031、MVP整体仍开放|
|v5.7.0|2026-11-26|Codex · gpt-6-luna|完成DEV057推送后续状态同步；PR head以GitHub当前状态为准，不在本文件固定自我变更的head SHA|
|v5.8.0|2026-11-26|Codex|DEV058修正检索空态来源/索引引导，新增1项UI回归并记录390/320px浏览器无溢出；M8整体及MVP用户验收仍开放|
|v5.9.0|2026-11-26|Codex|按DEV058首轮复核细化窄屏证据：390px记录视觉检查，320px另记录DOM越界检查；M8整体及MVP用户验收仍开放|
|v5.10.0|2026-11-26|Codex|按第二轮复核明确区分390px登录DOM/工作区截图视觉检查与320px登录页/工作区DOM越界列表检查；M8整体及MVP用户验收仍开放|
|v5.11.0|2026-11-26|Codex + Averroes|登记DEV058独立终审P0–P3=0及空态定向回归；保留R-076/T-076部分通过和M8/MVP用户验收开放|
|v5.12.0|2026-11-26|Codex|登记DEV059模型设置异步刷新竞态回归及代次保护；旧加载与撤权场景2项定向测试通过，进一步的乱序结果断言待补，T-077与M8/MVP仍开放|
|v5.13.0|2026-11-26|Codex + Bacon（返修复核）|增加乱序结果提交与撤权最终状态回归；3项定向测试、TypeScript及diff通过；最终终审与PR同步待完成|
|v5.14.0|2026-11-26|Codex + Locke|DEV059独立终审P0–P3=0；PR同步与T-077/M8/MVP用户验收仍开放|
|v5.15.0|2026-11-26|Codex|DEV059提交4ec2a03已同步Draft PR #42，GitHub head核验一致；T-077/M8/MVP用户验收仍开放|
|v5.16.0|2026-11-26|Codex + Einstein（只读问题定位）|DEV060定位并修复自动补采决定列表旧请求提前解除新加载状态；新增并发回归修复前失败、修复后通过1项，TypeScript/diff通过；独立终审与PR同步待完成|
|v5.17.0|2026-11-26|Codex + Lorentz + Euclid|补齐DEV060取消和完成态断言；定向回归/类型/diff通过，最终独立终审P0–P3=0；PR同步待完成|
|v5.18.0|2026-11-26|Codex|DEV060提交4872d4d已同步并在Draft PR #42核验；T-077/M8/MVP验收仍开放|
|v5.19.0|2026-11-26|Codex + Rawls|记录DEV061授权保存等待态回归及独立终审P0–P3=0；1项通过，TypeScript/diff通过；更正DEV060交付表中的过时PR待同步状态；记录T-031离线回放因MRR退化和无答案未改善而拒绝生产化；T-077/M8/MVP仍开放|
|v5.21.0|2026-11-27|Codex · gpt-6-luna + Ampere（独立终审）|DEV062首采跨主题恢复2项定向回归、TypeScript/生产构建/diff检查通过，复核P0–P3=0；实现commit bace24b已推送并核实于Draft PR #42；R-008/M3和MVP验收仍开放|
|v5.22.0|2026-11-27|Codex · gpt-6-luna + Popper · gpt-6.2-sol + Boole · gpt-6-luna（独立审查回执待补）|DEV063完成BGE-small/reranker真实本机候选评测，17条合成查询Recall@5/10=1.0、MRR@5最高1.0；两条无答案仍返回候选，T-031保持红。INT8转换资产缩小74.3%，但采样RSS约6.70GiB造成资源压力；新增4GiB RSS/5GiB磁盘持续门禁，INT8推理待磁盘恢复；生产FP32默认和整体MVP验收不变|
|v5.23.0|2026-11-27|Codex · gpt-6-luna；Boole · GPT-6 (Codex，独立复核)|按DEV063复核修复FP32/INT8 profile与manifest绑定、推理前完整文件SHA校验、下载15分钟/RSS/磁盘监控、量化器9GiB预检/4GiB RSS/2GiB聚合限额及watchdog高水位核验；50项回归、Ruff、compileall与diff通过。现有模型结果未重跑；INT8推理和新格式完整模型回执需9GiB空闲，生产FP32不变|
|v5.24.0|2026-11-27|Codex · gpt-6-luna；Boole · GPT-6 (Codex，第四轮复核)|补齐直接INT8评测入口9GiB预检及推理中磁盘检查；旧包装器拒绝INT8；修复量化器初始磁盘读取失败时可能遗留子进程；纠正small+rereanker下载门槛与当前磁盘记录。56项回归、Ruff、compileall和diff通过|
|v5.25.0|2026-11-27|Codex · gpt-6-luna；Boole · GPT-6 (Codex，第四轮终审)|补充推理期间磁盘下降调用链回归及布尔RSS收据拒绝；56项唯一相关回归与静态检查通过，Boole终审P0–P3=0、无回归；DEV-063仍部分完成|
|v5.26.0|2026-11-27|Codex · gpt-6-luna；Archimedes · 只读缺陷定位；Ramanujan · gpt-6.2-sol（独立终审）|DEV-064取消后台在途会话历史GET，拒绝迟到回执；返修后最终复核P0–P3=0；合成回归1 passed/15 skipped，TypeScript/diff通过；代码已同步Draft PR #42，MVP与T-077仍开放|
|v5.27.0|2026-11-27|Codex · gpt-6-luna；Avicenna · gpt-6.2-sol（只读定位）；Peirce · gpt-6.2-astra（独立终审）|DEV-065暂停模型设置页后台配置/授权GET并与保存/撤权POST隔离；5项定向回归、TypeScript/diff通过；两轮复核返修后P0–P3=0；代码提交e2dbdcf已推送Draft PR #42；DEV-064任务票head表述已校正；T-077与MVP仍开放|
|v5.28.0|2026-11-27|Codex · gpt-6-luna；Ohm · gpt-6.2-sol（只读定位）；Harvey · gpt-6.2-astra（独立复核）|DEV-066修复MemoryPanel后台GET与写后核对竞态；多轮复核返修含卸载期间隐藏门禁及严格本人更正版本识别；12项定向回归、TypeScript/diff通过；Harvey独立终审P0–P3=0；GitHub/BM同步待完成，T-077/MVP仍开放|
|v5.29.0|2026-11-27|Codex · gpt-6-luna|完成DEV-066代码提交b8314fe、PR #42推送及Basic Memory测试/需求/开发者记录同步至v1.47.0/v1.39.0/v1.196.0；PR仍open/Draft，T-077与MVP仍开放|
|v5.30.0|2026-11-27|Codex · gpt-6-luna；Wegener · model inherited（独立终审）|DEV-067补采后台读取取消/手动恢复与4项ResearchPanel、1项Workspace生产路径回归；研究测试112项此前全量通过，新增用例通过；TypeScript/diff通过；Wegener终审P0–P3=0，PR同步待完成|
|v5.31.0|2026-11-27|Codex · gpt-6-luna|DEV-067实现提交769c523已推送到Draft PR #42并同步PR描述；Basic Memory测试/需求/开发者记录已同步至v1.48.0/v1.40.0/v1.197.0；T-077/R-077与MVP仍开放|
|v5.32.0|2026-11-27|Codex · gpt-6-luna；Hooke · gpt-6.2-sol（独立终审）|DEV-068来源GET取消/恢复及并发跟进读取；6项定向回归、TypeScript/diff通过，终审P0–P3=0；代码提交274caf1与交付文档已推送PR #42并同步描述，Basic Memory测试/需求/参与记录v1.49.0/v1.41.0/v1.198.0；T-077/R-077/MVP仍开放|
|v5.33.0|2026-11-27|Codex · gpt-6-luna；Lovelace · gpt-6.2-sol；Copernicus · gpt-6.2-astra（独立终审）|DEV-069授权GET后台取消/显式恢复、POST隔离及隐藏期间本地文件准备取消；首轮P2/P3返修后最终6项定向回归、TypeScript/diff通过，终审P0–P3=0；T-077/R-077与MVP仍开放|
|v5.34.0|2026-11-27|Codex · gpt-6-luna；Lovelace · gpt-6.2-sol；Carver · gpt-6.2-astra（两轮独立终审）|DEV-070来源溯源详情GET后台取消/显式恢复、旧元数据清除与订阅前可见性同步；首轮P3返修后7项回归、TypeScript/diff通过，终审P0–P3=0；by-key GET及T-077/R-077、MVP仍开放|
|v5.35.0|2026-11-27|Codex · gpt-6-luna；James/Faraday/Dewey/Locke；Beauvoir · gpt-6-astra（最终终审）|DEV-071初次恢复by-key GET后台取消与显式核对；五轮复核返修后P0–P3=0，16项定向回归、TypeScript/diff通过；代码提交019bfe8已推送，R-077/T-077与整体MVP仍部分覆盖|
|v5.36.0|2026-11-27|Codex · gpt-6-luna|交叉校正DEV-070/071连续交付状态：by-key恢复GET已由DEV-071完成；其余R-077/T-077路径及整体MVP仍开放|
|v5.37.0|2026-11-27|Codex · gpt-6-luna；Carson · gpt-6-luna（独立只读复核）|补齐DEV-063 BGE-M3 INT8本机离线推理结果及资源回执；无答案筛选未通过、生产模型未审批。更正当前文档版本与历史版本记录不一致。|
|v5.38.0|2026-11-27|Codex · gpt-6-luna|明确复用既有INT8候选、没有重跑量化器，并同步精简锁定推理依赖清单。|
|v5.39.0|2026-11-27|Codex · gpt-6-luna；Godel · gpt-6.2-astra（首轮独立复核）|实现DEV-072手动by-key读取后台取消，补迟到回执与重查忙碌态交错回归；2项通过，首轮P2返修。|
|v5.40.0|2026-11-27|Codex · gpt-6-luna；Godel · gpt-6.2-astra（最终独立复核）|Godel确认DEV-072的P2并发回归与文档P3关闭、P0–P3=0；仅关闭本工程切片，T-077/R-077和MVP验收仍开放。|
|v5.41.0|2026-11-27|Codex · gpt-6-luna；Godel · gpt-6.2-astra（三轮独立只读复核）|DEV-073 TXT导入恢复GET后台取消/显式同key重查；2项定向回归、TypeScript/diff通过；最终P0–P3=0，仅关闭本工程切片。|
|v5.42.0|2026-11-27|Codex · gpt-6-luna；Godel · gpt-6.2-astra（最终独立只读复核）|DEV-074聊天页父级目录/config后台暂停与显式刷新；新增已选会话发送门禁迟到回执回归；5项定向回归、TypeScript/diff通过；最终P0–P3=0；MVP整体仍开放。|
|v5.43.0|2026-11-27|Codex · gpt-6-luna；Fermat · gpt-6.2-astra（最终独立只读复核）|DEV-075检索证据与实体关系POST只读查询后台暂停；新增已显示候选/核验原文/关系隐藏清理和输入保留回归，验证显式新检索不恢复旧关系；8 passed/34 skipped、TypeScript/diff通过；P0–P3=0；R-077/T-077及MVP仍开放。|
|v5.44.0|2026-11-27|Codex · gpt-6-luna；Meitner · gpt-6.2-sol（题集作者）；Confucius · gpt-6.2-astra（独立盲审）|DEV-076检索评测器双向空结果指标与v4合成留出集；盲审20/20通过，字符bigram基线Recall@5=1.0/MRR@5=0.9583但无答案空结果0/8、筛选失败；33项单测与静态检查通过；T-031和整体MVP仍开放。|
|v5.45.0|2026-11-27|Codex · gpt-6-luna；Meitner · gpt-6.2-sol（题集作者）；Confucius · gpt-6.2-astra（独立盲审）；Lorentz · gpt-6.2-astra（复核）|DEV-076复用本机INT8权重完成v4离线评测，新增watchdog显式数据集入口与CLI回归；3项既有watchdog用例与2项新增CLI回归、Ruff/diff通过；Recall@5/10=1.0、MRR@5=1.0、无答案空结果0/8、model_approval=false；质量筛选失败，T-031及整体MVP仍开放。|
|v5.46.0|2026-11-27|Codex · gpt-6-luna；Meitner · gpt-6.2-sol；Confucius · gpt-6.2-astra；Lorentz · gpt-6.2-astra（最终独立复核）|修正DEV-076任务票和v4 README的INT8评测状态，CLI参数化回归覆盖默认v3和显式v4路径，Lorentz终审P0–P3=0；质量门失败、T-031和整体MVP仍开放。|
|v5.47.0|2026-11-27|Codex · gpt-6-luna；Ohm · gpt-6.2-astra（缺口建议）|DEV-077正式渐进主题首采完成后开放可编辑概览问题入口；两项定向UI回归通过/93项按名跳过，TypeScript通过，准备动作不自动POST；独立复核待回，R-008/M3/T-031与整体MVP仍开放。|
|v5.48.0|2026-11-27|Codex · gpt-6-luna；Ohm · gpt-6.2-astra（缺口建议）；Ramanujan · gpt-6.2-astra（最终独立复核）|DEV-077正式首采恢复后可将概览问题填入可编辑输入框；准备阶段零响应POST，2项定向UI回归与TypeScript通过；最终P0–P3=0；仅关闭工程切片，R-008/M3/T-031和整体MVP仍开放。|
|v5.49.0|2026-11-27|Codex · gpt-6-luna|DEV-078在回答引用卡片显式重新核验当前快照原文，覆盖Unicode码点位置、来源版本错配与过期快照；后台清理；3项定向回归、TypeScript和diff检查通过；尚未独立复核，整体MVP仍开放。|
|v5.50.0|2026-11-27|Codex · gpt-6-luna；Dirac · gpt-6.2-astra（首轮复核）；Erdos · gpt-6.2-sol（最终复核进行中）|DEV-078返修首轮1项P1、2项P2、2项P3；6项定向回归、TypeScript和diff检查通过；最终复核待回，MVP仍开放。|
|v5.51.0|2026-11-27|Codex · gpt-6-luna；Erdos · gpt-6.2-sol（二轮复核）；Laplace · gpt-6.1-sol（三轮复核进行中）|DEV-078返修第二轮1项P2、4项P3；12项定向回归、TypeScript和diff检查通过；第三轮复核待回，MVP仍开放。|
|v5.52.0|2026-11-27|Codex · gpt-6-luna；Laplace · gpt-6.1-sol（最终独立复核）|DEV-078最终P0–P3=0；12项定向回归、TypeScript和diff检查通过；工程切片关闭，T-031/R-008/M3和整体MVP仍开放。|
|v5.53.0|2026-11-27|Codex · gpt-6-luna|DEV-078补记Vite生产构建通过；12项回归、TypeScript与diff检查结果不变，整体MVP仍开放。|
|v5.54.0|2026-11-27|Codex · gpt-6-luna|DEV-078交付提交16b2559已推送并核验于open/Draft PR #42；仅文档状态同步，未重跑代码测试；T-031与整体MVP仍开放。|
|v5.55.0|2026-11-27|Codex · gpt-6-luna；Copernicus · gpt-6-luna；Mendel · gpt-6-luna；Harvey · gpt-6-luna；Bohr · gpt-6-luna|DEV-079固定权重BGE-small/reranker在v4完成本机离线排名诊断；无答案候选非空8/8、未校准信号重叠；生成阶段未测，模型未批准。|
|v5.56.0|2026-11-28|Codex · gpt-6-luna；McClintock · gpt-6-luna（最终复核前返修）|补缓存挂载卷空间监控与经完整校验后复用HF权重符号链接；43项回归、Ruff和diff通过；T-031与MVP仍开放。|
|v5.57.0|2026-11-28|Codex · gpt-6-luna；McClintock · gpt-6-luna（最终独立复核）|DEV-079终审P0–P3=0，修复闭环并完成工程切片；T-031、R-008/M3和整体MVP验收仍开放。|
|v5.58.0|2026-11-28|Codex · gpt-6-luna|DEV-080增加受限Obsidian Markdown批量导入；更新文件夹过滤、相对路径身份、API扩展和容量边界说明；M2其他验收仍开放。|
|v5.59.0|2026-11-28|Codex · gpt-6-luna|根据独立复核改为不透明路径SHA-256 ID、修正完整快照超限提示并加入文件名控制字符校验；记录聚焦验证与验收限制。|
|v5.60.0|2026-11-28|Codex · gpt-6-luna；Kierkegaard · gpt-6.2-astra（二轮只读复核）|排除根目录过滤、C1校验、忽略数成功后清理及稳定ID断言返修；API 228项、前端20项通过，最终独立复核待回。|
|v5.61.0|2026-11-28|Codex · gpt-6-luna；Kierkegaard · gpt-6.2-astra；Halley · gpt-6.2-astra（最终只读复核）|修复恢复GET与迟到文件读取竞态并强化测试时序；API 228项、两文件20项/最终单文件9项、TypeScript/Ruff/diff通过，终审P0–P3=0；原生浏览器验收仍待用户。|
|v5.62.0|2026-11-28|Codex · gpt-6-luna|DEV-080提交e753880已推送PR #42并确认远端head一致；维持open/Draft，不合并，不重跑测试。|
|v5.63.0|2026-11-28|Codex · gpt-6-luna；Carver · gpt-6.2-astra（实现）；Nietzsche · gpt-6-luna（首轮复核）；Herschel · gpt-6-luna（二轮复核）；Kepler · gpt-6.2-astra（三轮复核）|DEV-081引用点击定位与前三轮问题记录；最终返修复核与PR同步待完成，整体MVP仍开放。|
|v5.64.0|2026-11-28|Codex · gpt-6-luna；Pasteur · gpt-6.2-astra（未返回结论）|DEV-081第三轮返修状态快照；当时记录42项回归、TypeScript/diff通过，后续复核发现仍需修正；保留此历史版本记录。|
|v5.65.0|2026-11-28|Codex · gpt-6-luna；Pauli；Turing；Zeno · gpt-6.1-sol（high）|DEV-081修复异快照/残缺schema顺序、HTTP错误正文超时状态、键盘焦点和迟到回执覆盖；聊天46项、API 16项、旧快照回归1项通过，TypeScript/diff通过；Zeno终审P0–P3=0。浏览器/读屏与整体MVP验收仍开放。|
|v5.66.0|2026-11-28|Codex · gpt-6-luna|DEV-081提交db2b88c已推送并核实为PR #42最新head；仅记录交付状态，未重跑测试。PR保持open/Draft，浏览器/读屏和整体MVP验收仍开放。|
|v5.67.0|2026-11-28|Codex · gpt-6-luna；Chandrasekhar · gpt-6.2-astra（实现）；Kuhn/Darwin/Singer · gpt-6.2-astra（返修复核）；Huygens · gpt-6.1-sol（最终终审）|DEV-082明确时刻引文检查跨层交付；核心28项、PG/API历史/SSE 1项、客户端2项定向回归及静态检查通过，Huygens盲审6/6、P0–P3=0。T-031与整体MVP仍开放。|
|v5.68.0|2026-11-28|Codex · gpt-6-luna|DEV-083按首轮复核意见重跑并记录新run证据：本机合成上传、索引、dense检索和当前证据resolve通过；聊天模型未配置且创建会话禁用。无外部网页采集/provider调用；T-031、语音和MVP整体验收仍开放。|
|v5.69.0|2026-11-28|Codex · gpt-6-luna；Rawls（二轮文档复核，模型未留存）；Codex · gpt-6-luna（返修）|按DEV-083二审修正停机措辞、移回v5.32历史行并说明无法核实的历史缺号；完整复核待回，MVP仍开放。|
|v5.70.0|2026-11-28|Codex · gpt-6-luna；Rawls · agent `01a220e5-1343-7f51-b0a9-9646b3f5c784`（最终只读复核；模型未留存）|DEV-083二审返修终审P0–P3=0；仅同步文档终审，不重跑浏览器或代码测试；T-031与MVP仍开放。|
|v5.71.0|2026-11-28|Codex · gpt-6-luna；Sartre、Epicurus、Newton（独立复核）|DEV-084地点时刻绑定修复，97项定向测试与静态检查通过；三轮finding已返修，Newton最终P0–P3=0；T-031与整体MVP仍开放。|
|v5.72.0|2026-11-28|Codex · gpt-6-luna|DEV-085初次同步排名/拒答指标边界及未测状态；终版复核、测试和修复记录随后记入v5.73.0|
|v5.73.0|2026-11-28|Codex · gpt-6-luna；Ampere · gpt-6.2-astra（独立终审）|DEV-085完成评测语义分层；66项定向测试、Ruff/diff通过；独立终审P0–P3=0；T-031答案质量与整体MVP仍开放|
|v5.74.0|2026-11-28|Codex · gpt-6-luna|DEV-085实现提交7ca664d推送至open/Draft PR #42；保留此前v5.72/v5.73修订轨迹|
|v5.75.0|2026-11-28|Codex · gpt-6-luna|记录DEV-086模拟usage误标修复及真实验证边界；独立复核与PR推送待确认|
|v5.76.0|2026-11-28|Codex · gpt-6-luna；Euler · gpt-6.2-astra|DEV-086返修后独立终审P0–P3=0，定向测试/生产构建/diff通过；修复后浏览器端到端仍未完成|
|v5.77.0|2026-11-28|Codex · gpt-6-luna；Euler · gpt-6.2-astra|DEV-086实现提交9a28202已推送至open/Draft PR #42；E2E限制及T-031/整体MVP未关闭状态保留|
|v5.78.0|2026-11-28|Codex · gpt-6-luna；Einstein · gpt-6.2-astra（设计只读评议）；Boyle · gpt-6.2-astra（首轮独立复核）|DEV-087新增8项定向测试；首审5项finding已修，8/8与12/12负控CLI、Ruff、compileall、diff通过；最终复核/PR同步待完成，T-031/MVP仍开放|
|v5.79.0|2026-11-28|Codex · gpt-6-luna；Einstein · gpt-6.2-astra；Boyle · gpt-6.2-astra；Descartes · gpt-6.2-sol；Tesla · gpt-5.6-sol|DEV-087返修终审P2报告文件权限问题，新增安全回归；逐题criteria表述、测试计数与人工标签边界校正；安全回归及复核/PR同步待完成|
|v5.80.0|2026-11-28|Codex · gpt-6-luna；Einstein · gpt-6.2-astra；Boyle · gpt-6.2-astra；Descartes · gpt-6.2-sol；Tesla · gpt-5.6-sol；Sagan · gpt-6.2-astra（用量限制，未完成复核）|DEV-087安全输出改为私有暂存和原子发布；后续测试11 passed、Ruff/compileall/diff及CLI负控通过，最终独立复核待Noether完成|
|v5.81.0|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol（发现P2，返修确认待回）|DEV-087稳健处理孤立Unicode代理项，维持无效回答分母；12项定向测试、静态检查、正常mock负控CLI通过；MVP/T-031仍开放|
|v5.82.0|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol（最终返修复核）|Noether确认Unicode分母P2已关闭；12项测试与CLI由Codex实跑通过，当前仅待Basic Memory/GitHub同步；T-031和整体MVP仍开放|
|v5.83.0|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol|DEV-087工程切片已推送open/Draft PR #42；提交496d8c2经GitHub核实为head；测试与语义质量边界不变，T-031/MVP仍开放|
|v5.84.0|2026-11-29|Codex · gpt-6-luna|DEV-088补齐部分回答展示文本/缺答项与回执SHA绑定；仅新增合成定向回归，T-031和MVP仍开放|
|v5.85.0|2026-11-29|Codex · gpt-6-luna|补录DEV-086修复后本机合成浏览器验收通过及临时环境清理；未调用provider，T-031和整体MVP仍开放|
|v5.87.0|2026-11-29|Codex · gpt-6-luna|DEV-089首版本机合成整合走查及上传受理后旧文件框修复；单项定向回归通过，MockTransport/零provider/零实际费用；T-031与M1–M9仍开放|
|v5.88.0|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol（实现返审）|DEV-090 criteria v2逐子问-事实映射、q08/q14修订、q19歧义排除；首轮实现复核发现review待办与v1标签问题|
|v5.89.0|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol（返审发现P2/P3）|review-v3排除q19于人工pending/完成门禁，v1拒绝ambiguous；17项定向测试、静态检查和负控通过|
|v5.89.1|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol（最终只读复核）|Noether确认DEV-090返修完成，P0–P3=0；T-031及M1–M9仍开放|
|v5.89.2|2026-11-29|Codex · gpt-6-luna|DEV-090提交83bf893已推送并核实为open/Draft PR #42当前head；T-031及M1–M9仍开放|
|v5.90.0|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（首轮返修复核）|DEV-091聚焦测试、干净检出幂等运行及安全探针通过，等待第二轮独立复核；T-031及M1–M9仍开放|
|v5.91.0|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第二轮返修复核）|DEV-091修复8项首/二轮finding；12项聚焦测试、omit=optional干净检出/幂等及Vite写入边界探针通过，等待最终独立复核；T-031及M1–M9仍开放|
|v5.92.0|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第三轮返修复核）|DEV-091修复前3轮10项finding；14项聚焦测试、旧dist清洁重建与旧回执失效隔离验证通过；T-031及M1–M9仍开放|
|v5.93.0|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第四、五轮返修复核）|DEV-091修复dist/.npmrc、平台optional包局部损坏和大小写变体文件检查；23项聚焦测试、清洁重建与损坏依赖恢复实跑通过；T-031及M1–M9仍开放|
|v5.94.0|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第六轮返修复核）|DEV-091覆盖大写PUBLIC/.NPMRC路径，平台包权限位纳入完整性回执；25项测试与隔离重装恢复通过；T-031及M1–M9仍开放|
|v5.95.0|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第七轮最终窄范围终审）|DEV-091工程切片完成，终审P0–P3=0；临时工作树已清理；整体T-031/M1–M9仍开放|
|v5.96.0|2026-11-29|Codex · gpt-6-luna|DEV-092从全新checkout完成临时模拟浏览器端到端及引用核验；mock usage/费用非真实值，T-031/M1–M9仍开放|
|v5.97.0|2026-11-29|Codex · gpt-6-luna；Lovelace · gpt-6.2-sol（只读复核）|更正DEV-092检索来源为固定夹具向量而非BGE-M3运行；补充分支、文件与原始证据留存边界；T-031/M1–M9仍开放|
|v5.98.0|2026-11-29|Codex · gpt-6-luna；Galileo · gpt-6.2-astra/high（独立只读复核及回执复查）|DEV-093补齐个人记忆跨主题/会话、更正/忘记与历史保留的合成PG17证据；终审P0–P3=0，真实模型语义和M1–M9用户验收仍开放|
|v5.99.0|2026-11-29|Codex · gpt-6-luna；Parfit · 独立只读复核（返修复核中）|DEV-094完成PDF页码工程链路和历史PDF不可用提示返修；定向测试/构建通过，最终独立复核待回执，T-031/M1–M9仍开放|
|v6.0.0|2026-11-29|Codex · gpt-6-luna；Parfit · 独立只读复核（最终返审）|DEV-094终审P0/P1/P2=0、P3=1；记录来源历史增长后的查询性能实测条件，不新增迁移；T-031/M1–M9仍开放|
|v6.1.0|2026-11-29|Codex · gpt-6-luna；Avicenna · 独立只读复核（待回执）|DEV-095将零候选回答的原问题转入人工补采草稿；点击无写请求，定向UI/TypeScript/生产构建通过；只推进M3交互切片，整体MVP仍开放|
|v6.2.0|2026-11-29|Codex · gpt-6-luna；Averroes · 独立返修复核|DEV-095补齐成功GET确认门控和首次渲染回归；8项定向UI、构建/diff通过；最终P0–P3=0，等待GitHub同步；M3/R-008及M1–M9仍开放|
|v6.3.0|2026-11-29|Codex · gpt-6-luna；Averroes · 独立返修复核|DEV-095实现提交38865cf已推送并核实为open/Draft PR #42 head；终审P0–P3=0，M3/R-008及整体MVP仍开放|
|v6.4.0|2026-11-29|Codex · gpt-6-luna；Hypatia、Hooke · 独立只读复核（前两轮）|DEV-096加入补采查询建议值并保留手动预览/编辑门禁；返修两项P3、通过4项UI回归与构建，最终复核和PR同步待完成；MVP仍开放|
|v6.5.0|2026-11-29|Codex · gpt-6-luna；Hilbert · 独立只读复核（终审）|DEV-096最终P0–P3=0；4项定向UI、TypeScript/Vite构建和diff检查通过；GitHub与Basic Memory同步待完成，MVP仍开放|
|v6.6.0|2026-11-29|Codex · gpt-6-luna|DEV-096 GitHub/Basic Memory收尾完成；M1–M9仍开放|
|v6.7.0|2026-11-29|Codex · gpt-6-luna|DEV-097恢复激活工程切片：50项定向测试、Ruff和隔离PG17端到端通过；独立复核/外部尾账/M9验收仍开放|
|v6.8.0|2026-11-29|Codex · gpt-6-luna；Wegener · 返审中|修复DEV-097两项P2，验证7项CLI及PG17残留PG恢复重试端到端；等待复核，M1–M9仍开放|
|v6.9.0|2026-11-29|Codex · gpt-6-luna；Wegener · 独立返审|返审P0–P3=0；7项CLI和PG17恢复测试通过，真实SIGKILL未注入，M1–M9仍开放|

## DEV-075 — 检索证据与实体关系查询后台暂停

- `SearchPanel` 的 `/search`、`/evidence/resolve`、`/evidence/relations` 和 `EntityRelations` 的 `/relations/explore` 均为携带JSON请求体的POST只读查询。隐藏页面时取消请求并隔离迟到成功/失败；清除候选、已核验原文、关系、错误和忙碌态，同时保留输入。
- 可见性监听注册后立即同步当前状态，避免订阅时序造成前台表单保持禁用。回到前台不自动请求；用户显式搜索/查询后才恢复，新的搜索清除旧候选关系。
- 返修后定向选择器8 passed/34 skipped；Client TypeScript和`git diff --check`通过。Fermat最终独立只读复核P0–P3=0，未编辑、未运行测试。
- 仅合成UI/API，无真实模型/provider/网站请求、用户资料或费用；未跑全量、生产构建或浏览器。本工程切片关闭；R-077/T-077、M8与整体MVP仍开放。任务票：[DEV-075](tasks/DEV-075.md)。

## DEV-074 — 聊天页父级目录与模型配置读取后台暂停

- `ChatPanel` 的会话目录和 `/v1/chat/config` GET 分别使用可取消读取生命周期；初始隐藏跳过读取，页面隐藏时取消并使迟到回执失效，回到前台不自动重读，用户显式刷新才同时恢复核对。
- 目录重查失败继续锁定旧会话列表；只有成功取得并验证新快照才解锁。配置未核验时已选会话发送禁用。创建 POST不随隐藏取消或重发，未知创建 ID保留。`ChatConversation`子级历史/SSE不在本票范围。
- 最终定向回归5 passed/21 skipped，Client TypeScript与`git diff --check`通过。Godel独立只读终审P0–P3=0，确认首轮配置迟到回执发送门禁P2已由已选会话回归关闭；复核者未编辑或运行测试。
- 仅合成UI/API，无模型/provider/网站调用、用户资料或费用；未跑全量、生产构建或浏览器。本工程切片关闭；T-077/R-077、M8和整体MVP仍开放。任务票：[DEV-074](tasks/DEV-074.md)。

## DEV-073 — TXT导入恢复查询的后台取消与显式重查

- 恢复 GET 使用专用可取消读取通道；页面隐藏时取消本轮读取并使迟到回执失效，不清除原 key、不重发或取消提交 POST。回到前台不会自动查询，用户显式用同一 topic/key 重查。
- 合成回归覆盖迟到成功/失败与显式重试交错，断言原 topic/key URL、busy 锁和无 POST；最终2 passed/4 skipped。客户端TypeScript与`git diff --check`通过。Godel三轮只读复核返修后最终P0–P3=0，未编辑或运行测试。
- 仅合成UI/API，无真实资料、模型/provider、外站调用或费用。本工程切片关闭；R-077/T-077、M8和整体MVP仍开放。任务票：[DEV-073](tasks/DEV-073.md)。

## DEV-072 — 手动恢复key查询的后台取消与显式重试

- 手动 `/collections/by-key/{key}` GET使用独立读取通道；页面隐藏时取消请求、使迟到成功/失败失效、清除旧job/错误/提示并释放查询忙碌态。pending key和已知task身份保持不变。
- 回前台不自动GET，显示原key仍待显式核对；用户点击后才重试。隐藏时按钮禁用；不改变初次自动恢复、采集/上传/取消POST语义。
- 两条合成回归覆盖隐藏后的迟到成功/失败，并在旧回执迟到时保持新一轮显式查询pending；2 passed/75 deselected。客户端TypeScript与`git diff --check`通过。Godel最终只读复核确认首轮P2并发覆盖与文档P3关闭，P0–P3=0；复核者未编辑代码或重跑测试。
- 仅合成UI/API，无真实资料、模型/provider、外站调用或费用。本工程切片关闭；T-077/R-077、M8和整体MVP仍开放。任务票：[DEV-072](tasks/DEV-072.md)。

## DEV-071 — 初次采集恢复GET后台取消与显式核对

- 初次隐藏不发by-key GET；读取中隐藏仅取消专用GET、清除该读取展示状态、忽略迟到回执。返回前台不自动重读，提示用原key显式查询。
- 对pending key B保持锁定；B终态后仍显示初次key A供显式恢复。已知task ID和topic scope在写入状态前校验；普通手动恢复锁不因初次fallback例外退化，错误文案匹配实际锁状态。隐藏GET不会取消在途POST。
- 聚焦回归16 passed/59 deselected；客户端TypeScript与`git diff --check`通过。五轮只读复核返修后，Beauvoir最终P0–P3=0。仅合成UI/API；未跑完整套件、生产构建或真实浏览器。
- 代码提交[019bfe8](https://github.com/RicheTB/voice-knowledge-assistant/commit/019bfe89db9ea0f8218d53060d3911582be431a7)已推送到[Draft PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)。任务票：[DEV-071](tasks/DEV-071.md)。仅关闭本票；T-077/R-077与MVP验收仍开放。

## DEV-070 — 来源溯源详情GET后台取消与显式恢复

- `SourceProvenance`只在用户点击时读取来源元数据。页面隐藏后取消在途GET、清除标题/地址/旧错误和加载态；即使fetch忽略AbortSignal，迟到成功/失败也不会更新界面。
- 回到前台不自动重读并显示明确提示。另覆盖首次隐藏渲染后、visibility监听安装前恢复可见的次序：初始化同步显示手动重读提示且GET仍为0，用户点击后才请求。
- 返修后聚焦回归选择器：7 passed/62 deselected；TypeScript `tsc --noEmit`、`git diff --check`通过。Carver首轮发现P3，修复后第二轮终审P0–P3=0；复核者只读、未运行测试。
- 仅合成UI/API；未运行全量测试、生产构建或真实浏览器。SourcePanel首次恢复by-key GET、T-077/R-077及整体MVP仍开放。任务票：[DEV-070](tasks/DEV-070.md)。

## DEV-069 — 来源采集授权读取的后台取消与显式恢复

- `collection-policy` GET使用专用读取通道，保存/撤销POST独立运行。切后台会取消授权GET、清除授权快照并丢弃排队刷新；初次隐藏不请求，回到前台不自动重读。只有显式刷新GET成功后才恢复采集和授权修改。
- 切后台时取消本地文件准备，释放忙碌态并提示重新提交。即使保存的FileReader回调迟到，旧提交不会生成恢复key或发出上传POST；授权GET失败/迟到错误也不能覆盖新授权状态。
- 返修后的定向回归6 passed/58 skipped；TypeScript `tsc --noEmit`与`git diff --check`通过。Copernicus最终静态复核P0–P3=0，未编辑文件或运行测试。合成数据；没有模型/provider/外站请求、用户资料或费用。未运行生产构建/浏览器验收。
- DEV-069只关闭来源授权GET与本地准备上传的可见性切片；SourcePanel溯源详情GET与初始恢复by-key后台行为仍待处理，R-077/T-077及整体MVP仍开放。任务票：[DEV-069](tasks/DEV-069.md)。

## DEV-068 — 来源目录后台取消与显式恢复

- `Workspace.loadSources()`专用GET在页面隐藏时取消，清空旧快照并拒绝迟到回执；初始隐藏不请求，回前台显式“刷新来源”后才恢复。来源未核对时完整导入与来源移除保持锁定，移除POST使用独立通道。
- 显式恢复GET期间发生索引完成通知会排队补读，第一份可能陈旧的回执不会解锁导入/移除；补读成功后使用新来源快照。打开隐私页会清空材料UI，保留因隐藏已要求的手动刷新；正常前台隐私页往返返回资料视图时重新读取。
- 定向命令（apps/client）：`npm exec --yes --package=node@24.22.2 -- node node_modules/vitest/vitest.mjs run src/workspace-experience.test.tsx -t 'hidden Workspace does not read|source-list reads cancel on hide|a source change during explicit recovery|returning from privacy settings|privacy navigation preserves manual refresh|hiding the page cancels source reads' --reporter=dot` — 6 passed/5 skipped。TypeScript `tsc --noEmit`、`git diff --check`通过。Hooke（gpt-6.2-sol，agent `01a219d3-7372-7092-a65e-9326956d9356`）最终静态复核P0–P3=0，未改文件或运行测试。
- 代码提交[274caf1](https://github.com/RicheTB/voice-knowledge-assistant/commit/274caf182895bf762081f527cc81b02ef4ab0d70)已推送，PR #42保持open/Draft/base main，远端head与该提交一致，描述已更新。Basic Memory测试/需求/参与记录分别为v1.49.0/v1.41.0/v1.198.0。仅本机合成UI/API；无模型/provider/外站调用、用户资料或费用。没有运行生产构建或浏览器验收。任务票：[DEV-068](tasks/DEV-068.md)。T-077/R-077与整体MVP仍开放。

## DEV-067 — 后台暂停自动补采读取

- ResearchPanel把策略、来源授权、最近决定和单响应决定GET与授权保存PUT、取消POST隔离。页面隐藏时取消独立GET、拒绝迟到回执并清理过期结果；初次隐藏不读取，回到前台不自动重读，需分别显式刷新策略/最近决定或单响应决定。
- Workspace持有的回放来源授权GET也会在页面隐藏时取消并清除旧快照；再次刷新才重读。修复React未跟踪`document.hidden`导致前台刷新按钮仍禁用的问题。
- 回归覆盖ResearchPanel隐藏打开、三个挂起GET被取消并拒绝迟到结果、隐藏期间PUT继续且不触发核对、响应详情GET取消/手动恢复；另由Workspace→ResearchPanel实际父级刷新路径覆盖回放授权GET取消与手动恢复。研究文件原112项此前全量通过；新增用例及4项相关回归通过，Workspace生产路径定向回归1 passed/4 skipped；TypeScript和diff检查通过。Wegener独立终审P0–P3=0。T-077/R-077和整体MVP仍开放。
- 无模型/provider/外站调用、用户资料或费用；未运行Vite生产构建或真实浏览器验收。任务票：[DEV-067](tasks/DEV-067.md)。

## DEV-066 — 后台暂停记忆列表读取

- MemoryPanel 的主题/个人记忆 GET 与保存/忘记 POST 分别使用独立请求通道。任意隐藏周期取消在途读取、使迟到回执失效并清空旧列表；隐藏期间不启动初始读取或写后核对，回前台不自动重读。
- 只有显式“刷新记忆”成功后才恢复编辑/删除门禁；隐藏期间的POST保持运行。写请求由父级持有，保存或忘记等待回执与核对期间禁用范围切换，避免卸载取消POST。
- 多轮独立审查发现旧列表删除、POST自动核对、切范围中止POST、跨范围刷新门禁、草稿/CAS、StrictMode、卸载期间后台隐藏漏记，以及错配写入回执推进草稿版本等竞态，均已返修。12 passed/10 skipped；TypeScript与diff检查通过；Harvey终审P0–P3=0。代码提交[b8314fe](https://github.com/RicheTB/voice-knowledge-assistant/commit/b8314feca948c63c8b67486ad16101fcec7485ec)已推送Draft PR #42；Basic Memory记录已同步。无全套测试/生产构建、模型/provider/外站调用、用户资料或费用。任务票：[DEV-066](tasks/DEV-066.md)。

## DEV-065 — 后台暂停模型设置读取

- ChatSettings 将 /v1/chat/config 与当前主题 /model-policy 的 GET 放入独立读取通道。页面隐藏时取消在途读取并拒绝迟到回执；隐藏期间不启动GET，恢复前台不自动重读，显式刷新才再次成对核对。
- 保存授权、撤权及账本核对POST与读取分开。隐藏不取消POST、不释放写入忙碌态；已排队的自动刷新会在隐藏时清除。未知写入回执阻止之后的自动核对回调清除警告，用户显式刷新成功才解除锁定。
- 五条受影响回归通过（含一条既有授权保存等待态回归，24 skipped）；TypeScript与diff检查通过。Peirce两轮只读复核后的最终结果P0–P3=0。没有全量测试/生产构建、模型/provider/外站调用、用户资料或费用。代码提交[e2dbdcf](https://github.com/RicheTB/voice-knowledge-assistant/commit/e2dbdcf3681b826727a75eec43ca88d9778851db)已推送Draft PR #42；T-077/R-077和MVP整体验收仍开放。任务票：[DEV-065](tasks/DEV-065.md)。

## DEV-064 — 后台暂停在途会话历史读取

- ChatConversation 隐藏时取消独立 `historyRequests` 并释放 `historyBusy`；请求代次阻止迟到内容写回，首次历史未恢复前发送保持禁用。
- 隐藏时仅在有在途历史读取时显示暂停提示；返回前台不自动发起GET，手动刷新会清除提示；页面初始处于后台时也不启动历史请求。SSE/回答状态继续使用现有显式核验提示。
- `chat-read-recovery.test.tsx` 新增 deferred 合成回归，模拟 fetch 忽略 abort，并核对迟到内容、发送锁定、无自动重读、显式恢复及提示清除；1 passed/15 skipped。TypeScript `tsc --noEmit` 与 `git diff --check`通过；未运行全量套件或生产构建。
- Ramanujan终审P0–P3=0。返修覆盖暂停提示误报/提示残留、`historyBusyRef`收尾和默认折叠导致提示不可见；复核者只读、未编辑或测试。代码提交[461028e](https://github.com/RicheTB/voice-knowledge-assistant/commit/461028e1c5a70018da11ba21fa1718d47ba4aa7c)已推送至Draft PR #42，PR保持open/Draft、base `main`。
- 只处理客户端历史GET，不改变写入/会话持久化或审计语义；无模型/provider/外站请求、用户资料或费用。T-077/M8/MVP整体验收仍开放。任务票：[DEV-064](tasks/DEV-064.md)。

## DEV-063 — 检索候选模型对照（有限评测完成；生产选型未批准）

- 固定17条`chinese-smoke-v3`合成查询及官方模型revision。本机BGE-small粗排Recall@5/10均1.0、MRR@5=.9556；reranker-base重排后Recall@5/10仍1.0、MRR@5=1.0。17.08秒，watchdog采样峰值RSS 2,335,686,656 bytes。FP32基线复用既有结果，不重跑。
- INT8本机Apple M4 arm64 CPU：模型加载1.160s，18文档编码1.224s（14.70文档/s），暖查询p95=0.1003s，评测墙钟3.972s，采样RSS峰值1,689,845,760 bytes；watchdog总墙钟4.256s、采样峰值1,689,976,832 bytes，前后可用磁盘约10.24GiB。
- 三个已运行的候选路径中，无答案题均返回候选（0/2空结果）；T-031保持未通过。17条合成查询不能证明真实主题表现、答案忠实度或引用质量，不构成生产模型审批。
- BGE-M3 QInt8动态per-channel资产587,023,534 bytes（原FP32资产2,284,696,739 bytes，减少74.31%）。复用既有候选，未重跑修正后的量化器；六个文件size/SHA及manifest SHA=2de903160eef39d0cf80f0e873752e175db958206487a2d01623f9450fcc7783均核验通过。实际INT8推理Recall@5/10=1.0、MRR@5=.8889、无答案空结果0/2；筛选因no-answer未通过，model_approval=false。
- 本地详细结果：evals/dev063-model-candidates-v1/README.md、small-reranker-result.json、small-reranker-watch.json、bge-m3-int8-quantization.json、bge-m3-int8-result.json、bge-m3-int8-watch.json；INT8结果SHA256 46e41c0ab4216e334f47667b42abde0fea26537bb7498b9fca9aa20e4e05720e，watchdog回执绑定。固定题集为chinese-smoke-v3；推理子进程使用离线环境变量、本机ONNX CPU且provider_inference_calls=0。隔离环境从PyPI下载锁定wheel；没有系统级抓包/网络审计，因此不声称系统层零网络。
- 独立审查发现的精度绑定、资产重验、下载资源、量化聚合/子进程清理、旧入口与直接INT8入口门槛均已修复；56项唯一相关pytest、Ruff、compileall、diff通过，Boole第四轮终审P0–P3=0。Carson对本次结果复算无误，P0/P1=0；其P2文档状态滞后和P3网络审计边界已在DEV-063 v0.6.1与本计划中修正。

## DEV-062 — 首采跨主题恢复

- 首次浅采集提交后遇到未知回执，恢复key现在由登录期间的Session按topic ID保存。切到主题B不调用主题A的key；返回A时只读复用现有by-key GET，恢复完成后可继续准备概览问题。退出或401卸载Session后key清除，不使用Web Storage。
- 合成A→B→A回归2 passed/16 skipped；`npm run build`中的TypeScript检查与Vite生产构建通过，`git diff --check`通过。Ampere独立终审P0–P3=0。提交[bace24b](https://github.com/RicheTB/voice-knowledge-assistant/commit/bace24b1f6fec9600f1cff58e628d0fa0c258664)已推送并在[Draft PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)核实。没有真实网站/模型调用或费用。R-008/M3与整体MVP仍开放。任务票：[DEV-062](docs/tasks/DEV-062.md)。
