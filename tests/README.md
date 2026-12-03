# 测试入口

DEV-093（M5个人记忆生命周期）：`tests/integration/test_grounded_chat_pg.py::test_profile_memory_lifecycle_across_topics_and_conversations`通过`uv run --locked --offline --group dev python scripts/test_pg_queue.py --pytest-node tests/integration/test_grounded_chat_pg.py::test_profile_memory_lifecycle_across_topics_and_conversations --pytest-timeout 240`在隔离PostgreSQL 17集群运行；前端范围/授权说明断言在`apps/client/src/memory.test.tsx`。精确回执和局限见`docs/tasks/DEV-093.md`。

DEV048（最终限定复核通过；Draft PR #42）：`tests/test_workspace_routes.py`覆盖主题默认本机/渐进授权、授权未启用时拒绝且不写入、精确host/consent边界；`tests/integration/test_workspace_pg.py`覆盖策略同事务、幂等重放不拓宽权限、失败回滚且不入队。`apps/client/src/topic-onboarding.test.tsx`验证主题ID变更撤销同意、unknown ID/name冲突保留草稿、主机规范化、默认本地、服务关闭提示及建主题无采集POST；`apps/client/src/session.test.tsx`验证unknown创建读回服务器授权和`constructor`主题ID的初始策略读取；`apps/client/src/source.test.tsx`验证单标签/IDNA2003历史授权可读撤销、编码host拒绝及策略面板边界；`apps/client/src/research.test.tsx`验证TTL恰逢render/effect交界仍关闭保存。最终限定复核后3个前端文件175 passed，TypeScript/生产构建与diff检查通过。准确证据见`docs/tasks/DEV-048.md`。

DEV047（完成）：`tests/test_chat_routes.py::test_supplement_plan_carries_partial_answer_gaps_verbatim`验证API只读返回当前部分回答中逐字校验过的缺答项；`apps/client/src/supplement-plan.test.tsx`验证响应绑定、二次GET及进入missing_evidence手动草稿时网址留空、无POST。完整证据见`docs/tasks/DEV-047.md`。

DEV041（v0.38.0，2026-11-20）：持久化显式关系的定向回归为 `tests/test_evidence_relations.py`、`test_local_search.py`、`test_index_lifecycle.py`、`test_vector_store.py`、`test_search_routes.py` 与相关前端组件测试。最终本地回执为546 Python用例、2个隔离PostgreSQL 17集成用例、27个实体关系前端用例；Ruff通过。数据为合成，不代表真实模型质量。实际命令与独立复核限制见`docs/tasks/DEV-041.md`及`evals/persistent-relations-v1/README.md`。

DEV009（v0.10.0，2026-11-04）：新增local_search失败/容量测试、search_routes严格输入/白名单测试、当前快照真实PG测试，以及Wegener独立48离线/13PG故障用例。原有函数/类AST语义相同；测试归属见docs/tasks/DEV-009.md。实际模型链路：

```sh
PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py \
  --search-report /absolute/new-search-report.json \
  --model-root /absolute/models/bge-m3-5617a9f \
  --assets /absolute/evals/bge-m3-cpu-v1/assets.json
```

--search-report与CLI/HTTP导入报告互斥，需新文件；运行全PG回归后再实际HTTP上传、固定模型Worker/查询、resolve、两次PG重启和删除后409。全部使用自建0700集群及合成资料。模型监督/Worker测试需要ps读取自建子进程RSS，受限沙箱会返回monitor_failed；不得把这种环境失败改成伪成功。直接.venv工具可避免uv自动重建触网，包另外`uv build --offline`验证。精确结果/失败日志见evals/http-search-v1。

v0.2.0（2026-11-04，Codex）：新增配置/API/Worker基础测试，未覆盖产品RAG。

根目录 `uv run --locked pytest`。测试隔离VKA_配置和当前目录，不读取个人.env；Worker用实际安装包启动子进程，验证单次运行、非法配置和信号退出。`scripts/smoke_backend.py`单独验证真实HTTP/console入口与关闭，需要loopback监听权限。

