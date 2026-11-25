Warning: truncated output (original token count: 18277)
Total output lines: 457

# 版本记录

## DEV052 — 渐进主题首轮概览模拟闭环（工程切片关闭；R-008/M3整体仍开放）

- 模拟试用可从固定目录选最多3个候选进入渐进主题首采草稿；每次候选选择都会清除同意状态。建题不采集，用户仍需复核并显式启动首采。
- 普通首次浅采集完成并索引后，试用界面才提供“准备主题概览问题”；只切到聊天并预填可编辑草稿。创建/选择会话后需由用户显式发送，模型配置、数据范围、预算、响应持久化和恢复沿用现有 Chat 门禁。Worker完成不会暗中发起模型调用。
- `trial_support` 对固定概览问题仅从当前最多3个唯一、有chunk ID的证据块生成带引用模拟摘录；无可引证内容时拒答。试用仍用MockTransport，不访问真实模型或网站。该 fixture 不证明语义质量、自动研究或真实外发行为。
- 最终定向UI回归10项通过（69项筛除）；模拟回答Python回归2项通过（48项筛除）；客户端TypeScript检查与Vite生产构建、`git diff --check`通过。实际Node为23.11.0，而仓库声明24.22.2。
- Chandrasekhar最终只读复核P0–P3=0。模拟对话历史重读使用新客户端与前端mock；未重跑PostgreSQL持久层。无真实网址、模型/供应商调用、密钥或费用；PR #42仍为Draft，未合并。
- 普通首采完成提示此前嵌在问题补采专属分支，现改为所有已完成采集共用提示。

## DEV051 — 问题补采接入本机模拟目录（工程切片关闭；M3整体仍开放）

- 在模拟试用的“问题补采”中复用固定目录候选预览；选中候选只把规范网址追加到补采草稿，保留原问题、缺口类型及既有网址。
- 重复候选、无效网址、末尾空行或达到五个网址时均可安全处理；仅模拟试用显示入口，正式界面不展示该候选目录。按独立复核意见修复尾部空行追加与补齐未授权门禁断言。
- 预览和选择不提交补采。仍须当前精确主机授权、有效期、请求/耗时上限，并由用户显式点击提交；未知提交继续按原恢复 key 核验。
- Node 24.22.2 下 trial-discovery.test.tsx 18项通过，TypeScript检查和Vite生产构建通过，git diff --check通过。Erdos最终只读复核P0–P3=0。无真实网站、模型、供应商请求或费用；M3整体和用户验收仍开放。

## DEV050 — M8核心流程键盘焦点与结果播报（工程切片关闭；M8用户签收待完成）

- 修复跳至工作区链接只滚动却让焦点退回 `body`；登录页和主题工作区主区可接收焦点，并显示可见焦点环。
- 检索和聊天的异步提交期间保留提交按钮焦点；聊天问题输入在处理中只读，提交按钮通过 `aria-disabled` 报告锁定且保留 Tab 顺序，原有状态守卫继续拦截重复提交。检索使用常驻空 live region，并在进行中/完成后更新 `role=status` 文本。
- 独立复核后补强自动化：`@testing-library/user-event` 驱动 Tab/Enter/Space，覆盖 skip/brand 链接焦点、后续 Tab 落点，以及 Search/Chat 请求挂起期间的重复键盘提交（都断言请求数仍为1）。仅增加 devDependency。
- 真实模拟浏览器验证键盘登录、选主题、检索并继续浏览候选；聊天模拟响应后焦点仍留在发送按钮，固定位置校验拒答作为模拟质量限制记录。无真实模型/网站/供应商调用。
- Node 24.22.2：三个相关测试文件25项通过，TypeScript检查与Vite生产构建通过；`git diff --check`通过。Darwin独立只读终审确认三项返修有效，P0–P3=0；DEV050工程切片关闭，M8整体与用户签收仍开放。

## DEV049 — 主题首次浅采集入口（切片完成；整体 R-008 仍开放）