当前Starlette对httpx TestClient产生一条弃用warning，保留可见并记录后续迁移；不掩盖为测试失败或零告警。任务票记录真实版本与通过数，PG/Redis/模型测试不得以本套替代。

DEV-002（v0.3.0，2026-11-04，Codex）：新增tests/integration真实PG并发/事务/恢复测试及CLI闭环。独立运行pytest时未指定scratch集群会skip，必须另跑scripts/test_pg_queue.py才能计集成通过。纯离线命令可用 `uv run --locked pytest --ignore=tests/integration`。

DEV-003（v0.4.0）：新增TXT输入/Unicode/identity/CLI保护测试和指标手算/分母/hash/坏run/gold结构校验。合成gold正确性仍需独立语义审核，pytest全绿不等于标注通过。scripts/smoke_retrieval.py验证安装后的两个入口及排名复算；不需要数据库、模型或网络。

DEV-004（v0.5.0，2026-11-04，Codex）：资产路径/普通文件/大小/hash、下载超时/短EOF/磁盘/发布保护、token/向量/排名与清单同次读取、watchdog异常和回执测试均不加载真实模型。运行`uv run --locked --group embedding pytest --ignore=tests/integration`；真实模型需另跑evals/bge-m3-cpu-v1/README.md中的受监控命令。开发者与独立故障注入证据见DEV-004，不能用离线通过数代替真实质量。可选组可能改变测试客户端告警表现，默认组的既有告警未因此声明修复。

DEV-005（v0.6.0，2026-11-04，Codex）：test_vector_store验证有界输入，test_vector_store_pg覆盖真实pgvector/事务/隔离/版本/CAS/删除，test_vector_cli_pg执行安装CLI闭环。集成测试仍只在标记临时集群运行；未设置PGTEST_DSN时skip不算通过。同名测试曾造成默认导入冲突，PG文件已单独命名，不要求全局import-mode变更。

`scripts/test_pg_queue.py --vector-batch evals/pgvector-smoke-v1/encoded-corpus.json --vector-report /absolute/new-report.json`执行全部隔离PG测试、真实18证据/17查询向量与内存排名比较、重启及删除复验，最后关闭并清理自己的临时集群。合成坐标测试和真实BGE向量证据分开，实际回执以DEV-005票为准。

DEV005最终验收：438离线/68真实PG；`test_vector_smoke.py`覆盖冻结产物证据绑定、重复ID、优化模式检查与副作用保留；真实CLI用例覆盖已提交但输出失败及幂等回执恢复。独立测试归属和原始证据见DEV-005票。

DEV-006（v0.7.0，2026-11-04，Codex）：新增index生命周期/CLI离线和实际PG测试，覆盖迁移升级、并发CAS/ABA、提交失败、旧读者/删除、过期/硬截止/容量。主最终601离线/88真实PG通过；新增Mencius五项实际advisory/PgSleep过期回归，独立证据与测试时点以DEV006票为准。上面真实向量命令增加`--lifecycle-report /absolute/new-lifecycle.json`，验证切换、双代读者、真实重启和删除；父目录须已存在。发布包在无dev/embedding组独立环境核对所有源码和SQL资源hash、命令入口。

DEV-007（v0.8.0，2026-11-04，Codex）：导入快照/CLI、监督子进程/Worker离线及真实PG原子发布/停止/租约回滚测试。主完整679离线、117PG通过；最后监控两行调整后78针对性通过，独立6回归+78针对性PASS；命令在evals/import-pipeline-v1/README，真实smoke选项为`--import-report 新路径 --model-root 本地路径 --assets 固定清单`。默认测试不下载模型；监督测试需要观察自建子进程RSS（ps）。两轮六个独立失败、监控竞态及返修证据保留，不以主回归替代签收。


DEV008（v0.9.0，2026-11-04，Codex）：test_local_http覆盖配置/ASGI认证与资源边界、断开后容量保留、离线默认和事件循环响应；test_import_routes覆盖严格解析/作用域/错误与回执；test_import_http_pg在真实临时数据库验证幂等、取消、提交后回执丢失与恢复。PG harness新增--http-import-report，与--import-report互斥；实际loopback API和固定模型报告见evals/http-import-v1。无model下载/费用，失败与通过分开保存。


DEV010（v0.11.0，2026-11-04，Codex）：1732离线、158真实PG、4Redis及38步实际HTTP/模型闭环，独立560冻结测试（子集不能累加）。只对scripts/test_redis_cache.py自建socket使用PGTEST_REDIS_SOCKET；根conftest清VKA_，首轮4skip保留。冻结集/完整复现见evals/hybrid-cache-v1，混合质量未放行。

DEV011（v0.12.0，2026-11-05，Codex）：1799离线、164PG（4专用Redis显式skip）、24页面行为、真实浏览器同源闭环。独立55边界与40源码hash、前端逐字节构建、35包资源验证，详见evals/workspace-v1/README.md。scripts/workspace_fixture.py只创建自己的临时PG/API，stdin worker/restart/stop；仅合成TXT和固定本地模型，控制文件含临时token不得提交。390px模拟不等于实体移动端/读屏验收。


DEV042 v0.63（2026-11-23）：`tests/test_local_postgres_process.py`覆盖迁移PostgreSQL直接子进程句柄、SIGCHLD恢复及命令级wait作用域、SIGINT-before-wait、超时/异常重试、重复停止和并发串行；`tests/test_local_mvp.py`覆盖READY空/部分/中文路径PID文件、restart端口隔离与cleanup入口SIGTERM。macOS/PG17.11六模块377项离线和完整24项迁移deadline故障矩阵通过；矩阵含READY后同根restart替换及SIGCHLD=SIG_IGN的SQL006成功/最终检查失败路径，queue restart稳定事件ID通过。复现命令与边界见`docs/tasks/DEV-042.md`；本选择集不代表全仓所有旧测试都在本轮重跑。

DEV042 v0.64（2026-11-23）：`test_migration_postmaster_restart_options_quote_real_pg17_format`以PG17未引号程序字段、含空格路径及`$()`/反引号展开标记验证restart选项的解析和转义；CR/LF拒绝边界一并覆盖，共3项离线通过。macOS/PG17.11隔离PG选择`ready_replaced_target or spaces`，2 passed/22 deselected，覆盖真实PG17生成的原始`postmaster.opts`、同根替换及数据目录空格。完整24项矩阵未重跑；Hubble返修复审待回。详见`docs/tasks/DEV-042.md`。

DEV042 v0.65（2026-11-23）：`_restore_migration_postmaster_opts`在已验证所有owned PG停止后，只接受本次安全临时选项、PG17 restart重写的原始行或稳定5432行；拒绝未知文件，不覆盖外部变化，重复清理幂等。5项离线定向通过。PG17.11 `spaces`真实迁移用例在清理后分别对source和含空格target执行保存选项`pg_ctl restart`，确认PID端口5432并再次安全停机：1 passed/23 deselected/10.18s。完整24项矩阵未重跑；Halley返修复审待回。详见`docs/tasks/DEV-042.md`。

DEV042 v0.66（2026-11-23）：新增`test_migration_opts_write_failure_remains_recoverable`两种注入，分别模拟临时选项写入在原子替换前失败、替换后目录fsync报错；验证finally清理均能从精确runtime/temporary `postmaster.opts`行恢复至5432。7项相关离线测试通过。PG17.11 `spaces`真实迁移用例在cleanup后source与含空格target均执行`pg_ctl restart`并确认5432：1 passed/23 deselected/10.73s。完整24项矩阵未重跑；Halley第二轮返修复审待回。详见`docs/tasks/DEV-042.md`。