- 渐进模式建主题时可选列出 1–3 个首采 HTTPS URL；前端校验来源 ID 唯一且 URL 主机逐个匹配本次精确授权。URL 不进入 `POST /topics`，创建仍只保存主题和授权。
- 创建后把 URL 草稿带入资料页。用户复核并点击“开始首次浅采集”后，才提交现有 URL 采集任务；沿用逐重定向授权检查、恢复 key 与任务轮询，最多 20 请求 / 10 分钟，不搜索、不爬链。
- 完整 Web 合成闭环：主题创建/预填阶段只有一次 topic POST；明确点击后才出现 collection POST；unknown回执恢复和主题切换不会重新显示首采。没有真实网址或模型请求。`topic-onboarding.test.tsx` 10 passed，`source.test.tsx` 51 passed（两文件61项）；TypeScript/生产构建通过。Newton返修只读复核P0–P3=0；M3/R-008完整验收仍开放。

## DEV048 — 主题创建模式与渐进网页授权（最终限定复核通过；Draft PR #42）

- 新主题可选仅本机或 progressive。旧 `{topic_id,name}` 请求继续默认本机；渐进模式需明确同意、1–20个规范化唯一精确主机与1–86400秒TTL，主题/名称/新策略在同一事务提交。
- progressive 仅保存范围，不抓取、不搜索、不入队；用户之后仍需提交指定HTTPS URL。若来源API关闭，请求在repository写入前被拒绝；同ID同名重放不会更新、恢复或扩大已有授权。没有schema迁移。
- Web创建表单校验host、TTL、主题ID绑定同意；修改范围/期限/主题ID后都要重新确认。未知提交只有ID与NFC规范化名称都匹配才自动打开；名称冲突保留草稿。打开主题时直接显示服务端保存的有效授权；旧单标签host授权可读/撤销，编码host拒绝，授权读失败会在折叠面板外显示。
- 最终返修兼容可由Python IDNA2003往返的历史A-label（含`xn--lsa.example`），同时继续拒绝无效标签；刷新版本用`Map`隔离`constructor`等合法主题ID；补采面板在策略读取恰逢TTL到期时安排即时重绘。3个前端文件定向回归175 passed，TypeScript/生产构建和diff检查通过；Linnaeus限定复核P0–P3=0。
- 前序阶段Codex主工作树API 32 passed，Laplace隔离PG17.11选定5项通过（实现者回执）；topic-onboarding 8 passed、source/session等选择性测试与后端Ruff/build证据见DEV048任务票，属于各自阶段，不与本轮175项相加。Aristotle第一轮完整集成复核报告的3个P2/2个P3均已返修；Linnaeus最终限定复核本轮三个新增边界缺陷P0–P3=0。
- 仅合成数据；无真实模型/网页/供应商调用或费用。R-008首轮概览、集中研究、M3整体及M1–M9用户验收仍开放；PR #42保持Draft。

## DEV047 — 部分回答缺答项的手动补采交接（实现与定向验证完成，Draft PR #42）

- `supplement-plan` 只读端点现在也能将当前已校验的1–5条缺答子问题逐字投影为 `missing_evidence` 步骤。Web在预览/选择时再次读取，并绑定响应状态、原问题、回答、缺答列表、引用、快照、上下文版本和 `context_limited`；异常变化转为 `invalid_response` 并清除旧回答。原冲突核对流程保持两步兼容。
- 选择缺答项仅打开普通手动补采草稿，预填问题与缺口类型；网址为空，未增加网络/模型调用、持久计划、schema或自动任务。
- API新回归1 passed；Web新增交接/失效边界和原冲突路径定向复验6 passed，13项中7项未选；客户端typecheck和生产构建、Ruff通过。Linnaeus首审发现3项P2/1项P3，已返修；测试断言补强后最终只读复核确认P0–P3=0。
- DEV047不关闭M3/M4，也不实现开放语义研究、答案质量检查或知识整理；PR #42继续保持Draft。

## DEV046 — 部分可答工程实现（Draft PR #42，未发布）