DEV042 v0.67（2026-11-23）：Halley只读文档一致性复核P0–P3=0，确认`DEV-042.md`、`OVERNIGHT-MVP.md`、本README和`CHANGELOG.md`已统一记录v0.66、7项离线定向与1项PG17.11 `spaces`回归，且未声称重跑完整24项矩阵。此轮只复核文档，没有代码修改或测试执行；Linux真机和DEV042/MVP整体验收仍开放。


DEV042 v0.68（2026-11-23）：`test_serve_sigkill_at_worker_held_gate_registration_reconciles`覆盖sources Worker manifest登记前、登记后但startup gate仍held时的真实`serve()` launcher中断。macOS定向2 passed/130 deselected/5.92s；Ruff与`git diff --check`通过。Mill对最终测试blob只读复核P0–P3=0，未运行测试。测试使用合成子进程；Linux真机、DEV042整票和MVP仍未验收。

DEV043 v0.1（2026-11-23）：`apps/client/src/chat.test.tsx`覆盖从已完成回执恢复原问题、输入框聚焦且不触发第二个POST；`research.test.tsx`确认只有索引完成才展示入口。`npm test -- src/research.test.tsx src/chat.test.tsx`：120 passed；`npm run typecheck`与`npm run build`通过。仅合成API，无供应商/网站调用。DEV043待独立复核，尚未提交/推送。

DEV043 v0.2（2026-11-23）：返修后同一run身份拒绝supplement.question等字段变更；历史会话测试显式展开回执并恢复/编辑草稿；U+200B旧回执的原文和无效/空草稿警示有覆盖。`npm test -- src/research.test.tsx src/chat.test.tsx`：121 passed；`npm run build`（含typecheck）通过。Pascal只读复核P0–P3=0，未运行测试。使用合成API，无供应商/网站调用；DEV043仍为未合并WIP。

DEV044 v0.1（2026-11-24）：`apps/client/src/chat.test.tsx`新增历史响应GET 409后保留response ID、只读呈现绑定补采回执、恢复问题草稿、历史刷新前禁用发送且不产生POST的回归。`cd apps/client && npm test -- src/chat.test.tsx`：16 passed；`npm run build`（含typecheck）通过。实际本机临时模拟浏览器流程完成一次`example.org/fees`固定fixture补采与索引，并验证原问题精确恢复/聚焦、刷新历史前发送锁定、没有第二条POST；模型调用0、费用0。Kant只读复核未编辑/未跑测试；快速切换多个历史response的独立浏览器用例未在本票补充。M1–M9与M3整体验收仍未签收。

DEV045 v0.2（2026-11-24）：新增`apps/client/src/chat.test.tsx`并发回归，运行中响应重连的旧 SSE 被历史核验取消后，不能提前解锁下一条历史核验；用例同时断言旧 SSE 收到abort。`cd apps/client && npm test -- src/chat.test.tsx -t 'cancelled reconnect cannot unlock controls'`：1 passed、16 skipped（名称过滤）；`npm run build`含typecheck通过。Gibbs最终只读复核P0–P3=0，未编辑/未运行测试；不代表M3或M1–M9整体验收通过。

DEV046 v0.3（2026-11-24）：首轮Turing 12项发现已返修。focused Python 231 passed；`apps/client/src/evidence-guidance.test.tsx`56 passed；`cd apps/client && npm run build`（typecheck与Vite production build）通过。命令`CHAT_STORE_RUN_PG=1 ./.venv/bin/pytest -q tests/integration/test_chat_store_pg.py tests/integration/test_chat_stream_pg.py -k 'migration or partial'`：8 passed/40 deselected；Ruff和最终`git diff --check`通过。均为合成/隔离数据，不调用真实模型/网站或产生费用；第二轮只读复核、真实语义质量和M1–M9仍开放。

DEV046 v0.4（2026-11-24）：返修Turing二审：迁移单测172 passed；固定旧002 tuple-row升级PG17 1 passed；隔离PG17恢复0.37根、SQL006审计、receipt绑定chat迁移证明、激活与abort/resume/crash端到端1 passed；SQL006行/序列/账务/删除保全PG17 1 passed。服务端partial引用回归141 passed，客户端snapshot/evidence 57 passed。受影响Ruff、py_compile及`git diff --check`通过；Build沿用前一轮证据，未因文档更新重跑。真实模型、外站和费用均为0；第三轮只读复核及M1–M9仍开放。完整范围和命令见`docs/tasks/DEV-046.md`。

DEV046 v0.5（2026-11-24）：返修第三轮迁移P1后，普通本机root `migrate-chat-local` 的隔离PG17用例1 passed，覆盖客户端连接拒绝、inspect与baseline hash确认、002→003升级；模拟DB提交后report写入中断，随后插入的合成数据被拒绝且未重建baseline，撤回变动后可安全续行；验证事件保全、0600意图/报告与幂等重放。现有tuple-row旧002→003用例单独重跑1 passed。activation/root guard选择36 passed，客户端partial契约58 passed。旧activation report续行及receipt迁移崩溃恢复由之前的PG17 migration CLI端到端回归覆盖；未因未变路径重复运行全量端到端与172项选择。Ruff/py_compile与最终diff检查以DEV046任务票最新回执为准。合成/隔离数据，无模型/网站调用或费用；最终独立复核与M1–M9仍开放。

DEV046 v0.6（2026-11-24）：普通本机root `migrate-chat-local` 的隔离PG17用例1 passed，覆盖其他DB客户端拒绝、inspect与baseline hash确认、002→003升级；模拟DB提交后报告写入中断，随后数据变化会被拒绝且不重建baseline，恢复数据后可安全续行；事件保全、0600意图/报告与幂等重放均核验。旧002 tuple-row升级用例1 passed，activation/root guard选择36 passed，客户端partial契约58 passed。详见`docs/tasks/DEV-046.md`，真实模型/网站与M1–M9仍开放。

DEV046 v0.7（2026-11-24）：定向迁移receipt/激活单测4 passed，覆盖receipt-v2→v3报告SHA绑定、拒绝未升级的旧激活报告、v2报告摘要校验及激活后仅固定schema。PG17迁移CLI端到端1 passed/36.18s；确认账单冻结/停用确实落库，并确认激活后新增聊天资料不阻断`already_activated`复查。首次端到端运行暴露step 3嵌套事务在外层rollback时丢失冻结写入，已补显式commit并在同一用例复验通过。受影响Ruff、`py_compile scripts/local_mvp.py`、`git diff --check`通过；最终独立只读复核与M1–M9仍开放。仅合成/隔离数据，不调用真实模型/网站或产生费用。

DEV046 v0.8（2026-11-24）：修复`migrate-chat-local`在chat账本已是目标版本且无迁移报告时，因提前return而未恢复原数据库准入的问题。精确隔离PG17旧002升级用例1 passed，并断言准入先关闭、验证后恢复。Gauss独立复核因模型账户使用限额未返回结论，不能计为通过；DEV046和M1–M9仍开放。

DEV046 v0.9（2026-11-25）：修复旧activated receipt-v2在chat审计报告生成后有正常新增数据时，`migrate-chat`仍因快照差异拒绝升级到receipt-v3的问题；activated阶段仍校验固定schema，activation_pending保留数据快照门禁。3项定向单测通过；PG17 `test_migration_cli_abort_and_activation_resume_after_process_crash` 1 passed/35.68s，覆盖旧receipt-v2绑定、激活中断续行和后续启动。Ruff、py_compile、diff检查通过；Kepler最终只读复核待回，MVP仍开放。详见`docs/tasks/DEV-046.md`。