- 增加 `partially_answered` 结构化状态；服务端要求有效assessment、可验证引用、锁定原问题中的缺证子串及非空有效snapshot；位置陈述不通过时保守降级。
- 历史、恢复快照和SSE事件附带同一缺证说明。`migrate-sql006`只审计SQL006变更；之后必须显式运行receipt绑定的`migrate-chat`并生成`migration-chat-audit.json`，校验完整ledger、触发器函数和聊天数据哈希保全。激活报告绑定该证明并重验live状态；旧verified SQL006回执仍可用于安全恢复/中止。003只更新事件触发器，不改表结构或重写001/002。
- Turing首轮及二审发现均已返修。第三轮返修恢复旧activation-report-v1的续跑/激活兼容；migrate-chat在DB提交前私有fsync迁移意图，重试绑定原始账本与聊天数据摘要并拒绝错误重采样；普通0.38根新增migrate-chat-local，要求inspect、显式root与baseline hash确认、无其他DB客户端并锁定chat数据。隔离PG17本机002→003保全/幂等用例和旧002 tuple-row升级用例各1 passed；迁移activation/root guard 36 passed；客户端partial契约58 passed。DEV046保持in_progress，待最终独立只读复核。此前172迁移单测、receipt绑定迁移CLI端到端、SQL006保全及服务端141项均为既有回执，不代表本轮重跑。均为合成数据；真实模型语义质量和整体MVP验收仍开放。
- DEV046 v0.7.0：Herschel新一轮只读复核后的返修补上旧激活报告所需聊天迁移证明、已激活根schema与可变聊天数据的校验边界，并修复激活账单冻结事务被helper rollback撤销的问题。新增4项定向单测通过；隔离PG17迁移/激活端到端1 passed/36.18s，验证账单冻结与授权停用已持久化，并验证激活后新增聊天行可幂等复查。Ruff、py_compile、diff检查通过。Carson修复partial空正文边界，Epicurus补DEV042操作顺序。最终独立复核待完成；合成数据，无模型/网站调用或费用。
- DEV046 v0.8.0：本地复审发现chat账本已是目标版本、但缺迁移报告/intent时，`migrate-chat-local`会在恢复数据库准入前提前返回；改为验证后沿统一路径恢复初始准入。精确隔离PG17回归1 passed。…13277 tokens truncated…测同一官方Range成功。开始有界恢复，固定模型/门禁不变，不覆盖旧失败报告。

## v0.5.1 — 2026-11-04 — DEV-004草稿交付登记

- 仅修改`docs/tasks/DEV-004.md`和本文件；包版本仍0.5.0。登记实现80dd304远端SHA、草稿PR2、basic-book参与索引v1.6.0及全局版本回读。任务仍blocked，真实模型NOT_RUN，不把GitHub同步当验收完成。

## v0.5.0 — 2026-11-04 — DEV-004本地模型评测工具（待真实推理验收）