DEV046 v0.10（2026-11-25）：Codex复核发现并补齐pending数据漂移拒绝与activated audit-v2报告后新写入续行两项覆盖缺口；PG17完整迁移CLI用例1 passed/37.04s。随后Kepler复核发现marker摘要绑定问题，见v0.11。详见`docs/tasks/DEV-046.md`。
DEV046 v0.11（2026-11-25）：audit-v2报告marker摘要必须与durable intent相同，audit-v1/v2均需与当前已验证marker相同；两条篡改负例均拒绝且receipt SHA不变。PG17端到端1 passed/37.28s，3项定向单测、Ruff、py_compile和diff检查通过；Kepler最终复核待回，DEV046/M1–M9仍开放。详见`docs/tasks/DEV-046.md`。
DEV046 v0.12（2026-11-25）：恢复前marker漂移拒绝且receipt、两侧配置、账务投影和目标准入不变；audit-v2 intent-only篡改负例拒绝。5项迁移单测、PG17端到端1 passed/37.94s、前端70项与production build通过。普通启动使用schema-only检查，避免扫描/排序/哈希全部聊天历史；最终独立复核待回。详见`docs/tasks/DEV-046.md`。
DEV046 v0.13（2026-11-25）：PG17迁移CLI端到端1 passed/43.20s，覆盖旧receipt-v2/report-v1 effect后崩溃恢复、marker漂移及activation report篡改在journal消费前无副作用；旧无报告根恢复2 passed/31.10s，覆盖仍运行PG首个CLI接管、报告先写、step后标记及准入保留；迁移单测54 passed。Ruff/py_compile/diff检查通过。Aquinas的3 P1/1 P2已返修，Socrates因usage limit未返回独立复核结论。详见`docs/tasks/DEV-046.md`。
DEV046 v0.14（2026-11-25）：提交`a160a72`的Ubuntu 24.04 PostgreSQL 17 migration matrix workflow run [45550772648](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45550772648)通过固定24-case矩阵及完整性校验。独立终审仍未完成。详见`docs/tasks/DEV-046.md`。
DEV046 v0.15（2026-11-25）：receipt格式4增加独立legacy chat证明摘要；PG迁移接管和context teardown改用smart shutdown，等待旧客户端并拒绝新连接；修复socket目录恢复顺序及测试harness等待完整serving信号。PG17组合4 passed/99.75s；扩展入口/teardown连接竞态回归1 passed/8.50s；迁移单测195 passed，Ruff、py_compile、diff检查通过。Maxwell只读复核P0–P3=0。旧CLI只支持receipt formats 1–3；format 4不可直接用旧CLI回退。DEV046/M4真实语义及M1–M9仍开放。详见`docs/tasks/DEV-046.md`。

DEV042 v0.82（2026-11-25）：同DEV046 v0.9修复，PG17迁移CLI端到端1 passed/35.68s，3项定向单测及静态检查通过。

DEV042 v0.83（2026-11-25）：补pending数据漂移拒绝及activated旧audit-v2报告后正常写入续行PG17覆盖，端到端1 passed/37.04s。详见`docs/tasks/DEV-042.md`。
DEV042 v0.84（2026-11-25）：audit-v2 marker摘要绑定durable intent，audit-v1/v2绑定当前marker；篡改负例拒绝且receipt SHA不变。PG17端到端1 passed/37.28s，3项定向单测和静态检查通过；PR #42仍Draft，M1–M9/MVP未签收。详见`docs/tasks/DEV-042.md`。
DEV042 v0.85（2026-11-25）：补pending恢复前marker门禁、intent独立负例、schema-only启动验证和Web partial正文契约；PG17端到端1 passed/37.94s、5项单测、前端70项/build通过。最终复核待回，PR #42仍Draft，M1–M9/MVP未签收。详见`docs/tasks/DEV-042.md`。
DEV042 v0.86（2026-11-25）：同步旧receipt恢复和journal门禁返修；PG17端到端1 passed/43.20s，旧无报告兼容恢复2 passed/31.10s，54项迁移单测及静态检查通过。最终独立复核未完成，MVP仍开放。详见`docs/tasks/DEV-042.md`。
DEV042 v0.87（2026-11-25）：提交`a160a72`的Ubuntu 24.04 run [45550772648](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45550772648)固定24-case migration matrix和完整性验证通过；M1–M9/MVP仍开放。详见`docs/tasks/DEV-042.md`。
DEV042 v0.88（2026-11-25）：同步DEV046迁移兼容性后续修复：两处PG停机路径改用smart shutdown，覆盖停止竞态中的现存客户端与新连接拒绝；PG17组合4 passed/99.75s，扩展竞态回归1 passed/8.50s，195项迁移单测和静态检查通过，Maxwell独立只读复核P0–P3=0。DEV042历史范围不变，MVP未签收。详见`docs/tasks/DEV-042.md`。

DEV042 v0.69（2026-11-24）：迁移PG启动前快照`postmaster.opts`原始字节/缺失状态并写入本次restart-port哨兵；READY只接受owned PG写回的当前runtime-port行；spawn失败恢复原文件或原缺失状态。恢复写已发布后若目录fsync失败，pending保留，重试重新写入/同步；原文件缺失时重试目录fsync。`tests/test_local_mvp.py`受影响选择8 passed/130 deselected；`tests/test_local_postgres_process.py -k spawn_failure` 2 passed/12 deselected；PG17.11隔离`test_migration_deadline_pg.py -k spaces` 1 passed/23 deselected/10.77s。Ruff lint、compileall、`git diff --check`通过；完整24项矩阵未重跑，Linux真机未验证。Bernoulli最终只读代码复核P0–P3=0，未编辑/未运行测试。历史v0.63的24项矩阵由未提交工作树执行，精确tree SHA未留存；`eeff64f`仅锚定v0.59，不能归作v0.63测试源码。详见`docs/tasks/DEV-042.md`。

DEV042 v0.70（2026-11-24）：macOS/Homebrew PG17.11完整迁移deadline矩阵24 passed/150.73s，JUnit精确用例集合核验24项唯一、无skip；queue runner单节点smoke 1 passed，清理职责、最终报告/错误处理及外层PG安全停机信号handoff回归16 passed，timeout/SIGTERM进程组及原信号mask继承smoke通过。新增Ubuntu 24.04 Linux Actions工作流，固定PG17、pgvector 0.8.6和Redis，并拒绝覆盖已有PGDG源。Ruff、compileall、YAML解析、workflow shell `bash -n`和diff检查通过。代码与工作流已推送至提交`20c47fc52b257f8c3bd4d6a79b833d932e94e4b9`；当前可用GitHub接口未提供Actions运行结果，Linux门禁仍待核验，不能声明Linux通过；Hilbert对v0.70文档复核P0–P3=0；v0.71最终文档复核P0–P3=0；上一轮提出的CHANGELOG摘要P3已补齐；DEV042/MVP仍开放。详见`docs/tasks/DEV-042.md`。

DEV042 v0.71（2026-11-24）：状态与文档同步，确认v0.70代码/工作流已推送至`codex/dev042-safe-cross-schema-migration`，提交`20c47fc52b257f8c3bd4d6a79b833d932e94e4b9`。当前可用GitHub接口未提供该提交的Actions结果；Linux门禁待核验。Hilbert对v0.70文档复核P0–P3=0；v0.71最终文档复核P0–P3=0；上一轮提出的CHANGELOG摘要P3已补齐。本版本未运行测试、未改产品代码；DEV042/MVP仍未签收。详见`docs/tasks/DEV-042.md`。