- 主Codex实现固定BGE-M3 ONNX CPU profile、显式CLI与watchdog；Linnaeus实现本地资产校验；Huygens修复顺序下载器；Beauvoir三轮只读复核工具PASS。实际ID/返工/签收边界见DEV-004与basic-book共享参与索引。
- 采用可选embedding依赖组，默认API/Worker不下载或加载模型。固定官方revision、资产hash、NFC/512tokens不截断、1024维；报告不覆盖、假编码器不伪造真实成绩，model_approval始终false。
- 主319离线测试通过5.44秒；独立319通过5.17秒，ruff/52文件格式通过；0.5.0 sdist/wheel与无可选依赖的安装CLI验证通过。正式权重三次下载未完成，最后900秒截止停止；6小资产校验/tokenizer预检通过，真实推理及资源质量NOT_RUN，本票blocked，禁止标完成。
- 首审修复FIFO/receipt覆盖/partial/截止；二审修复清单双读和watchdog异常缺回执。临时Range原型及其测试撤出交付，保留失败记录；未作为已解决通用方案发布。
- 新增：`docs/tasks/DEV-004.md`、`packages/core/vka_core/{model_assets,embedding_eval}.py`、`scripts/{download_bge_m3,benchmark_bge_m3}.py`、`tests/{test_model_assets,test_model_download,test_embedding_eval,test_bge_supervisor}.py`、`evals/bge-m3-cpu-v1/{README.md,assets.json,download.json,transfer-status.json}`。
- 修改：`pyproject.toml`、`uv.lock`、`README.md`、`CONTRIBUTING.md`、`packages/README.md`、`tests/README.md`、`CHANGELOG.md`。模型/缓存/凭证不提交。无数据库迁移，revert或回DEV003可恢复，保留失败证据。
- 同步既有DEV-001～003分支并经[PR #1](https://github.com/RicheTB/voice-knowledge-assistant/pull/1)合并；本机仓库局部SSH443实测恢复传输，保留严格host key检查，GitHub CI尚未配置。

## v0.4.1 — 2026-11-04 — DEV-003验收收口

- 修改 `docs/tasks/DEV-003.md` 与本文件：登记独立三轮语义复验PASS、119离线测试与安装CLI验证、实现提交03134fb及basic-book参与索引/全局版本回读，关闭任务。
- 仅文档收口，软件包仍0.4.0。词法工程预筛FAIL、真实embedding未测、代码未推送边界保持；下一票优先BGE-M3本机实测。

## v0.4.0 — 2026-11-04 — DEV-003 TXT导入与中文检索评测

- 主Codex实现严格证据/排名校验、Recall/MRR/无答案指标及CLI；Schrodinger（gpt-6.1-sol）实现TXT导入/自测；Bacon（gpt-6-luna）创作合成题集；Nietzsche（gpt-6-astra）独立复核代码、评分和gold。ID/真实回执见DEV-003和basic-book参与索引。
- TXT限额/归一化/offset/来源相关ID/非普通文件拒绝，JSON独占写入；无PG/外呼。评分绑定题集字节hash，严格拒绝重复/未知/缺失ID；无答案分母分开，不自动批准模型。
- 保留v1/v2未通过独立语义审核的题集与baseline；主Codex修订v3两题，独立复验PASS；清理v2/v3 README复制残留并明确历史状态。17题/18段/3合成文档。v3实际词法Recall@5=0.933333、MRR=0.9、无答案空结果率0，预筛FAIL；不是embedding实测。
- 主测试119离线通过、独立安装CLI smoke与复算通过，1既有弃用告警；最终独立复验PASS，完整过程见任务票。PG代码未变，不以本票重复声明PG新验收。
- 新文件：`docs/tasks/DEV-003.md`、`packages/core/vka_core/{text_import,retrieval_eval,eval_cli}.py`、`tests/{test_text_import,test_retrieval_eval}.py`、`scripts/smoke_retrieval.py`、`evals/chinese-smoke-v1/{dataset.json,README.md,baseline.json}`、`evals/chinese-smoke-v2/{dataset.json,README.md,baseline.json}`、`evals/chinese-smoke-v3/{dataset.json,README.md,baseline.json}`。
- 修改：`pyproject.toml`、`uv.lock`、`README.md`、`packages/README.md`、`tests/README.md`、`CHANGELOG.md`。依赖无新增，包版本0.4.0；basic-book文件/版本审计见任务票。
- 回滚：停止命令并保留任务分支，可切回DEV-002或revert实现提交；无数据库迁移。旧题集/基线不覆盖，私人导入结果禁止提交。

## v0.3.1 — 2026-11-04 — DEV-002验收收口

- 修改 `docs/tasks/DEV-002.md` 与本文件：登记最终53离线+31PG、独立复验PASS、实现提交与basic-book参与索引回读，关闭任务。
- 仅文档收口，软件包仍v0.3.0。记录谁开发、谁实际测试、谁独立签收及未验证边界；不将引用他人结果冒充本人实测。

## v0.3.0 — 2026-11-04 — DEV-002 PostgreSQL noop队列

- 主Codex冻结契约、接入CLI/Worker、搭隔离PG环境；Chandrasekhar（gpt-6.1-sol）实现Repository/SQL/25项集成；Mendel（gpt-6-astra）独立复核及4项边界补测。完整调用ID和证据见DEV-002票及basic-book开发者与任务参与记录。
- 新增显式带校验和的事务迁移、幂等enqueue、SKIP LOCKED领取、token/租约完成及续租、取消、有限到期恢复；事件同事务。仅noop无用户正文或供应商外呼，不替代业务权限/预算。
- 显式VKA_DATABASE_URL及--queue开启；不完整DSN在连接前拒绝，避免libpq默用已有数据库。3秒连接/2秒锁/5秒语句限制；日志不输出DSN。
- 新文件：`docs/tasks/DEV-002.md`、`packages/core/vka_core/{queue,queue_cli}.py`、`packages/core/vka_core/sql/001_queue.sql`、`scripts/test_pg_queue.py`、`tests/test_queue_cli.py`、`tests/integration/{conftest,test_queue,test_queue_cli,test_queue_review}.py`。
- 修改：`.env.example`、`AGENTS.md`、`README.md`、`CHANGELOG.md`、`apps/worker/{README.md,vka_worker/main.py}`、`infra/README.md`、`packages/README.md`、`packages/core/vka_core/config.py`、`pyproject.toml`、`tests/README.md`、`uv.lock`。
- 主Codex最终53离线+31真实PG通过，重启保留任务/事件；Mendel独立26定向+31PG通过。已有PG17程序创建0700私有socket/禁TCP临时集群，测试后清理；未修改既有数据库/系统服务。新版wheel在无dev环境验证源码/SQL哈希，独立复验PASS；其余边界见票据。
- 保留默认离线Worker；无ResearchTask业务API、计费授权、长任务心跳/SSE。回退代码前停止Worker，保留数据；不提供DROP/down清库。正式迁移升级必须新增版本。

## v0.2.1 — 2026-11-04 — DEV-001验收收口

- Codex依据独立复验PASS关闭DEV-001；修改 `docs/tasks/DEV-001.md` 与本文件，登记实现提交、进程清理、非阻塞风险和下一票。不改变v0.2.0软件包版本或代码。
- 本地交付已保存；GitHub SSH只读核验超时，尚未推送；后续先核验再同步，不强推。

## v0.2.0 — 2026-11-04 — DEV-001 后端离线基础模块

- Codex统筹与API/共享配置实现；Boole（gpt-6.1-sol）实现Worker；Carver（gpt-6-astra）独立复核。任务状态、回执与复验见 `docs/tasks/DEV-001.md`。
- 增加FastAPI live/ready、离线Worker单次运行与信号退出、共用VKA_/.env配置、Python版本与uv依赖锁；无真实业务外呼。
- 独立复核发现并修复畸形.env静默降级、极小间隔忙循环；测试41项通过，真实loopback HTTP/console启动与关闭验证通过，sdist/wheel构建通过。保留1条上游测试客户端弃用告警。
- 新文件：`pyproject.toml`、`uv.lock`、`.python-version`、`.env.example`、`packages/core/vka_core/{__init__,config}.py`、`apps/api/vka_api/{__init__,main}.py`、`apps/worker/vka_worker/{__init__,main}.py`、`tests/{conftest,test_api,test_config,test_worker}.py`、`scripts/smoke_backend.py`、`docs/tasks/DEV-001.md`。
- 修改：`AGENTS.md`、`ARCHITECTURE.md`、`CONTRIBUTING.md`、`README.md`、`CHANGELOG.md`、`apps/api/README.md`、`apps/worker/README.md`、`packages/README.md`、`tests/README.md`。明确统一Codex协作、操作说明与产品未实现边界；basic-book同步文件及版本见任务票。
- 未交付Web、PG持久队列、采集或RAG；API ready明确product_ready=false。开发首次基线为macOS arm64/Python3.11.16，其他平台未实测。
- 回滚：停止本票进程，保留任务分支后切回初始化main；合并后用revert此功能提交回退。无业务数据迁移，不清理用户数据或全局环境。

## v0.1.0 — 2026-09-23 — 仓库初始化

- 实际执行成员：Codex；依据用户授权创建GitHub项目，采用一个私有monorepo。
- 新增项目与架构入口、开发协作规范、小任务/交接模板、安全忽略规则与编辑格式。
- 实际文件：`README.md`、`ARCHITECTURE.md`、`AGENTS.md`、`CONTRIBUTING.md`、`TASK_TEMPLATE.md`、`CHANGELOG.md`、`.gitignore`、`.editorconfig`。
- 新增职责入口：`apps/client/README.md`、`apps/api/README.md`、`apps/worker/README.md`、`packages/README.md`、`infra/README.md`、`tests/README.md`。
- 模块目录已建立，但尚无业务代码、依赖锁或运行入口；未开展模型调用、产品测试、部署或成员派发。
- 验证范围：初始化文本、内部链接和敏感文件忽略规则；远端提交与可见性以实际核验结果为准，不把文档版本当发布标签。
- 回滚边界：后续通过新提交修正初始化文件；不删除用户仓库，不强推覆盖历史。

## 文档补充 DEV033 — 2026-11-06

- basic-book新增逐模块需求/测试清单，分开工程、真实基础设施、真实语义与用户验收；逐项映射和历史证据不伪造全量通过。
- 补齐docs/MVP-ACCEPTANCE.md缺失入口。运行时仍0.30.0，无依赖/schema变更；本票仅盘点证据，不重新运行旧异常生命周期测试。