DEV042 v0.72（2026-11-24）：Draft PR [#42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42) 首轮Ubuntu 24.04 run [45292007439](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45292007439) 环境安装通过，完整24项迁移矩阵11 passed、13 failed/192.72s。失败集中于预恢复catalog `columns`快照差异：两侧271行、inventory HMAC一致。测试CLI harness新增仅在失败时生成0600诊断文件，记录schema/table/column标识、差异字段标签和SHA，不输出列默认表达式/字段原文；尚未查明根因。当前静态验证：ruff check、py_compile、生成CLI harness compile及git diff check通过；下一步推送并复跑Linux矩阵。未重复运行macOS完整矩阵，DEV042/MVP未签收。详见`docs/tasks/DEV-042.md`。

DEV042 v0.73（2026-11-24）：第二次Ubuntu run [45294531377](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45294531377) 为11 passed/13 failed/182.06s，安全字段计数显示271列均差在`attoptions`。快照器现在只过滤PG17内部`pg_attver=`，其余属性/FDW选项和逐行比较保留；CI诊断只输出计数和固定字段标签，不落盘列身份/hash。`uv run --offline pytest -q tests/test_migration_catalog.py`为15 passed；四文件Ruff、py_compile、生成CLI harness compile及`git diff --check`通过。未重跑Linux完整矩阵，待提交触发；DEV042/MVP不签收。详见`docs/tasks/DEV-042.md`。

DEV042 v0.74（2026-11-24）：Jason独立复核指出`LIKE 'pg_attver=%'`会将下划线解释为通配符。改为按`split_part(value, '=', 1)`精确比较，并新增相似键与普通属性保留回归；16项catalog测试通过。该提交触发Ubuntu run [45297495703](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45297495703)，最终22 passed/2 failed/224.45s；两项SQL006成功路径的后置catalog检查未通过，详见v0.75。PR #42保持Draft，MVP未签收。

DEV042 v0.75（2026-11-24）：本机PostgreSQL 17.11重现run #7两失败；13个SQL006新增列的`attoptions`均因COALESCE将NULL转换为空数组而与固定fixture不符。移除该COALESCE，保留NULL语义和精确内部键过滤。`scripts/test_pg_queue.py --pytest-k 'sql006_sigchld_ignore_success or spaces'`：2 passed/560 deselected/15.62s；catalog与delta单测27 passed；相关Ruff、py_compile、`git diff --check`通过。Linux完整矩阵待推送后重跑。仅合成数据。详见`docs/tasks/DEV-042.md`。

DEV042 v0.76（2026-11-24）：Dalton指出相似键单测以Python重写过滤逻辑，没有执行生产SQL（P2）。将`attoptions`生产子查询抽成共用表达式，并在PG17集成测试中直接运行该表达式；验证NULL、空数组、`pg_attver`、相似键和普通选项。两个迁移失败路径及SQL投影回归3 passed/560 deselected/15.64s；catalog与delta离线27 passed，Ruff、py_compile、`git diff --check`通过。Dalton最终只读复审P0–P3=0；Linux矩阵待推送后重跑。详见`docs/tasks/DEV-042.md`。

DEV042 v0.77（2026-11-24）：提交`785e552`的Ubuntu 24.04 push run [45302336392](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45302336392)通过24 passed/194.26s；workflow验证24 unique、0 skipped。同SHA PR run [45302343400](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45302343400)成功。Dalton最终复核P0–P3=0，DEV042技术范围完成；首个可交付MVP仍待FIRST-TRIAL M1–M9验收。详见`docs/tasks/DEV-042.md`。

DEV042 v0.78（2026-11-24）：在最新分支提交[df390ee](https://github.com/RicheTB/voice-knowledge-assistant/commit/df390eea70dbf568d2ccf531a41c1d73d4c78a51)上触发的Ubuntu 24.04 run [45312456535](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45312456535)复验24 passed/190.48s，固定allowlist确认24 unique、0 skipped。未在本机重复跑该矩阵；PR #42仍Draft，M1–M9整体验收仍开放。详见`docs/tasks/DEV-042.md`。

MVP文档v0.78（2026-11-24）：同步main与Draft PR #42的旧根迁移状态和M1/M9门槛；只更新说明，无代码改动或新测试。
