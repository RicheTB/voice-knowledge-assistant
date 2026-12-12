# 版本记录

## DEV-137 · 2026-12-12 · 兰亭问道回复与参考图

专用入口绑定程序检索与授权的 DeepSeek，改进中文短追问和回答风格。为站点增加可选的本地示意图标识及版本、分歧提示，保留原文字字段。适用范围、测试和回退见[任务记录](docs/tasks/DEV-137.md)。

## DEV-135 · 2026-12-12 · 兰亭试用意图分流与离线查询预热

新增中文问句分流、审定引文候选校验、macOS 单查询常驻编码器与边界测试。默认运行入口不变。范围、复测与回退见 [任务记录](docs/tasks/DEV-135.md)。

## DEV-132 · 2026-12-12 · 主题工作台 RC4

主题方向规划、推广和转载初筛、混合召回与本机特征精排、单次授权缺口搜索、已登记网址自动补采后按授权重答。升级和验证边界见 [任务记录](docs/tasks/DEV-132.md)。

## DEV-131 · 2026-12-12 · 手动联网发现预览

按主题语言和问题意图筛选，标记疑似推广，单次授权 Tavily Basic，手选加入网址草稿。默认关闭。启用、边界与回滚见 [任务记录](docs/tasks/DEV-131.md)。未验证真实供应商效果。

## DEV-125 — 记忆范围已核实空态播报（工程切片完成）

- MemoryPanel在加载、后台暂停和已确认空态之间复用同一常驻`role="status"`节点；成功读回前不会宣布范围为空。删除最后一条记忆时，读回GET等待期间仍只显示读取状态。
- Node 24.22.2 / Vitest 5.1.0聚焦回归8 passed/19 skipped；TypeScript和Vite生产构建（49 modules）、`git diff --check`通过。Bernoulli首轮P2/P3均已返修，终审P0–P3=0；审查者未编辑、运行测试/构建或使用浏览器/读屏器。
- 实现提交`4e76c7d`对应Actions run204成功，Linux PostgreSQL 17迁移矩阵24/24。PR #42保持open/Draft/未合并；真实读屏、M8与MVP整体验收仍开放。详见[DEV-125](docs/tasks/DEV-125.md)。

## DEV-124 — 知识审核已核实空态单一播报（工程切片完成）

- Knowledge Review仅在当前主题候选列表成功读取且确认为空后播报“尚无候选”；待读取、隐藏、失败、过期及非空状态不播报空结果。
- 候选生成/审核后的空列表读回由现有`Notice`单独播报，避免空态说明与结果状态形成两个并行live region；不改变API、Worker、数据库、队列、模型或provider。
- 返修后`knowledge.test.tsx`聚焦选择6 passed/8 skipped，Node24.22.2 TypeScript检查通过；Vite生产构建49 modules通过（构建后生产代码未变），最终`git diff --check`通过。Huygens两轮独立只读复核最终P0–P3=0，首轮P3已关闭。实现提交`88f54c7`对应Actions run202通过Linux PostgreSQL17迁移矩阵24/24；PR #42保持open/Draft/未合并。真实读屏、R-074/T-074、M8/MVP整体验收仍开放，详见[DEV-124](docs/tasks/DEV-124.md)。

## DEV-123 — 仅为已核实的空目录/任务列表播报辅助技术状态（工程切片完成）

- 共用 `Empty` 仅在显式传入状态标记时使用 `role="status"`。Topics 在成功读取后为空时播报；Jobs 仅在成功读取当前主题后为空时播报。SearchPanel 初始引导和零结果说明保持静态，其现有候选数 live region 仍是唯一零结果播报。
- 修复复核发现的两个P2：目录首屏过早播报，以及搜索零结果重复播报；另以主题ID栅栏防止Jobs切换主题时误报。第二轮确认P2关闭后发现隐藏初始挂载时未核实空列表的P3，已用`topicId=null`快照门禁及后台挂载/前台读回回归修复。
- Node 24.22.2五项定向回归5 passed/43 skipped；TypeScript、Vite生产构建49 modules及`git diff --check`通过。Peirce最终独立只读复核P0–P3=0（审查者未运行测试/构建）。Actions run199在PR head `d5a5cf6`、run200在文档head `2b870a2`均通过Linux PostgreSQL17迁移矩阵24/24。DEV-123工程切片完成；真实读屏、R-074/T-074、M8/MVP验收保持开放，详见[DEV-123](docs/tasks/DEV-123.md)。

## DEV-122 — 为会话目录补充可访问分组语义（工程切片完成）

- 会话选择容器现在声明 `role="group"` 并保留“会话列表”可访问名称；键盘操作、选择和请求行为未变。
- 新增回归先在旧标记上稳定失败（无法按命名分组定位），修复后1 passed/59 skipped；Node 24.22.2 TypeScript检查、Vite生产构建49 modules及`git diff --check`通过。Banach最终独立只读复核P0–P3=0；审查者未编辑或运行测试/构建。
- 交付提交 `3292e7c` 对应GitHub Actions run 197成功，Linux PostgreSQL 17迁移矩阵24/24；前一DEV-121提交的run196也已通过。两项CI分别记录，不替代本地UI回归或真实读屏验收。
- 文档收口head `d8f8aba` 对应GitHub Actions run 198成功，Linux PostgreSQL 17迁移矩阵24/24；该结果只验证文档收口head。
- DEV-121前一PR head `eed7f0d` 对应GitHub Actions run 196通过，Linux PostgreSQL 17迁移矩阵24/24；该结果不代表DEV-122的CI、R-074/T-074、真实读屏/M8或MVP验收通过。仅本地合成UI响应，无模型/provider/网站调用或费用。详见[DEV-122](docs/tasks/DEV-122.md)。

## DEV-121 — 会话列表只在读取后展示空态

- 会话目录GET期间显示可访问的读取状态；仅成功验证的空响应展示“当前主题还没有会话”。未知创建回执、读取失败/需手动恢复和分页失败不会残留误导性的空列表或操作提示。
- 四项定向合成回归通过（`chat.test.tsx` 4 passed/55 skipped）；Node 24.22.2下TypeScript与Vite生产构建49 modules通过，`git diff --check`通过。Linnaeus最终独立只读复核P0–P3=0。
- 仅关闭会话目录状态反馈工程切片；R-074/T-074、M8和MVP验收仍开放。无模型/provider/用户资料/外网调用或费用。详见[DEV-121](docs/tasks/DEV-121.md)。

## DEV-120 — 主工作区显示当前来源空态与数量

- GitHub Actions PR run 194（ID `47007560398`）在当前 head `f4785a8` 上通过，Linux PostgreSQL 17迁移矩阵24/24成功。CI与本地客户端回归、构建分别记录；不代表M8/MVP验收。
- 主“当前来源”区域在成功读取后显示无来源提示或当前可见来源数量；存在更多结果时说明还有来源未显示。零行但`has_more=true`时明确提示目录不完整，不误报为空。
- Chat返回资料页改为经过正常视图切换并重新读取，避免隐私页清除的内存快照被当成已核实的空主题。刷新、失败及手动恢复期间隐藏空态/数量，直到成功读取。
- Node 24.22.2下5项聚焦回归通过、10项按名跳过；TypeScript/Vite生产构建49 modules通过，`git diff --check`通过。Erdos最终独立只读复核P0–P3=0。仅关闭当前来源体验工程切片，R-074/T-074、M8及MVP验收仍开放。详见[DEV-120](docs/tasks/DEV-120.md)。

## DEV-119 — 来源列表读取失败与恢复提示

- 当前来源读取中的状态与具体失败原因显示在主工作区；高级导入区域折叠时仍可看到“刷新来源”恢复指引。完整导入与来源移除在读取失败时继续锁定，显式GET刷新成功后恢复。
- 合成工作区回归覆盖失败详情位置、完整批次导入锁定、来源移除锁定、精确当前主题GET与刷新恢复；workspace-experience.test.tsx 12/12通过，新增回归单测1 passed/11 skipped；TypeScript与Vite生产构建49 modules、diff检查通过。Node 23.11.0，仓库锁定24.22.2。
- Erdos最终独立只读复核P0–P3=0；未改文件、未运行测试/构建。仅关闭来源读取体验工程切片，不代表M8或MVP整体验收。
- 交付commit `56aefc948f1d3e75061921a0157fe6a7e9afa717` 对应GitHub Actions run 192（ID `47003721572`）成功，Linux PostgreSQL 17迁移矩阵24/24通过；CI与本地UI/构建证据分别记录。

## DEV-118 — 部分回答进入手动问题补充草稿

- 补充完整合成工作区回归：提交原问题、展示部分回答、读取并重新核验补充建议、将精确未答子问题带入手动草稿；草稿标记为缺少证据、网址为空，选择过程没有任何新增写请求。
- 定向回归1 passed/13 skipped，TypeScript/Vite生产构建49 modules通过，diff检查通过；Fermat（gpt-6.2-astra）最终独立只读复核P0–P3=0。Node 23.11.0与仓库锁定24.22.2不一致。仅关闭M4集成界面工程切片，不代表语义质量、M4或MVP整体验收。
- GitHub核实仓库为public；README同步公开状态及未配置许可证的说明。密钥/个人数据仍禁止提交。

## DEV-117 — Pause knowledge proposal reads in the background

- The Knowledge Review page now cancels and clears its proposal-list read when hidden, ignores late read completions, and waits for an explicit refresh after return.
- Import/review writes use a separate request lifecycle and are not cancelled by page visibility. If a write overlaps hiding or its outcome is unknown, another write stays locked until explicit readback.
- Synthetic KnowledgePanel suite: 12 passed; TypeScript and Vite production build (49 modules) passed; `git diff --check` passed. Node 23.11.0 was used; the repository pins 24.22.2. Tesla's initial P2/P3 were fixed; McClintock's final independent review returned P0–P3=0. GitHub Linux migration matrix run ID 46996149217 passed on the implementation commit; this PR-level migration gate is separate from client validation. This closes only the engineering slice, not overall M8/MVP acceptance.

## DEV-116 — 最近任务失败原因与安全处理建议

- 为导入任务的8种已知失败码增加中文原因、下一步检查建议和原始诊断码；格式受限的未来错误码使用通用建议，不会导致整个任务列表失效。
- 失败任务不发起额外写请求；不自动重试、重新提交或切换供应商。Schrodinger独立二审P0–P3=0；返修后27项定向UI回归、TypeScript、生产构建和diff通过；GitHub Linux migration matrix run 187也通过。Node版本与仓库锁定版本的差异明确保留。
- 本切片只推进M8可理解性；不代表整体M8或MVP已验收。

## DEV-115 — purge后不得通过旧会话ID重启聊天（工程回归切片完成；独立复核无发现）

- 新增隔离PG回归：创建运行中的聊天响应并执行明确主题清除后，使用同一conversation ID和新幂等键调用`ChatRepository.begin()`，得到`ChatError(not_found)`；无新response/message/response event，原响应保持cancelled并清空question，scope tombstone保留。
- PostgreSQL 17.11精确回归1 passed（0.28s）；Ruff check、format和diff check通过。首跑发现测试误将owner/topic列用于仅含response_id的事件表，已按真实schema修正；无产品缺陷或生产代码变动。Boole最终独立只读复核P0–P3=0，未运行测试。仅关闭本工程切片；M1–M9、T-031和MVP用户验收仍开放。详见[DEV-115](docs/tasks/DEV-115.md)。

## DEV-114 — 并发聊天完成与主题隐私清除（工程回归切片完成；独立复核无发现）

- 新增 M7 PostgreSQL 并发回归，覆盖聊天完成先持锁与隐私清除先持锁两种顺序，并等待数据库确认竞争事务确实处于锁等待。
- 完成先发生时，旧隐私预览因消息计数变化返回 `version_conflict`；刷新预览后再次明确确认，消息与响应事件删除，保留的响应/会话行按既有契约脱敏。清除先发生时，迟到的 `finish()` 被 `TopicPurged` 拒绝，内容不复活。哨兵主题只验证问题文本等于预期、保留2条消息且对应响应至少有1条事件。
- 隔离 PostgreSQL 17.11 精确回归 1 passed（0.23s）；Ruff check、format 和 diff check 通过。Pascal最终独立只读复核P0–P3=0；复核者未运行测试。两次初跑只修正了测试对既有异常/NULL 结果契约的预期，没有改生产代码。仅关闭DEV-114工程回归切片；M1–M9、T-031 和 MVP 用户验收仍开放。详见[DEV-114](docs/tasks/DEV-114.md)。

## DEV-113 — 隐私清除不得影响同用户其他主题的已索引来源（测试工程切片完成；独立复审无发现）

- 在同一 owner 的两个 topic 中索引相同 `source_id`，清除目标 topic 后验证其 source/version/chunks/generation/relation/lease 和物理向量表删除；另一个 topic 的 source 内容、chunks、generation 元数据及物理向量行保持可用。
- 精确隔离 PostgreSQL 17.11 回归1 passed；Ruff check、format与diff通过。测试自身核验PostgreSQL主版本为17；provider凭据均从进程环境排除。本票不改产品逻辑。
- Laplace首轮复审提出目标chunks、保留generation元数据和PG17运行时断言缺口，均已补齐；最终只读复审未发现具体缺陷，审查者未运行测试或核验运行器。M2/MVP用户验收仍开放，详见[DEV-113](docs/tasks/DEV-113.md)。

## DEV-112 — Obsidian 预览绑定来源内容版本（工程切片完成；独立复审无发现）

- 客户端预览指纹现包含排序后的来源 ID 与 `version_sha256`，同一来源内容更新时旧预览会失效；来源顺序变化不误判为新快照。
- 新增版本变化、异步准备竞态、来源顺序、就绪状态和完整性状态回归；`apps/client/src/import.test.tsx` 23/23通过，TypeScript与`git diff --check`通过。
- Erdos首轮只读复审提出状态变更回归需要分别验证；已拆为`sourcesReady`与`hasMore`两个独立恢复场景。最终只读复审对指纹、顺序、版本更新、状态独立恢复和异步竞态未发现问题；审查者未运行测试。DEV-111仍等待用户原生目录选择；M2和MVP未因此验收。详见[DEV-112](docs/tasks/DEV-112.md)。

## DEV-111 — macOS 原生目录选择器合成验收（执行中，等待用户操作）

- 建立隔离任务包：仅使用两篇合成 Markdown、专用主题和精确隐私清除门禁；已在本机原生目录对话框中交接目录选择。
- 截至本记录，用户尚未确认选择；导入请求、Worker索引、检索和隐私清理均未验证。应用与保留工作区继续运行，未执行全局清理，也未调用模型/provider/网站。
- 等待用户返回后按[DEV-111](docs/tasks/DEV-111.md)中的topic ID和计数门禁继续；不把这次交接视为M2通过。

## DEV-110 — Obsidian vault 文件夹选择到检索的合成浏览器验收（自动化 E2E 通过；两轮只读文档复核；M2 用户验收仍开放）

- 临时模拟浏览器从 webkitdirectory 文件夹输入、19篇 Markdown 筛选、忽略3个配置/回收站/附件，到相对路径筛选、双同名笔记勾选、预览及单次本机提交；Worker索引成功后检索返回两篇原文和不同来源ID。
- 本机导入POST请求体449字节，不含合成vault根路径或排除文件标记；文件选择器二次选取没有重复POST。复核后修正为：首次提交并检索后再次触发文件选择器，已导入两篇自动锁定且未产生第二次POST。目录通过Ego Lite文件选择器事件自动注入，不代表用户手动操作macOS对话框或真实vault验收。
- Harvey第二轮只读复核P0/P1/P2=0、P3=1；P3为复核状态未登记，现已补记，补记后未再复审。复核未运行测试/浏览器或检查运行日志、请求捕获与构建产物。模拟工作区与合成vault已清理；无真实模型/provider/网站调用或费用。此前构建输出3个文件的通用密钥形态扫描0命中，不构成对未知精确密钥的扫描。完整范围和限制见[DEV-110](docs/tasks/DEV-110.md)。

## DEV-109 — 将显式日历日期绑定到引文时刻（工程切片完成；M4/MVP仍开放）

- 对问题中一个有效、唯一的绝对日期，要求答案时刻由同一局部日程片段中的同日引文支持；识别ISO/中文日期格式，拒绝无效日期、多日期歧义、错日和逗号跨段串配。日期紧邻场馆名时也避免把日期尾数并入地点。
- 新增15个合成参数；DEV-109及DEV-107/084/082受影响回归98 passed/56 deselected，Ruff与diff通过。Mill最终独立只读静态终审P0–P3=0，未运行测试/构建；执行证据来自Codex。两轮共发现3项P2，均已增加反例并修复。
- 无绝对日期问题维持既有规则；不覆盖相对日期、日期区间、节假日、真实模型质量或M1–M9验收。未读取凭据、未调用模型/provider/网站、无外部费用。详见[DEV-109](docs/tasks/DEV-109.md)。

## DEV-108 — 受限 DeepSeek 合成答案质量评测（q15 指令修复与定向复测完成；19题人工语义评分待完成）

- 新增独立 provider 评测 CLI，固定 DeepSeek endpoint、v4 冻结题集与reranker Top-5；最多19次串行请求，q19 ambiguous 跳过，30秒超时、无重试/工具、输出384 tokens。
- 增加 provider 来源/模型/usage/费用估算区分、输出secret字面值拒绝、0600原子报告和底层发送前6000字节请求体限制；费用估算明确不构成供应商账单硬上限。
- 384输出token预算下完成19/19次DeepSeek合成请求，0失败；输入25,384 tokens、输出1,927 tokens，usage完整，估算费用$0.0099276。首轮192预算在4次请求后停止，记录1次provider_error；原因未确定。两轮总估算$0.0120459。官方峰值/cache-miss条件估算上限$0.0554496，不是账单硬上限。
- 旧192-token报告schema兼容修复后，定向回归219 passed/1 deselected，Ruff/diff通过。Pascal实现静态复核P0–P3=0；未运行测试，执行证据来自Codex。19条答案仍待人工评分，`semantic_answer_quality=not_measured`、`model_approval=false`；T-031、M4与MVP仍开放。两份全量0600私密报告及单题复测0600回执均不提交。详见[DEV-108](docs/tasks/DEV-108.md)。
- Hooke the 2nd复核q1–q10，Ohm the 2nd复核q11–q18及q20，完成非盲AI辅助预评分：18条非q15可评分答案暂评适用维度通过，q15原答案暂评失败，q19排除。此复核非人工、不导入official review；19条正式人工评分继续pending，模型与MVP门禁保持开放。
- AI辅助语义复核发现q15把“不能借圆头剪”错误迁移到描线板；系统指令已明确禁止跨对象迁移规则并要求无证结论直接弃答。q15单题DeepSeek定向复测返回`insufficient_evidence`、无引用（1,402输入/23输出tokens，估算$0.0004482）；叠加前两轮后累计估算$0.0124941。离线提示契约回归通过。Parfit the 2nd返修后静态复核P0–P3=0（未运行测试）。该单题结果不计作人工评分，也不关闭T-031。

## DEV-107 — 将营业时刻绑定到问题指定的星期（工程切片完成；MVP整体仍开放）

- 明确问到周几时，回答的 `HH:MM` 必须由同日引文支持；核验周几别名/范围/列表、前置或紧邻括号后置标签、目标日例外、OR候选与每日/工作日/季节限定。答案若把单日扩展为“每天/工作日/仅寒假”等未被问到的适用范围会保守拒答；无星期问题保持原路径。
- DEV-107含41个合成参数；DEV-082/084相关回归合计83 passed/56 deselected。Ruff lint与`git diff --check`通过。未跑全量测试/生产构建或浏览器。
- 第五轮独立只读审查报告1项P1、4项P2：每日例外、同日区间、跨句排除和背景星期4项问题已修，括号后置标签问题已由已执行回归验证未复现；第六轮又发现并修复3项问题（泛化提问与背景星期、同句地点隔离、含说明词的营业区间）；第七轮发现的背景星期泛化查询保守误拒已修，并加上每日证据通过/星期专属证据拒绝的对照回归；第八轮Boyle独立只读静态返审P0–P3=0；该结果只覆盖代码审查范围，不替代运行时全量测试、真实模型语义评测或MVP验收。没有模型/provider/网站调用或费用，未读取`aaa`凭据。R-047/T-047通用语义忠实度、T-031、M4与MVP整体仍开放；详见[DEV-107](docs/tasks/DEV-107.md)。

## DEV-106 — 补采问题恢复保护未发送草稿（工程切片完成；M8/MVP仍开放）

- 当前草稿为空或与回执完全相同时继续一键恢复；已有不同草稿时明确选择保留或替换。替换要求来源响应仍有效且输入可编辑；刷新/核验另一响应/发送/切换会话会撤销旧确认。保留和替换都不发送请求，提示挂载时聚焦“保留草稿”。
- 回归覆盖当前和历史回执、显式保留及替换后的跨会话往返、空/相同草稿、刷新/响应切换撤销、全端点POST无增量、键盘焦点与旧零宽字符原文。Node 24.22.2/Vitest 5.1.0下8 passed/47 skipped；TypeScript和Vite生产构建通过（49 modules）。Helmholtz第三轮独立只读终审P0–P3=0。
- DEV-106均为合成数据，无模型/provider/网站调用或费用；构建进程明确unset `DEEPSEEK_API_KEY` 与 `OPENAI_API_KEY`。工作树+dist 2212文件及Git全部对象3850 blobs的密钥精确匹配均为0；凭据值未进入仓库或输出。详见[DEV-106](docs/tasks/DEV-106.md)。M8完整用户验收与MVP整体仍开放。

## DEV-104 — 部分回答缺答项的独立授权补采（工程切片完成；整体MVP仍开放）

- 增加持久 `partial_answers_enabled` 授权与queue迁移007，旧策略/旧PUT默认关闭；UI新增单独选择，API旧回执字段保持不变。
- 仅将已核验缺答项送入既有精确URL、额度和Worker流程；跨触发按空白归一后的实际提交问题去重，不把未提交的原始缺答聚合误判为重复。
- API/本机集成135项、隔离PG17.11 8项、客户端202项、生产构建和静态检查通过；Russell独立终审P0–P3=0。使用合成数据，无provider调用。详见[DEV-104](docs/tasks/DEV-104.md)；M1–M9、T-031及整体MVP仍开放。

## DEV-103 — Obsidian 子集到 PG 检索的服务端闭环

- 新增合成隔离PG集成用例：只提交两个已选同名笔记，经HTTP队列、`vka_worker.main._poll_imports`、PostgreSQL发布和`SearchService`检索，确认来源与原文只包含所选资料、请求不含vault根路径。
- 当前版本用例在隔离PostgreSQL 17.11下`1 passed in 0.91s`；Ruff、格式、diff通过，Curie独立只读终审P0–P3=0。固定向量不证明语义质量；本用例不覆盖前端选取/原生目录选择器，真实UI目录选取尚未验证。详见[DEV-103](docs/tasks/DEV-103.md)。

## DEV-102 — Obsidian vault 子集选择

- 超出单批容量的 vault 可按相对路径选择一部分笔记；只读取勾选内容，同时维持完整快照和16篇/64KiB/64块门槛。
- 来源快照任何变化后旧预览都会失效，即使来源集合恢复也必须重预览；保留手选笔记供重新核对。定向回归9 passed/9 skipped，TypeScript/diff通过；Mencius最终独立终审P0–P3=0。真实vault/M1–M9仍待验收。详见[DEV-102](docs/tasks/DEV-102.md)。

## DEV-101 — 异步导入完成后刷新主题目录

- 将目录刷新回归改成完整合成流程：上传获HTTP 202、界面显示排队中、前台两秒轮询到成功后自动更新来源数与索引状态；输入ID/字节大小/SHA与提交内容一致，未点手动刷新。
- 返修后1项定向回归、TypeScript和diff检查通过；Anscombe最终复核P0–P3=0。未改生产代码，也未复现生产缺陷。详见[DEV-101](docs/tasks/DEV-101.md)。

## DEV-100 — 首次使用引导补齐 Obsidian 导入路径

- 引导页说明如何在“资料与检索”选择 Obsidian vault 文件夹，并明确Markdown过滤、未解析语法、路径隐私、单批限制和完整快照语义。
- 明确本机目录路径不会发送，但笔记文件名和正文会发送到本机API；正文中的路径文字保留。对应M2用户操作说明和5项窄范围文案回归已同步，TypeScript通过，Aquinas终审P0–P3=0。
- 原生系统目录选择器、真实vault和M1–M9用户验收仍开放；本切片不改变这些验收状态。

## DEV-099 — 独立中文检索holdout与预注册诊断（候选检索通过；T-031/MVP仍开放）

- 新增并独立盲审冻结48题全合成中文holdout：4个虚构领域、24可答/24不可答、32个证据段、8道双证据题。冻结SHA-256为`29e0d71a4f76607640c41ec4c25a11a796dc924e508bda78fda87d2bc555ea9e`；首审4项P2全部返修关闭。
- small/reranker评测器和watchdog只新增固定v5白名单；v3/v4默认、历史产物与生产配置不变。2项DEV-099定向测试通过；Ruff lint、局部格式和diff检查通过。
- v5上character-bigram Recall@5=1.0000/MRR@5=0.9792；一次已缓存BGE-small候选及rerank的Recall@5/10与MRR@5均为1.0，达到预声明的合成候选检索gate。cosine/raw-logit/gap三类可答/不可答分数范围仍重叠，因此不支持阈值，`model_approval=false`，答案拒答/忠实度仍`not_measured`。评测12.575秒、RSS峰值约2.38GB，磁盘余量5GiB门槛通过；无外部模型调用或provider费用。
- 终审提出两项P3：原模型结果未显式列出answerable empty rate，且baseline通用screen的MRR=.80低于本票预注册的.85。已增加stage字段与断言，从已保存排名生成带dataset/result/baseline SHA的派生摘要；README/task明确baseline实测.9792仍通过更严格的本票门槛。受影响定向测试2 passed、Ruff/局部格式/摘要SHA/diff通过；Bernoulli独立只读终审P0–P3=0，模型未重跑。
- 详细标注、盲审回执、命令、输出SHA与限制见[v5评测记录](evals/chinese-smoke-v5/README.md)、[派生摘要](evals/chinese-smoke-v5/retrieval-summary.json)及[DEV-099](docs/tasks/DEV-099.md)。
- DEV-099工程切片已关闭并同步到open/Draft PR #42；提交`0e83d43`包含v5实现、结果、任务与验收文档。Basic Memory需求/测试/参与/协作页分别更新为v1.87.0/v1.95.0/v1.246.0/v3.4.0并回读核验。仅关闭本票，T-031和MVP整体验收仍开放。

## DEV-098 — 显式关系路径进入问答证据（工程切片；MVP仍开放）

- 普通问答可从当前检索证据中识别完整提及的关系实体，再读取当前PostgreSQL活动代次的显式关系边；只有问题完整点名路径端点时才补入原文证据。检索HTTP响应和数据库schema不变。
- 两跳路径以证据组优先进入既有五块提示预算；超预算时整组省略并置`context_limited`。修复中文复合词子串误命中、同块关系证据去重和多路径预算竞争；来源块/版本/span重验、快照变化拒答与索引未就绪回退仍有效。
- 8项关系问答/快照/引文定向回归、最终隔离PG17集成路径1项、Ruff lint、相关文件格式检查及diff检查通过。Socrates首轮P0=0/P1=0/P2=2/P3=0；预算测试P3经Goodall、Lagrange和Franklin复核后补齐，Poincare最终P0–P3=0。实现与收口文档已同步open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)；Basic Memory需求、测试、参与和协作四页已同步。无模型、外站或费用调用。只关闭R-036关系问答切片，T-031与M1–M9仍开放。详见[DEV-098](docs/tasks/DEV-098.md)。

## DEV-097 — 同版本恢复后的受控激活（工程切片；M9/MVP仍开放）

- 新增 `restore-review` / `restore-activate`，需显式确认原根、费用、删除、恢复点、备份保留和未决操作处置；报告绑定双根身份与受限账本投影。
- 激活先冻结恢复根计费账户并停用有效授权，再隔离原根、最后解除目标根 `restore_hold`。报告在投影核对通过后才进入`freezing`，该状态阻止普通启动。中断重试验证PID文件、数据根、配置、system identifier和其他客户端；仅快速停掉身份匹配且无客户端的空闲实例，或清除路径匹配的stale PID；身份不符或仍有客户端时拒绝。
- 初版50项定向测试通过；复核返修后受影响CLI子集7项通过，隔离 PostgreSQL 17 端到端1项通过（模拟恢复目标已残留PG实例，8.81秒）；Ruff和diff检查通过。Wegener返审确认P0–P3=0；没有注入真实SIGKILL，集成测试通过预先启动同根PostgreSQL复现残留现场。外部费用/删除尾账、RPO/保留期限和用户M9签收仍开放。详见[DEV-097](docs/tasks/DEV-097.md)。

## DEV-096 — 补采问题带入模拟目录查询（工程切片；整体MVP仍开放）

- 问题补采表单打开时，当前问题预填到模拟目录查询；问题变化时同步未被用户手动编辑的查询，并清除旧预览。用户手动改写后保留其查询。
- 预填和同步均不发请求；仍需用户显式点击预览，候选只进入草稿，采集仍受原有授权与显式提交门禁控制。4项定向 UI 回归、TypeScript与Vite生产构建通过；Hypatia与Hooke提出的两项P3覆盖缺口均已补，Hilbert最终只读复核P0–P3=0。实现提交 b72afd9 已推送到 open/Draft PR #42，PR正文已更新；Basic Memory需求、测试、参与记录与协作总览已同步。仅关闭M3交互切片，R-008/M3、T-031及M1–M9仍开放。详见[DEV-096](docs/tasks/DEV-096.md)。

## DEV-095 — 零候选回答转人工问题补采草稿（M3交接切片完成；整体MVP仍开放）

- 对成功且证据评估明确为 `no_candidates` 的回答，只有在原问题补采状态 GET 已成功核验且确认没有绑定 run 后，才显示人工交接按钮；点击后将原问题和 `missing_evidence` 带入既有问题补采表单。
- 交接只填草稿、不产生写请求；用户仍需指定网址、检查授权/限额并显式提交。没有增加网址发现、自动授权或采集触发器。
- 定向UI回归8 passed/113按名跳过，TypeScript noEmit、Vite生产构建及diff检查通过；Averroes最终只读复核P0–P3=0。实现提交[38865cf](https://github.com/RicheTB/voice-knowledge-assistant/commit/38865cfe6b6e055843623fc6487d8d23a8837759)已推送至open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)，head已核实。仅合成响应，无外站/provider调用或费用；R-008/M3、T-031及M1–M9仍开放。详见[DEV-095](docs/tasks/DEV-095.md)。

## DEV-094 — 回答引用显示 PDF 原始页码（工程切片；整体MVP仍开放）

- 引用核验通过后，按解析器产生的 Unicode 码点页区间显示对应物理页码；覆盖重复引文、空白页、伪造正文页标记、NFC/非 BMP 字符及跨页引用。
- 页区间复用来源采集记录已有的 `specifications` JSONB，按来源版本绑定，不增加迁移。历史 PDF 即使没有页区间也会明确显示“PDF 页码不可用”；非 PDF 不显示页码。
- 解析/supervisor/索引生命周期单测360项、搜索API 333项、PostgreSQL worker→索引→快照全链路1项、客户端页码引用4项通过；TypeScript、Vite生产构建、Ruff与diff检查通过。Parfit终审P0/P1/P2=0、P3=1；来源历史增长的潜在查询成本记录为后续实测项，不为未测风险新增迁移。仅合成数据，不调用真实模型/网站或产生费用；T-031及M1–M9用户验收仍开放。详见[DEV-094](docs/tasks/DEV-094.md)。

## DEV-093 — 个人记忆跨主题与会话生命周期（M5结构验收）

- 记忆管理页说明个人记忆跨用户主题/会话、主题记忆仅限当前主题；模型发送仍受显式授权的数据类别控制。
- 新增隔离PostgreSQL 17合成集成回归：两个主题/会话验证个人记忆共享、主题记忆隔离；更正后旧上下文失效且新调用使用新值；忘记后不再注入，历史审计保留。
- 定向PG与UI回归、TypeScript/Vite生产构建、Ruff及diff检查通过。Galileo（`gpt-6.2-astra/high`）独立只读复核发现的任务票回执P3已补齐，文档复查P0–P3=0；详情和精确命令见[DEV-093](docs/tasks/DEV-093.md)。实现提交[f75288a](https://github.com/RicheTB/voice-knowledge-assistant/commit/f75288a9fad2f9fd63c2dc2f6c460952d3c70950)已推送至open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)。MockTransport与合成资料，不调用真实模型/网站或产生费用；真实模型多轮语义质量与M1–M9用户验收仍开放。

## DEV-092 — 干净检出后的合成端到端用户流程（记录v0.6.0）

- 从DEV-091准备入口新建隔离checkout，启动临时合成应用并通过Ego Lite验证登录、主题目录、使用固定夹具向量的本机dense检索、当前原文核验、明确模拟授权、聊天答案与响应级引用核验。
- Fixture使用`httpx.MockTransport`；页面明确答案为流程占位、usage/账本为模拟值。status为1次模拟调用、78 microUSD、reserved 0，不是实际provider费用或T-031质量证据。
- `stop`退出码0，临时数据库/工作区删除且端口释放。没有重复DEV-091已通过的25项测试；T-031和M1–M9仍开放。详见[DEV-092](docs/tasks/DEV-092.md)。

Lovelace（`gpt-6.2-sol`）两轮只读复核发现的精度/追溯问题已关闭，最终P0–P3=0；v0.3.0区分已跟踪文档修改与未跟踪任务票，v0.4.0记录最终回执，v0.5.0记录PR同步。PR #42首次同步提交为`fa5cb6c`；后续同步回执提交核验head为`08e0be9`，PR仍open/Draft；复核细节和原始输出留存边界见任务票。

## DEV-091 — 干净检出准备本机合成试用（工程切片完成）

- 新增根目录准备命令，负责仓库本地Python环境、按锁文件安装前端依赖、Node 24.22.2 npm缓存运行器和Vite构建；源码/锁/构建摘要未变时可跳过前端重装与构建。
- 明确系统前置及安全边界：不安装系统软件、不启动或连接数据库、不创建或读取模拟工作区、不读取模型密钥、不访问真实来源或模型；递归拒绝客户端env文件、保护Vite写目录、剔除子进程密钥/uv重定向变量，显式包含dev/optional依赖且只在构建成功后记录新profile安装回执。25项聚焦测试、含`omit=optional`的生产NODE_ENV干净检出首跑/幂等复跑及安全探针通过。旧dist的.env/.npmrc按大小写不敏感名称触发清洁重建，大小写变体PUBLIC目录中的.npmrc也会在构建前拒绝；当前平台optional包完整树/权限摘要发现缺文件或可执行位变化会触发npm重装。Popper第七轮最终窄范围只读终审P0–P3=0，未改文件、未运行测试；四个本票临时工作树已清理。DEV-091工程切片完成，但整体MVP与T-031/M1–M9验收保持开放。
- 详见[DEV-091](docs/tasks/DEV-091.md)。

## DEV-090 — 子问-事实评测映射与歧义题隔离（T-031仍开放）

- v4回答criteria v2给每个问题子问绑定必要事实ID；加载时拒绝漏映射、重复或未知事实。补齐q08“晨读卡右上角”，精简q14必答事实；保持冻结dataset、criteria-v1和历史运行不变。
- 首轮独立语义复核发现q19题目边界歧义，未改冻结题集；v2明确标ambiguous并从19题语义评分资格中排除。对应报告v3、人工回执v3自动标注排除原因，统计和完成门禁只看其余19题；criteria-v1/report-v2/review-v2继续兼容。
- 17项定向测试、Ruff、compileall与20题mock负控通过：明确不可答拒答7/7，可答题误拒12/12，歧义题排除1；语义质量仍未测、`model_approval=false`。Noether最终只读复核确认返修P0–P3=0；模型语义质量仍未测。实现提交[83bf893](https://github.com/RicheTB/voice-knowledge-assistant/commit/83bf8933fd0bdebf2c48c9acc272578f6405a936)已推送到open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)并核实为head；详见[DEV-090](docs/tasks/DEV-090.md)。

## DEV-089 — 采集成功后清空旧文件选择（首版本机合成整合走查）

- 本机合成资料走查覆盖主题创建、上传、索引、候选证据核验、模拟授权和聊天拒答。走查发现采集任务已受理后，React 状态清除了文件名，但浏览器原生文件框仍显示旧文件名；现在只在受理回执校验成功后重置文件输入，失败/未知结果仍保留原文件。
- 新增一项定向回归，验证原生输入重置、旧文件名消失、受理回执保留。未重跑已通过的全套测试或构建。模拟服务经正常 `stop` 关闭，临时数据库和上传文件已删除；使用本地 `httpx.MockTransport`，无真实供应商/外网请求及实际费用。T-031和M1–M9用户验收仍开放。详见[DEV-089](docs/tasks/DEV-089.md)。

## DEV-088 — 离线部分回答保留缺答子问（T-031仍开放）

- 评测报告按现有展示契约输出部分答案、缺答子问和引用，并将展示文本及缺答项摘要纳入逐题SHA；报告、规则及人工回执格式升为v2，旧回执不能被误用于新结果。
- 新增合成双子问回归，不修改冻结v4题集或历史评测。真实模型语义质量仍未测。详见[DEV-088](docs/tasks/DEV-088.md)。

## DEV-087 — 冻结题集离线回答回放与人工判定入口（评测工具切片；T-031仍开放）

- 新增 `vka-answer-eval`，仅读本地mock运行：按完整v4题集回放实际提示证据及原始回答，复用现有答案契约与证据校验，分开展示最终拒答、可答题误拒、调用失败、输出契约及样例标记模型调用时的原始拒答；标记不是实际调用证明。
- 逐题预期事实、必答子问、gold证据及禁止推断项在伴随criteria文件中人工编写并冻结；运行和人工回执绑定题集/标准文件SHA、最终用户可见答案与引用。输出报告在0700私有暂存目录中以0600创建，完整写入后原子、不覆盖地发布；目标符号链接不会被跟随。模型语义质量仍未测、模型审批恒false；全拒答负控不是通过结果。
- Tesla终审发现的报告权限P2已修复，并新增权限/符号链接回归。Noether终审发现孤立Unicode代理项可中止整份评测；现在将其按无效模型输出计入`contract_invalid`且保留分母，Noether返修复核确认已修复且其复核范围无剩余阻塞发现。12项定向测试通过，覆盖Unicode异常的CLI端到端、20题分母和0600报告；Ruff、compileall、diff及正常v4负控CLI通过。实现提交[496d8c2](https://github.com/RicheTB/voice-knowledge-assistant/commit/496d8c27142a4625a06af542ae8892345625fc25)已推送到open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)，GitHub head已核实。详见[DEV-087](docs/tasks/DEV-087.md)。

## DEV-086 — 模拟试用 usage 文案准确性（工程切片完成；整体MVP仍开放）

- 聊天结果、模型操作和授权页将“真实 usage”改为运行时回报的 usage，并标明模拟试用中的usage和费用是模拟值；新增聊天结果文案回归。
- 修复前的模拟浏览器流程验证部分回答与引用，并验证“读取未答问题”只填草稿、不自动发送。修复后Ego自动化轮次间页面进入后台，第二次浏览器端到端复验未完成。
- 返修后定向测试1 passed/46 skipped；TypeScript、Vite生产构建、diff检查通过。Euler最终独立只读复核P0–P3=0，未编辑文件或运行测试。实现提交[9a28202](https://github.com/RicheTB/voice-knowledge-assistant/commit/9a2820227bb98086e4dafca895cb3d15d0e77840)已推送到open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)。未改变usage/费用逻辑；没有真实模型/provider/网站调用或费用。修复后浏览器端到端复验仍受自动化页面后台门禁阻断。详情见[DEV-086](docs/tasks/DEV-086.md)。

## DEV-085 — 检索排名与答案拒答评测分层（工程切片完成；T-031仍开放）

- 将无答案题空排名率明确限定为检索候选诊断；新报告的Recall/MRR预筛不再要求排名列表为空才算通过。
- 报告新增 `answerability_abstention=not_measured`，模型审批继续固定为false。历史v4排名/哈希不重写，不调用真实provider，不改生产运行时或模型默认。
- 66项定向测试、Ruff、diff检查通过；Ampere三轮独立只读复核最终P0–P3=0。实现提交[7ca664d](https://github.com/RicheTB/voice-knowledge-assistant/commit/7ca664ddb802fce1d97c9214574dec5d619d16f1)已推送到open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)。仅关闭此工程切片，T-031生成阶段拒答质量仍未测；验收证据见[DEV-085](docs/tasks/DEV-085.md)。

## DEV-084 — 地点与时刻绑定校验（工程切片完成；T-031及整体MVP仍开放）

- 对带已识别中文地点后缀的时刻问题，引用中的完整 `HH:MM` 必须与完整地点名称同句共现；保留城市/区域前缀，多对象未建立配对时保守拒答。新增“时刻”问法识别。
- 修复独立复核发现的同名异地前缀碰撞、数字/字母编号冒充时刻、中文逗号切句和常见问询前缀误拒。97项 `test_grounded_chat.py` 回归、Ruff与`git diff --check`通过；Newton最终独立边界复核P0–P3=0（只读，未运行测试）。
- 仅合成本机夹具；未调用真实模型、provider或网站，未测语义质量、浏览器或完整测试套件。地点识别仍是后缀/问句前缀词表规则，不等于通用实体识别；T-031继续红色。详见[DEV-084](docs/tasks/DEV-084.md)。

## DEV-083 — 本机合成端到端验收（资料主链路通过；整体 MVP 仍开放）

- 复跑并由 Ego Lite 实测：仅本机授权、刷新来源后读取策略、提交 137 字节合成 Markdown，PG/Worker 索引成功；本机 BGE-M3 dense 返回 1 条候选，当前快照证据复核通过。来源版本 SHA-256 `0e4eb73215137dbb267d46bcb2960f91848b0e31dbb1b1ced91726ac2e50818c`；详见[DEV-083](docs/tasks/DEV-083.md)。
- 页面显示外部网页采集请求 `0/20`。聊天页显示模型未配置且创建会话按钮禁用；未创建会话或调用聊天供应商。API返回`stopped, data_retained=true`，随后确认无匹配进程、端口释放并清理合成环境。`npm run build`、锁定 embedding 依赖安装及 `git diff --check`通过；未重跑全量测试。Hubble首轮与Rawls返修后只读终审均已记录，终审P0–P3=0。语音、真实回答质量/成本、T-031及M1–M9整体验收仍开放。

## DEV-082 — 明确时刻引用支持检查（工程切片已交付；T-031仍红）

- 回答针对中文明确时刻问题且包含ASCII `HH:MM` 时，要求该时间出现在回答实际引用的文本跨度中；不满足时返回 `time_unverified` 并清空引用。时间变更请求、清单中“要记录哪几点”等非时刻查询保持原行为。
- 增量覆盖core/API/客户端/UI、历史读取与SSE，并保持旧状态兼容；未改数据库schema、生产检索模型或冻结v4。对象错配与非 `HH:MM` 时间格式仍不覆盖。
- 核心定向回归28 passed；隔离PG历史/API/SSE回归1 passed；前端定向回归2 passed/81 skipped；TypeScript、Ruff、`git diff --check`通过。Huygens最终独立盲审6/6符合预期，P0–P3=0；其未运行测试套件。合成回放不代表真实模型拒答率，T-031与整体MVP验收仍开放。详见[DEV-082](docs/tasks/DEV-082.md)。

## DEV-081 — 回答引用点击定位（工程切片已交付）

- Pauli/Turing独立复核发现并返修：残缺异快照200不得触发全局失效；409/410正文读取超时保留已收到的HTTP状态；请求中保持键盘焦点；迟到成功回归在同一挂载实例释放请求。前序跨引用失效及U+0085 whitespace差异一并保留修复。
- 返修后`src/chat.test.tsx` 46 passed、`src/api.test.ts` 16 passed、DEV-078快照过期聚焦回归1 passed/81 skipped；`npm run typecheck`、`git diff --check`通过。Zeno最终独立只读复核P0–P3=0，未运行测试。代码及文档提交[db2b88c](https://github.com/RicheTB/voice-knowledge-assistant/commit/db2b88cbf2091a330b09eded71156e5a1bf7c693)已推送并核实为open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42) head。真实浏览器/读屏未验证。
- 只读、按原回答快照定位，显示当前规范化证据文本，不声称跳转PDF页或原始网页；全MVP仍开放。详见[DEV-081](docs/tasks/DEV-081.md)。

## DEV-081 — 回答引用点击定位（前三轮历史记录）

- 点击或键盘激活引用后，仅按原回答快照调用只读 resolve，严格验证返回schema、profile、chunk/source/version、hash、Unicode码点坐标和精确引文；成功后在当前规范化证据文本中高亮目标。
- 两轮独立复核发现的P2回执schema/末尾换行匹配问题和P3只读超时/无效JSON提示误报均已返修。返修后聊天定向回归38 passed、TypeScript与`git diff --check`通过；第三轮最终独立复核仍进行中。实现尚未推送至PR #42。
- 不读取来源路径或请求外站/模型，不产生费用；高亮的是索引文本，不保证跳转原网页/PDF页。真实浏览器/读屏验收与整体MVP用户签收仍开放。详见[DEV-081](docs/tasks/DEV-081.md)。

## DEV-080 — 受限 Obsidian Markdown 批次导入

- 现有完整快照导入支持 `.md` / `.markdown`；网页可选择 Obsidian 文件夹，按去掉 vault 根目录的相对路径计算SHA-256来源ID，不暴露可读路径片段。
- 只导入 Markdown 正文；整个 vault 或直接选择 `.obsidian`、`.trash` 时都忽略配置/回收站内容，并忽略附件。API只收basename和来源ID，不接收路径；双链、Frontmatter、附件与任意规模整库同步不在范围内。
- 保持完整快照、1–16来源、原始/归一化各≤64KiB、总计≤64块与原key恢复门禁；超限提示不建议拆增量批次，C0/C1控制字符文件名拒绝，导入/恢复成功后清空忽略计数，并隔离恢复成功后的迟到文件读取。API 228 passed、两个客户端文件20 passed，强化异步竞态后客户端单文件9 passed；TypeScript/Ruff/diff通过。Halley最终独立复核P0–P3=0；原生浏览器选择器和整库用户验收仍待进行。详见[DEV-080](docs/tasks/DEV-080.md)。
- 代码提交[e753880](https://github.com/RicheTB/voice-knowledge-assistant/commit/e7538806502488e5240afb2f9edd76d6109de489)已推送并核验为[Draft PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)最新head；PR保持open/Draft。

## DEV-079 — v4 BGE-small + reranker 候选筛选信号诊断（T-031答案质量未测）

- 固定权重完成本机离线排名诊断，候选与reranked Recall@5/10、MRR@5均为1.0；无答案题候选非空8/8（空列表0/8）。cosine、reranker raw logit及top1-top2差值在可答/无答案组间均重叠；未校准分数不构成答案拒答门，v4未执行生成模型，`model_approval=false`，生产默认不变。
- 下载器改用最多32并发的固定Range分块和逐块校验，并以flock/归属标记控制中断重试；43项定向回归、Ruff、diff检查通过。Mendel/Harvey/Bohr提出的四项P2与两项P3均已修复；McClintock最终只读复核P0–P3=0。
- DEV-079关闭候选排序诊断工程切片；无答案候选非空8/8且原始信号范围重叠，生成阶段拒答未测，`model_approval=false`。T-031答案质量、R-008/M3和整体MVP仍开放。结果与资源回执见[v4评测记录](evals/chinese-smoke-v4/README.md)及[任务票](docs/tasks/DEV-079.md)。

## DEV-078 — 会话内引用原文复核

- 回答引用卡片新增“重新核验原文”按钮；只在用户点击时按已保存回答快照调用现有resolve接口。
- 校验快照、chunk、来源、版本、Unicode码点字符范围和引文精确匹配；不匹配或快照过期时不显示核验正文，页面后台时取消请求并清除正文。
- 前两轮独立复核发现并返修1项P1、3项P2、6项P3；修复后12项定向UI回归通过（70项按名跳过），TypeScript、Vite生产构建和diff检查通过。Laplace最终独立复核P0–P3=0；工程切片完成，不证明答案正确性或可跳转原始网页/PDF位置。提交[16b2559](https://github.com/RicheTB/voice-knowledge-assistant/commit/16b255932bf2f6e2a6518a91af2a505fd59f330d)已推送到保持open/Draft的[PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)，远端head一致。任务票：[DEV-078](docs/tasks/DEV-078.md)。

## DEV-077 — 正式首采概览交接

- 正式渐进式主题的首次指定网址完成索引后，现在可准备主题概览问题草稿；不再要求试用目录标记。普通上传、后续采集和问题补采继续走原路径。
- 显式手动交接复用现有聊天草稿及发送门禁；正式跨主题恢复回归确认概览问题进入可编辑输入框，准备动作零响应POST。两项定向UI回归通过（93项按名称过滤），TypeScript检查通过；Ramanujan最终独立复核P0–P3=0。
- 仅关闭首采到可编辑概览问题入口切片；真实回答质量、T-031、R-008/M3和整体MVP验收仍开放。任务票：[DEV-077](docs/tasks/DEV-077.md)。

## DEV-076 — 检索拒答独立合成留出集

- 新增冻结的中文v4合成留出集（20题，Meitner编写，Confucius独立盲审20/20通过），并扩展评测报告分别展示可答/无答案题的空结果计数和比例。
- 复用保存的v3排名回放；v4字符bigram基线Recall@5=1.0、MRR@5=0.9583。盲审并冻结SHA后，复用本机INT8资产离线评测v4：Recall@5/10=1.0、MRR@5=1.0，但无答案空结果0/8、筛选失败、model_approval=false。未运行FP32/small/reranker；不改生产默认。33项评测器单测、3项既有watchdog用例和2项新增CLI回归、Ruff与diff检查通过；Lorentz最终独立只读复核P0–P3=0。
- 仅关闭本工程评测切片；T-031与整体MVP验收仍开放。任务票：[DEV-076](docs/tasks/DEV-076.md)。

## DEV-075 — 检索与实体关系只读查询后台暂停

- SearchPanel 的候选搜索、原文核验、候选关系和 EntityRelations 实体查询均在页面隐藏时取消 POST 只读查询并隔离迟到回执；清空本轮结果、保留输入，返回前台不自动请求。
- 新增在途与已显示结果场景回归，包含核验原文/候选关系清理、incoming方向及候选数量保留、前台无自动读取和显式新检索不恢复旧关系。8 passed/34 skipped，Client TypeScript 与 `git diff --check` 通过；Fermat最终独立只读复核 P0–P3=0。
- 仅关闭该工程切片；R-077/T-077与整体MVP验收仍开放。任务票：[DEV-075](docs/tasks/DEV-075.md)。

## DEV-074 — 聊天页父级读取后台暂停

- 会话目录与模型配置 GET 在页面隐藏时暂停并隔离迟到回执；返回前台由用户显式刷新。目录核对失败继续锁定旧列表；创建 POST 与未知创建 ID保持不变。
- 最终定向回归 5 passed/21 skipped，Client TypeScript 与 `git diff --check` 通过；Godel独立只读复核 P0–P3=0。仅关闭本工程切片，T-077/R-077与MVP验收仍开放。任务票：[DEV-074](docs/tasks/DEV-074.md)。

## DEV-073 — TXT 导入恢复 GET 的后台取消

- 恢复 GET 使用独立读取通道；页面隐藏时取消并忽略迟到结果，保留原 key 和导入 POST 边界；回到前台后由用户显式用同一 topic/key 重查。
- 定向合成回归 2 passed / 4 skipped，覆盖迟到成功/失败、固定 topic/key URL、忙碌锁、无 POST；TypeScript 与 `git diff --check` 通过。Godel 最终只读复核 P0–P3=0。本工程切片关闭，R-077/T-077 与整体 MVP 仍开放。任务票：[DEV-073](docs/tasks/DEV-073.md)。

## DEV-072 — 手动恢复 key 查询的后台取消

- 手动按 key 查询使用独立 GET 通道；隐藏时取消读取、丢弃迟到回执并保留 key，前台需显式重查。
- 两条合成回归覆盖旧请求迟到与新查询仍 pending（2 passed/75 skipped）；客户端 TypeScript 与 `git diff --check` 通过。Godel最终只读复核确认首轮P2与文档P3关闭，P0–P3=0；本工程切片关闭，T-077/R-077和整体MVP仍开放。


## DEV-063 — BGE-M3 INT8候选评测完成

- 在固定chinese-smoke-v3合成集上完成本机离线ONNX INT8推理；Recall@5/10=1.0、MRR@5=0.8889，无答案空结果0/2。质量筛选未通过，model_approval=false，生产FP32不变。
- 六个模型文件与manifest SHA校验通过；权重587,023,534 bytes。评测墙钟3.972秒，峰值RSS约1.69GB；watchdog通过9GiB预检并completed。
- 评测复用此前生成的INT8候选，没有重跑修正后的量化器；结果与监控回执保存在evals/dev063-model-candidates-v1/bge-m3-int8-result.json及bge-m3-int8-watch.json。环境使用锁定的精简依赖清单requirements-int8.txt；T-031和MVP整体验收仍开放。

## DEV-071 — 初次采集恢复 GET 的后台取消与显式核对

- 初次按 key 自动恢复只在前台运行；隐藏时取消专用 GET、清除本次展示状态并丢弃迟到回执。回前台不自动重读，用户显式核对原 key。
- 保持 topic pending key 与已知 task ID 的归属：不同未知提交 key 不被覆盖，终态后仍可查询首次 key；错误历史回执不能解锁或错误加锁。普通手动恢复锁语义保留，GET 取消不影响在途提交 POST。
- 最终聚焦回归16 passed/59 deselected；TypeScript与`git diff --check`通过。五轮独立只读复核返修后，Beauvoir最终P0–P3=0。仅合成UI/API；未运行完整套件、生产构建或真实浏览器。
- 代码提交[019bfe8](https://github.com/RicheTB/voice-knowledge-assistant/commit/019bfe89db9ea0f8218d53060d3911582be431a7)已推送到[Draft PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)。本票仅关闭DEV-071切片；R-077/T-077及整体MVP仍部分覆盖/未验收。任务票：[DEV-071](docs/tasks/DEV-071.md)。

## DEV-070 — 来源溯源详情读取后台恢复

- `SourceProvenance`隐藏时取消详情GET、清除标题/地址等旧元数据、错误与加载态；忽略AbortSignal的迟到成功/失败不能写回。回到前台不自动读取，用户显式点击后才恢复。
- 补齐首次隐藏挂载后、监听注册前恢复前台的时序，页面提示保持一致且不自动GET；来源切换、卸载取消、版本hash校验和纯文本渲染保留。
- 返修后聚焦7 passed/62 deselected；TypeScript与`git diff --check`通过。Carver独立复核两轮后P0–P3=0。仅合成UI/API；未运行生产构建或真实浏览器验收。T-077/R-077与整体MVP仍开放。任务票：[DEV-070](docs/tasks/DEV-070.md)。

## DEV-069 — 来源采集授权读取后台恢复

- 将`collection-policy` GET与保存/撤销POST分离。页面隐藏时取消GET、清除授权快照和排队刷新；回到前台不会自动恢复，只有显式读取成功才重新开放来源采集和授权修改。
- 隐藏时同时取消尚未发出的本地文件准备，清理忙碌状态并要求用户重新提交。迟到FileReader不生成恢复key、不发送上传POST；授权写入本身继续完成。
- 新增初始隐藏、GET取消/迟到成功与失败、POST跨后台、迟到文件读取和手动恢复回归。最终选择器6 passed/58 deselected；TypeScript和`git diff --check`通过。Copernicus独立终审P0–P3=0。
- 仅合成UI/API；没有真实文件、模型/provider/网站调用或费用。T-077/R-077与整体MVP仍开放；未运行生产构建或浏览器验收。任务票：[DEV-069](docs/tasks/DEV-069.md)。

## DEV-068 — 来源目录后台取消与显式恢复

- Workspace来源列表GET使用独立读取通道；页面隐藏时取消请求、清除快照并拒绝迟到回执，初始隐藏不请求，回前台需手动刷新。来源快照确认前完整导入与移除保持锁定；导入、移除POST不受隐藏取消影响。
- 修复恢复GET期间索引完成通知造成旧快照解锁的竞态：收到来源变化后追加一次新读取，直到新快照完成前继续锁定。隐私页导航清空展示状态，但保留此前因隐藏而要求手动刷新的门禁。
- 六项合成UI/API定向回归通过、五项按名称筛除；TypeScript与`git diff --check`通过。Hooke独立只读终审P0–P3=0，未编辑或运行测试。没有模型/provider/外站调用、用户资料或费用。
- 任务票：[DEV-068](docs/tasks/DEV-068.md)。T-077/R-077及整体MVP仍开放；未运行生产构建或浏览器验收。

## DEV-067 — 后台暂停自动补采读取

- ResearchPanel策略、来源授权、最近决定与响应详情GET在页面隐藏时取消；初次隐藏不请求，取消后的迟到回执不会进入界面。返回前台不自动重读，策略和最近决定分别手动刷新后才解锁修改；响应详情须手动刷新。
- 同时取消Workspace持有的回放来源授权GET；隐藏期间清除旧授权快照且不自动重读。修复前台切回后按钮仍禁用的问题；保存授权与取消POST独立运行。4项ResearchPanel回归与1项Workspace生产路径回归通过；原研究测试112项在新增回归前全量通过，新增用例通过；TypeScript和diff检查通过。Wegener独立终审P0–P3=0。代码[769c523](https://github.com/RicheTB/voice-knowledge-assistant/commit/769c5234322d3a81e60f7377f4df544fc9b5f6e3)已推送到[Draft PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)，PR描述已更新；Basic Memory测试/需求/开发者记录已同步至v1.48.0/v1.40.0/v1.197.0。T-077/R-077及整体MVP仍开放。

## DEV-066 — 后台暂停记忆列表读取

- MemoryPanel 的主题/个人记忆 GET 与保存/忘记 POST 分离。隐藏周期取消在途读取并拒绝迟到结果，隐藏状态不启动读取，回前台需手动刷新；POST继续完成，未核对的数据保持编辑锁定。即使面板卸载，写入期间仍记录隐藏事件；本次写入版本与显式核对一致时更新草稿CAS基准。
- 多轮独立复核问题均已返修；本人写入回执必须与提交内容及预期递增版本一致，随后GET也必须一致才可推进草稿CAS基准。12条定向回归、TypeScript与diff检查通过；Harvey独立终审P0–P3=0。提交[b8314fe](https://github.com/RicheTB/voice-knowledge-assistant/commit/b8314feca948c63c8b67486ad16101fcec7485ec)已推送Draft PR #42；Basic Memory测试/需求/开发者记录更新至v1.47.0/v1.39.0/v1.196.0。R-077与MVP整体验收仍开放。

## DEV-065 — 后台暂停模型设置读取

- ChatSettings 隐藏时取消配置与授权 GET、拒绝迟到回执，回前台不自动重读；初始隐藏也不发起读取。
- 保存/撤权/账本核对 POST 与 GET 通道隔离；隐藏不取消写操作，未知写入回执只能由用户显式刷新核对。补齐隐藏期间的排队刷新和较迟核对回调竞态。
- 五条受影响回归、TypeScript和diff检查通过；Peirce最终只读复核P0–P3=0。实现提交[e2dbdcf](https://github.com/RicheTB/voice-knowledge-assistant/commit/e2dbdcf3681b826727a75eec43ca88d9778851db)已同步Draft PR #42。T-077与MVP整体验收仍开放。

## DEV-064 — 后台暂停在途会话历史读取

- 修复聊天页面切到后台后独立 `/history` GET 仍可迟到写回、并解锁首次发送的问题。隐藏时取消历史读取并释放加载态；回到前台不自动重读，须显式刷新。
- 新增一条合成UI回归，模拟请求忽略 abort：迟到历史不显示、发送保持禁用，显式刷新成功后显示历史并清除暂停提示。定向1 passed/15 skipped；TypeScript与diff检查通过。
- Ramanujan最终只读复核P0–P3=0；修正暂停提示残留/ref同步清理/折叠区可见性后，定向1 passed/15 skipped、TypeScript与diff通过。实现提交[461028e](https://github.com/RicheTB/voice-knowledge-assistant/commit/461028e1c5a70018da11ba21fa1718d47ba4aa7c)已推送Draft PR #42；T-077仍部分覆盖，M8/MVP整体验收开放。

## DEV-063 — 本机检索候选评测（部分完成，INT8推理待资源恢复）

- 固定`chinese-smoke-v3`合成评测集与官方BGE-small/reranker revisions，在Apple M4 CPU上完成候选粗排及精排：Recall@5/10均1.0，MRR@5为0.9556/1.0，17条查询耗时17.08秒，watchdog采样峰值RSS约2.18GiB。
- 两条无答案题仍都返回候选；T-031保持红灯。没有生产模型审批或默认值变更，BGE-M3 FP32仍是生产基线。
- BGE-M3动态INT8权重已转换并缩至原资产约25.69%，但未运行推理。转换RSS采样峰值约6.70GiB并造成swap/磁盘压力，已将量化器限为9GiB启动预检、4GiB采样RSS、持续5GiB磁盘下限和2GiB单文件/聚合输出上限，并增加失败清理。
- Boole独立复核发现模型精度可错标、下载/评测器缺少资源/资产二次验证；返修已把profile/precision与manifest SHA配对、每次离线推理前校验完整model files，下载增加15分钟/RSS/磁盘监督，推理watchdog验证高水位和运行期磁盘余量。又补上直接INT8评测入口的9GiB预检/运行期磁盘守卫，旧入口拒绝INT8；修复量化器初始磁盘读取异常时的子进程泄漏风险，并校正文档阈值。56项唯一相关测试通过；Ruff、compileall和diff通过。Boole第四轮终审P0–P3=0、无回归。
- 最新可用磁盘约5.6GiB，仍低于small+reranker下载约6.15GiB预检和INT8评测9GiB预检。INT8质量评测以及small+reranker新格式完整文件hash收据待资源恢复后再跑。既有small+reranker结果及其原始watchdog hash保持原样，不伪造新收据。
- 只下载固定revision公开模型文件；未发送查询/用户内容、未调用付费供应商或真实网站。完整数据和回执见[评测报告](evals/dev063-model-candidates-v1/README.md)及[任务票](docs/tasks/DEV-063.md)。

## DEV-062 — 首采跨主题恢复

- 在登录Session中按topic ID保存首次浅采集恢复key，并从Workspace局部state移除；隐私清除入口清除该主题的概览恢复key，登出/401通过Session卸载清除全部key。恢复复用by-key GET，不自动重复首采或聊天响应POST。
- 新增合成A→B→A回归，覆盖主题隔离、原key只读恢复、概览入口恢复、零响应POST、Web Storage无读写及登出后不恢复。定向回归2 passed/16 skipped；TypeScript、Vite生产构建和diff检查通过。Ampere独立终审P0–P3=0；实现提交[bace24b](https://github.com/RicheTB/voice-knowledge-assistant/commit/bace24b1f6fec9600f1cff58e628d0fa0c258664)已同步并核实于[Draft PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)；无外部网站/模型调用或费用。详见[DEV-062](docs/tasks/DEV-062.md)。


## T-031 — 冻结排名离线回放（拒绝生产化）

- 使用DEV053保存的dense/hybrid Top-10去重交替取Top-5，并由项目现有`retrieval_eval.score`计算指标：Recall@5 0.9333→1.0000；MRR@5 0.9333→0.9167；无答案空结果率仍为0/2。q10 gold升至第4位，q15从第1位降至第2位。
- 因MRR退化且拒答问题未改善，不进入生产；无模型加载、数据库、外网、代码路径或费用变化。详见[DEV-053](docs/tasks/DEV-053.md)。

## DEV-061 — 模型授权保存等待态回归

- 新增合成UI回归：授权保存请求未返回期间刷新/保存按钮、预算输入和同意勾选保持禁用，刷新点击不发起第二次配置读取，收到保存回执后显示新授权并释放忙碌态。Rawls独立终审P0–P3=0。
- 定向回归1 passed/25 skipped；TypeScript与diff检查通过。没有修改生产代码或触发真实模型、供应商、网站调用及费用。T-077其余读取面与后台暂停仍开放。任务票：[DEV-061](docs/tasks/DEV-061.md)。

## DEV060 — 自动补采决定列表并发加载状态

- 修复旧“只查询原响应决定”请求被新列表刷新取消后，其 `finally` 提前清除新列表 `runsBusy` 的竞态；空列表提示和刷新按钮现在等待当前代次列表完成。
- 新增一条针对真实交错顺序的合成回归，修复前稳定复现、修复后1 passed/108 skipped；TypeScript与`git diff --check`通过。Lorentz首轮的取消/完成态两个P3已返修，Euclid独立终审P0–P3=0。实现提交[4872d4d](https://github.com/RicheTB/voice-knowledge-assistant/commit/4872d4d9102ca0bd6c84d3bebec0584f3fe168e4)已同步Draft PR #42。T-077/M8/MVP整体仍开放；无模型/provider/网站调用或费用。任务票：[DEV-060](docs/tasks/DEV-060.md)。

## DEV059 — 模型设置并发刷新状态保护

- 修复设置页旧操作提前清除新操作忙碌态；统一代次保护覆盖配置刷新、授权保存和撤权。三条合成并发回归分别覆盖乱序状态提交、旧读取迟到、撤权被新加载取消后的授权状态；授权保存并发没有单独测试。
- 定向结果3 passed/22 skipped，TypeScript与diff检查通过；Locke最终独立复核P0–P3=0。提交4ec2a03已快进同步Draft PR #42且远端head匹配。T-077仍部分通过，M8/MVP验收仍开放。无模型、网站或供应商调用与费用；任务票：[DEV-059](docs/tasks/DEV-059.md)。

## DEV058 — 检索空态引导与窄屏体验

- 检索空态从“导入 TXT 并等待任务成功”改为“在采集资料添加本地文件或指定网址，等待索引完成后再检索”，覆盖产品支持的来源入口并准确区分采集完成与索引完成。
- 增加空态文案定向回归；Ego Lite 合成浏览器在 390×844 CSS px 核对视口/document/body宽度，并通过登录DOM与工作区截图作视觉检查，无横向溢出；320×740 CSS px 的登录页和工作区DOM越界元素检查为空。M8 整体验收仍开放。
- Node 24.22.2 单测 1 passed；Averroes独立上下文终审P0–P3=0；无真实资料、模型、外部网站或费用。任务票：[DEV-058](docs/tasks/DEV-058.md)。M8整体仍开放。

## DEV057 — 本机备份/恢复 CLI 端到端回归（已推送到Draft PR #42）

- 在隔离 PostgreSQL 17 合成根中实际执行本机 `init`、`backup`、`restore` CLI，验证 `vka_chat.knowledge_proposals` 进入 FORMAT3 inventory；恢复后提案状态与原文引文完整一致。
- 恢复根保持 `restore_hold=true`，普通 `run` 在服务启动前被拒绝；e2e 节点 1 passed/6.32s。Ruff 与新增代码范围的格式检查、`git diff --check`通过。
- 专用测试封装验证 PostgreSQL/Redis/Web 二进制及合成资产，但跳过未安装的推理依赖导入；不执行模型、不调用外部服务或产生费用。Ptolemy最终只读复核P0–P3=0；提交[f095d39](https://github.com/RicheTB/voice-knowledge-assistant/commit/f095d396a7bc58a8c73dcd32b2ff3adc0ec9935b)已快进同步到Draft PR #42。正式用户数据恢复、费用/删除尾账及M9签收仍开放。

## DEV056 — 主题知识提案备份与隐私删除回归

- 针对DEV055新增的chat 004知识提案数据，扩展FORMAT3 inventory/恢复漂移检查与隔离PostgreSQL真实dump/restore回归：检查提案状态和原文引用跨备份恢复后保持一致，再验证恢复后的主题隐私删除重放清除提案。
- 本机备份手册补充主题提案及其原文证据属于FORMAT3备份的私人内容。
- 使用合成资料与隔离PG；不调用模型、供应商或外部网站，不触及用户数据库。M9用户验收仍需用户填写。

## DEV055 — 证据绑定的主题知识提案审核（工程切片已推送，PR保持Draft）

- Web提供显式候选导入、原文证据/时效/冲突查看及CAS接受/拒绝；提案与对话memory和prompt分离，只有确定性关系标记来源，无模型或外发调用。
- 新增chat SQL 004、API、前端面板及主题隐私预览/清除；当前source version、quote offset和活动generation任一变化都会阻止接受旧提案。
- 提案身份包含generation；重建索引后旧提案保持过期，重新显式导入可产生当前代次提案。同主题历史上限500条；达到上限后拒绝继续导入，现有候选仍可读取审核。
- 普通本机根可显式002/003→004，使用v2 intent/report记录行数据、004表结构和旧回执摘要，支持提交后报告写入中断恢复。已激活的DEV042 receipt-bound旧003目标尚无004后继回执，`migrate-chat`明确拒绝，不宣称可升级；详见DEV055与chat-core。
- 验证：隔离PostgreSQL 17.11定向组合9 passed/574 deselected，含002/003升级、中断恢复、pre-004回执形状、004迁移重复性、代次重导入、历史上限与purge；API/迁移回归80 passed；知识/隐私UI 33 passed；`npm run build`通过。Ruff check和diff检查通过。
- 独立二审发现迁移重复性测试仍只期望001–003，已把004加入账本预期并复跑9项PG组合通过；Ptolemy最终只读复核P0–P3=0，未运行测试。Ruff format全文件检查仍因仓库既有大文件未格式化而失败；未格式化整文件以免产生无关差异。客户端验证实际Node 23.11.0，仓库声明24.22.2。
- 后续格式检查发现新加的PG测试文件需排版，已单文件格式化；5项隔离PG回归通过，Ruff check和单文件format check通过。Ptolemy只读确认仅有两处换行变化、P0–P3=0，未运行测试。剩余6个较大既有文件仍会被ruff format建议重排，未扩大格式改动。
- 实现提交[b209bf1](https://github.com/RicheTB/voice-knowledge-assistant/commit/b209bf11b306eb7f813d46678a5e517c4e157f5b)已普通快进同步到[Draft PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)，GitHub核实head与提交一致。PR仍open/Draft，未合并、未转Ready。
- 仅合成数据；此工程切片不代表真实问答质量或最小MVP整体验收。当前DEV055工程切片已交付审查，R-037/MVP整体验收仍开放。

## DEV054 — 模拟试用不再回显无关证据

- 模拟回答只响应明确的固定问题类别，并要求当前证据包含对应完整原句。自由提问、资料类别不匹配/混合或不完整分歧都拒答，不再把首条检索片段冒充答案。
- 保留已记录的地点、费用、开放时间、借阅规则、概览、部分回答与双来源分歧试用夹具。该改动只提高合成试用的诚实边界，不修复真实检索/模型质量；T-031继续标红。
- 所有固定目录回答均改为整批当前证据白名单，固定概览只逐字引用当前最多3个唯一chunk并标明未作语义判断。最终定向Python回归44 passed/24 deselected，Ruff、format、diff通过；Ptolemy第五轮只读终审P0–P3=0。概览两项专门单测未纳入本轮名称筛选且未重跑；概览实现未改动。此改动不修复真实检索/模型质量；无真实网站/供应商访问或费用。

## DEV053 — 冻结检索质量分数诊断（工程切片关闭；T-031仍红）

- 为冻结合成题集追加 dense、FTS、hybrid 各自 Top-10 的证据 ID、名次和原始分数诊断；未改变排名算法、题集、gold、门槛、dense 生产默认或缓存策略。原始分数不是回答置信度。
- 新增8项边界单测；隔离 PostgreSQL 17唯一节点通过。计时修复前后两次执行同一节点，按1项独立测试计数。Ruff、格式、py_compile和diff检查通过；Parfit最终只读复核P0–P3=0。
- `quality-v2.json`显示 dense 无答案空结果0/2、hybrid Recall@5=.9333且q10正确证据跌出Top-5；当前小样本不支持安全全局余弦拒答阈值。保持dense默认，T-031继续标红；此诊断不证明真实回答忠实度、引用质量或供应商费用。
- 仅冻结预编码向量与本机隔离PG；未加载权重、未调用模型/供应商、未访问外站、无费用。实现和回滚边界见[DEV-053](docs/tasks/DEV-053.md)及[评测报告](evals/dev053-retrieval-diagnostics-v1/README.md)。

## DEV052 — 渐进主题首轮概览模拟闭环（工程切片关闭；R-008/M3整体仍开放）

- 模拟试用可从固定目录选最多3个候选进入渐进主题首采草稿；每次候选选择都会清除同意状态。候选逐项显示已在草稿、可添加或无法添加；普通采集/补采不要求重新授权，首采超限时提示修正。建题不采集，用户仍需复核并显式启动首采。
- 普通首次浅采集完成并索引后，试用界面才提供“准备主题概览问题”；只切到聊天并预填可编辑草稿。创建/选择会话后需由用户显式发送，模型配置、数据范围、预算、响应持久化和恢复沿用现有 Chat 门禁。Worker完成不会暗中发起模型调用。
- `trial_support` 对固定概览问题仅从当前最多3个唯一、有chunk ID的证据块生成带引用模拟摘录；无可引证内容时拒答。试用仍用MockTransport，不访问真实模型或网站。该 fixture 不证明语义质量、自动研究或真实外发行为。
- 最终定向UI回归10项通过（69项筛除）；模拟回答Python回归2项通过（48项筛除）；客户端TypeScript检查与Vite生产构建、`git diff --check`通过。实际Node为23.11.0，而仓库声明24.22.2。
- 首轮界面返修两个受影响UI测试文件32/32通过，TypeScript/Vite生产构建和diff检查通过；此前Python合成回答2项回归保持原证据。本机临时PostgreSQL与MockTransport浏览器流程走通建题、一次首采、索引、概览草稿、显式发送和历史重读；回答引用一段当前原文。无真实外站、供应商调用、密钥或费用。
- Chandrasekhar对原功能终审P0–P3=0；Nash对最终候选UX返修复审P0–P3=0。纯UI提示/URL判定最后微调后没有重跑临时PG流程；两份受影响UI测试已覆盖。PR #42仍为Draft，未合并。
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
- DEV046 v0.8.0：本地复审发现chat账本已是目标版本、但缺迁移报告/intent时，`migrate-chat-local`会在恢复数据库准入前提前返回；改为验证后沿统一路径恢复初始准入。精确隔离PG17回归1 passed。Gauss独立复核因账户使用限额未返回结论，最终独立复核仍待完成。
- DEV046 v0.9.0：Kepler返修复核发现旧activated receipt-v2在聊天审计报告之后有正常新写入时仍无法绑定证明。现在该阶段锁定schema并允许新增聊天数据，activation_pending仍按激活进度核验数据快照。3项定向单测、PG17迁移/激活/中断恢复端到端1 passed/35.68s及静态检查通过；Kepler最终只读复核待回，DEV046/MVP不签收。
- DEV046 v0.10.0：Codex复核发现并补两项迁移边界回归：pending receipt在`target_restore_hold_cleared=false`时拒绝数据漂移；activated旧receipt-v2/audit-v2含intent允许报告后正常写入并绑定。PG17端到端1 passed/37.04s；marker修复见v0.11.0。
- DEV046 v0.11.0：修复audit-v2 marker摘要未与durable intent逐值比对、audit-v1未与当前已验证marker比对的问题；两条篡改负例均拒绝且receipt SHA不变。PG17端到端1 passed/37.28s，3项定向单测和Ruff、py_compile、diff检查通过；Kepler最终复核待回，DEV046/M1–M9仍开放。
- DEV046 v0.12.0：pending恢复前验证现场marker，确保漂移时receipt、配置、账务投影和目标准入不变；加入独立intent摘要负例，修复漏键单测fixture；普通本机启动改为schema-only验证，Web partial正文校验与服务端一致。PG17端到端1 passed/37.94s、5项单测、前端70项与production build通过；最终独立复核待回。
- DEV046 v0.13.0：修复旧receipt-v2/report-v1在source/target hold效果写入后崩溃的续行缺口、journal消费前marker检查、重复`migrate-chat`误关闭开放准入，以及activation report SHA与receipt绑定检查遗漏。无报告旧根先持久化报告再标记step/绑定receipt，硬退出后首个公开CLI可接管仍运行的PG并保留开放准入。PG17.11迁移CLI端到端1 passed/43.20s、旧无报告恢复2 passed/31.10s、54项迁移单测、Ruff/py_compile/diff检查通过。Aquinas的3 P1/1 P2已修；Socrates因usage limit未返回结论，不能记为独立复核通过。PR #42继续Draft，M1–M9/MVP未签收。
- DEV046 v0.14.0：提交`a160a72`触发Ubuntu 24.04 Actions run [45550772648](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45550772648)，固定24-case迁移矩阵及完整性检查通过；DEV046独立终审和M1–M9仍开放。
- DEV046 v0.15.0：receipt格式4增加独立legacy chat迁移证明摘要；迁移接管与context teardown使用PostgreSQL smart shutdown，拒绝新连接并等待已有客户端；修复mode-000 socket目录恢复顺序和CLI测试就绪判断。隔离PG17重点组合4 passed/99.75s，扩展后的入口/teardown连接竞态用例复跑1 passed/8.50s，迁移单测195 passed，Ruff/py_compile/diff检查通过。Maxwell对迁移恢复差异只读复核P0–P3=0；旧CLI仅支持receipt formats 1–3，format 4写入后不可直接回滚到旧CLI。DEV046整体、M4真实模型语义与M1–M9仍开放。

## DEV042 状态与历史记录（历史技术范围完成，PR #42仍为Draft）— 更新至 2026-11-25

- DEV042 v0.73（Linux catalog差异修复待复验）：第二次Ubuntu run [45294531377](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45294531377) 为11 passed、13 failed/182.06s；271列差异均定位到`attoptions`。PostgreSQL 17将不可由DDL设置的内部`pg_attver`放在该字段；快照只剔除该键，保留用户属性选项、FDW选项及独立逐行校验。CI诊断收敛为字段计数，不再生成包含列身份/hash的文件。15项catalog单测、Ruff、py_compile、harness compile和diff检查通过；Linux精确24项矩阵待新提交Actions复验。PR #42仍Draft，DEV042/MVP未签收。详见[DEV042](docs/tasks/DEV-042.md)。

- DEV042 v0.74：Jason复核发现`LIKE 'pg_attver=%'`中的下划线会扩大过滤范围，改为按option键精确比较并增加相似名称回归；16项catalog测试通过。随后Ubuntu run [45297495703](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45297495703)的24项矩阵为22 passed/2 failed/224.45s。
- DEV042 v0.75：两项SQL006成功路径在PG17.11本机复现，确认catalog比较失败只因`attoptions`的`NULL`被COALESCE转换为空数组。移除该COALESCE、保留精确内部键过滤；两个PG集成场景和27项catalog/delta单测通过，Ruff、py_compile、diff检查通过。Linux全矩阵待推送后重跑；PR #42保持Draft，DEV042/MVP未签收。只用隔离合成数据。
- DEV042 v0.76：Dalton独立复核指出相似键单测只重写了Python过滤逻辑，未执行生产SQL（P2）。提取生产`attoptions`子查询为共享表达式，并新增PG17直接执行回归，覆盖NULL、空数组、内部键和相似属性。两个迁移路径和属性投影共3项PG测试、27项catalog/delta单测以及静态检查通过；Dalton最终只读复审P0–P3=0，Linux矩阵待推送后重跑。
- DEV042 v0.77：提交`785e552a5a938af328c8376bfbc23ecbb9c69d67`的Ubuntu 24.04 Linux矩阵通过：24 passed/194.26s，workflow精确校验24个唯一用例、0 skipped；同SHA PR run [45302343400](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45302343400)成功。Dalton最终复核P0–P3=0，DEV042任务关闭。PR #42仍Draft，FIRST-TRIAL M1–M9与首个可交付MVP验收继续开放；只用合成数据。
- MVP交付文档v0.78：同步README、FIRST-TRIAL、本机手册与连续计划，区分main 0.38新根限制和Draft PR #42已通过Linux门禁的固定profile显式迁移；M1/M9与用户验收仍开放。仅文档更新，未运行测试。
- DEV042 v0.79.0：补齐普通迁移操作顺序，`migrate-sql006`成功后先用`verified`回执SHA执行`migrate-chat`，再生成激活报告。
- DEV042 v0.80.0：receipt-v3绑定旧激活报告续行所需chat迁移SHA；已激活根复查只锁schema，允许正常新增聊天；step 3账单冻结事务显式提交并由隔离PG17激活集成用例核验。DEV042技术范围和MVP签收状态以任务票为准。
- DEV042 v0.81.0：普通本机chat迁移路径已覆盖账本目标版本且缺回执的现存root；验证后恢复数据库初始准入，隔离PG17旧002迁移用例1 passed。DEV042技术范围和MVP签收状态以任务票为准。
- DEV042 v0.82.0：跟踪旧activated receipt-v2在迁移聊天审计报告后已有新写入时的安全续行；完整PG17迁移端到端1 passed/35.68s，3项定向单测及Ruff、py_compile、diff检查通过。此次返修由DEV046管理，DEV042历史范围结论不变；独立复核待回，PR #42和MVP仍未签收。
- DEV042 v0.83.0：PG17端到端补测pending数据漂移拒绝与activated旧audit-v2报告后正常写入时继续绑定；1 passed/37.04s，3项定向单测与静态检查通过。
- DEV042 v0.84.0：audit-v2 marker摘要与durable intent绑定，audit-v1/v2均校验当前已验证marker；篡改报告被拒且receipt SHA不变。PG17端到端1 passed/37.28s，3项定向单测和静态检查通过；Kepler最终复核待回，PR/MVP仍未签收。
- DEV042 v0.85.0：补pending恢复前marker门禁、intent绑定独立负例、schema-only本机启动检查及Web partial正文契约；PG17端到端1 passed/37.94s、5项单测、前端70项/build通过。Noether列出的阻断项已返修，最终只读复核待回，PR/MVP仍未签收。
- DEV042 v0.86.0：同步旧receipt崩溃续行、activation report SHA/journal顺序、旧无报告目标PG接管及开放准入保留修复。PG17隔离迁移用例1 passed/43.20s、兼容恢复2 passed/31.10s、54项迁移单测和静态检查通过；最终独立复核未完成，PR #42仍Draft，M1–M9/MVP未签收。
- DEV042 v0.87.0：确认DEV046兼容性提交`a160a72`的Ubuntu 24.04 run [45550772648](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45550772648)固定24-case migration matrix和完整性验证通过；不改变DEV042历史范围状态，PR/MVP仍未签收。
- DEV042 v0.88.0：同步DEV046迁移兼容性后续修复：两处PG停机路径采用smart shutdown，覆盖停止竞态中的现存客户端与新连接拒绝；PG17测试4 passed/99.75s，扩展连接竞态回归1 passed/8.50s，195项迁移单测和静态检查通过，Maxwell只读复核P0–P3=0。DEV042历史范围不变，PR #42仍Draft，MVP仍未签收。

- DEV043补采后恢复问题草稿：索引完成时可从持久回执把原问题带回聊天输入框并聚焦；完整补采身份校验、拒绝字符警示与历史响应恢复均有回归覆盖。两文件121项定向前端测试及类型检查/生产构建通过，Pascal独立只读复核P0–P3=0；不新增API/schema/模型调用。更新模拟试用手册指引；M3整体尚未签收。任务与回滚边界见[DEV043](docs/tasks/DEV-043.md)。
- DEV044修复DEV043真实模拟流程中的集成缺口：历史响应因索引变化返回409后，旧回答/引用仍失效，但原response绑定的补采回执可继续只读查看并恢复问题草稿；刷新历史前禁止发送，不自动POST。前端新增回归16项通过、生产构建通过，并完成一次合成浏览器端到端验证；1次模拟网页fixture请求、0次模型调用、0费用。任务与回滚边界见[DEV044](docs/tasks/DEV-044.md)。M1–M9与MVP用户签收继续开放。
- DEV045修复历史核验期间旧 SSE/GET 的迟到 `finally` 提前释放新请求忙碌锁的问题。忙碌状态绑定到 `Requests.revision`，新增一条延迟历史核验回归（1 passed、16项按名称跳过），类型检查与生产构建通过；Gibbs最终复核P0–P3=0。详见[DEV045](docs/tasks/DEV-045.md)。

- DEV042状态：技术范围已完成。最新分支提交[df390ee](https://github.com/RicheTB/voice-knowledge-assistant/commit/df390eea70dbf568d2ccf531a41c1d73d4c78a51)触发Ubuntu 24.04 run [45312456535](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45312456535)，24 passed/190.48s，固定allowlist核验24 unique、0 skipped；此前run [45302336392](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45302336392)同样通过。Dalton最终只读复核P0–P3=0。PR #42仍Draft；FIRST-TRIAL M1–M9与MVP整体验收继续开放。历史实现、故障修复和限定证据见[DEV042任务票](docs/tasks/DEV-042.md)。
- DEV042 v0.71（状态同步）：v0.70实现与文档已推送至`codex/dev042-safe-cross-schema-migration`，提交[`20c47fc52b257f8c3bd4d6a79b833d932e94e4b9`](https://github.com/RicheTB/voice-knowledge-assistant/commit/20c47fc52b257f8c3bd4d6a79b833d932e94e4b9)。Hilbert对v0.70文档复核P0–P3=0；v0.71最终文档复核P0–P3=0；上一轮提出的CHANGELOG摘要P3（缺少16项/150.73秒）已补齐。当前可用GitHub接口未提供该提交的Actions运行结果；Linux门禁保持未核实，不声明通过。DEV042未合并/签收，MVP继续开放。详见[DEV042](docs/tasks/DEV-042.md)。
- DEV042 v0.72（Linux差异诊断进行中）：Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42) 首次Ubuntu 24.04 run [45292007439](https://github.com/RicheTB/voice-knowledge-assistant/actions/runs/45292007439) 安装依赖与锁定环境通过，但24项矩阵为11 passed、13 failed（192.72s）。失败集中在预恢复快照`columns`节比较（两侧各271行，inventory一致）。测试CLI现仅为失败诊断保存schema/table/column标识、字段标签与字段SHA，不保存原始默认表达式或字段值；跨平台差异根因未确认，Linux门禁保持失败，DEV042/MVP不签收。详见[DEV042](docs/tasks/DEV-042.md)。
- DEV042 v0.70补齐Linux能力的PG队列测试运行器与Ubuntu 24.04迁移矩阵workflow；在macOS/PG17.11完成16项受影响回归，并重跑完整24项矩阵（150.73秒通过）；workflow同款JUnit规则确认24个唯一case、0 skipped。运行器以标记的私有根界定清理，失败/中断保留现场，安全收尾pytest进程组。Hilbert对v0.70文档末次复核P0–P3=0，v0.71最终文档复核P0–P3=0；代码已推送，Linux Actions运行结果待核验。完整回执及平台边界见[DEV042](docs/tasks/DEV-042.md)。DEV042和MVP仍开放、WIP未合并。

- DEV042 v0.69修复迁移PG启动哨兵信任与回滚耐久性：先保存`postmaster.opts`旧字节/缺失状态，再发布唯一restart-port哨兵；READY必须等当前PG写入runtime-port行；spawn失败精确恢复旧状态。fsync失败后pending保持，清理重试原子恢复或父目录同步。另修复wait scope内spawn失败恢复SIGCHLD过早。8项离线定向、2项进程spawn测试、PG17.11 `spaces`迁移1项及Ruff/compileall/diff检查通过；Bernoulli最终只读复核P0–P3=0，完整24项矩阵和Linux真机未重跑/未验证。v0.63的历史24项矩阵来自未提交工作树，准确tree SHA未保存；`eeff64f`是v0.59快照，不作为v0.63测试源码锚点。DEV042与MVP仍开放，WIP未发布、未合并。[DEV042](docs/tasks/DEV-042.md)

- 整票终审返修：保留历史PG启动回执表示并完整重扫；SIGALRM作为迁移取消传播，在PG启停和receipt/SHA交接完成后递送。endpoint context format2仅允许迁移receipt digest变化，其他配置仍绑定；旧format1要求精确SHA。补FD失败清理，E2E异常SIGTERM/残留验证/保留现场和显式禁用代理与重定向。308离线、7种真实PG17 deadline故障注入及7项helper回归通过，追加两库清理整体取消保护与外层身份核验收尾、首配置写入保护和去速度依赖的预算用例；12种deadline独立边界已逐项通过；进一步按本次启动时捕获的postmaster身份限制补偿清理，kernel argv保留空格参数，失败收据在解锁前落盘，在后续复审中进一步区分启动尝试/成功/身份，把expected身份带到最终停库；新增3项真实PG所有权反例、360离线通过，18种不同PG场景已有当前源码通过证据，拥有的PG停止动作进一步改为直接对登记PID发SIGINT并有界等待；最后核验后替换实例反例通过，其余18项受影响PG复验与末次独立复审进行中。[DEV042](docs/tasks/DEV-042.md)

- 本轮收口整票审查发现：run目录先私有staging、manifest与endpoint context fsync后再原子改名发布；reconcile先验证已持久原回执以支持“回执已写、恢复块未清”重试；PG启动后尚未回调登记时记为`launch_unverified`；历史配置摘要可变但API端口与PG system ID仍须匹配。`migrate-restore`现在对完整流程使用30分钟wall-clock deadline，并屏蔽根目录mkdir到设备/inode登记之间的SIGALRM窗口。两个受影响单测模块302项通过；Hegel针对回执重放与endpoint身份定向只读复核P0–P3=0、未运行测试。DEV042整体仍未完成。[DEV042](docs/tasks/DEV-042.md)
- G补充：PG17.11同一迁移目标完成激活后首次正常启动、Bearer API鉴权、合成`account-resume`、有序停止及再次启动，集成1项通过。近限额实测每行ROW文本63MiB、2行与8行均匹配；比较客户端峰值RSS为654.17/666.33MiB，比较时间2.066/8.061秒。该测量只说明此PG行比较器的两个合成样本，不代表8GiB dump或完整30分钟迁移资源界限；方法和限制见[资源测量报告](evals/dev042-migration-resource-v1/REPORT.md)。

- F2 `serve()`通过最新代码的真实PG17.11/Redis8.10.2验收：Bearer API返回200/空主题、Redis PONG，SIGTERM后manifest `stopped`，PID/组、PG状态、PID/socket、run扫描和API端口复核均通过。对已登记PG PID发送SIGKILL后报告`owned_service_exited`并进入`manual_recovery_required`；同根恢复校验system identifier、fast stop、SHA绑定`run-reconcile`后到`reconciled_failed`。修复异步PG身份探测与关停竞态、工作组不确定时保留依赖、恢复失败原因误覆盖，以及macOS `TIME_WAIT`端口误报和wildcard监听漏检。F2相关套件308项通过，Ruff、compileall、diff check通过；James最终只读复核无阻塞发现、未运行测试。DEV042其余故障矩阵、整体返审和G验收待完成。[DEV042](docs/tasks/DEV-042.md) [真实服务报告](evals/dev042-serve-lifecycle-v1/REPORT.md)

- F2进程探测与reconcile前序复核共30项安全/契约发现已逐项修复；本轮补齐PG PID替换/缺失、shutdown uncertainty、过期探针、初次探针超时、恢复journal写入失败、loopback/wildcard监听及TIME_WAIT回归。macOS读取原始argv、Linux保留含`=`路径，最终manifest与恢复块在F1锁内复核。[DEV042](docs/tasks/DEV-042.md)

- B2 `inspect-source --preflight`：固定旧FORMAT3 profile/PG-only根映射，检查PG17/vector/迁移账本、所有数据库client backend、来源删除/活跃索引代次profile与账务尾账，并排他生成0600内容无关报告。92项相关定向测试通过，Franklin第三轮静态复核无发现并签收模块；隔离PG17端到端验收待做，未迁移或访问真实数据根。[DEV042](docs/tasks/DEV-042.md)
- F1 service-run持久状态模块由Turing修复活跃/unknown PGID唯一性和CAS并发测试同步点；175项模块测试通过，Linnaeus独立静态复核无发现并建议签收。模块尚未接入正式运行器。[DEV042](docs/tasks/DEV-042.md)
- A `account-resume` 已由Cicero提交 `b09ad2c`、`d8444e0`、`a114d17` 并集成；Hegel第三轮静态复核P0–P3=0并签收。作者报告35项单测、10项隔离PG17用例通过；确定提交前后中断分类，不重放已提交操作。[DEV042](docs/tasks/DEV-042.md)
- C1 只读catalog快照器提交`b19f762`：固定17节catalog投影；校验PostgreSQL 17只读事务、search_path、timezone、datestyle、intervalstyle、row_security、bytea_output和extra_float_digits，named cursor逐行读取并受10,000行/64MiB上限约束。源/目标真实PG17集成留在G阶段。[DEV042](docs/tasks/DEV-042.md)
- B3a/B3b CLI已接线：`inspect-source --prepare-cleanup`生成purge摘要清单；`--bind-backup`重新核验P/Q/M/D与源状态。B3b现用READ COMMITTED锁定事务，在取得业务表、catalog基表和sequence锁后读取旧FORMAT3 inventory/catalog，TEMP归一操作强制rollback；RR/READ ONLY预检和C阶段source-vs-target只读比较保持独立。Mill、Franklin独立复核P0–P3=0；G阶段38项隔离PG17集成已覆盖B3备份绑定及迁移链路。源状态漂移仍阻断verified/activation。[DEV042](docs/tasks/DEV-042.md)
- C2新增源/目标快照比较器：逐表用类型输出文本及长度前缀算SHA，保存序列值与catalog节摘要；拒绝RLS过滤，固定影响文本的GUC，游标每次取1行，限制对象/行/投影大小和差异明细。按复核修正catalog标量列投影、布尔/整数比较和嵌套深度上限，并减少大快照相等比较的临时内存；33项synthetic cursor/纯比较测试及Ruff/format通过。Sagan最终静态复核无可执行发现（P0–P3=0）；未接入restore CLI或PG17。[DEV042](docs/tasks/DEV-042.md)

- G迁移集成验收由Codex在隔离PG17完成：38项通过，覆盖30参数/28物理位置故障矩阵、双根恢复、SQL006、激活/中止以及表写/sequence nextval/catalog DDL并发阻断；补修目录锁定快照时序、步骤4准入校验与Python命令误判。独立复核指出测试harness动态端口选择有低概率TOCTOU P3。仅使用合成数据，DEV042未完成。[DEV042](docs/tasks/DEV-042.md)

## 0.38.0 — 2026-11-20

- 持久化原文显式关系，随 PostgreSQL 索引代次保存；实体查询不再受 64 个可见全文片段的旧扫描上限影响，并在查询时过滤已替换/删除来源。[DEV041](docs/tasks/DEV-041.md)
- 本机正式运行器目前仅支持以 0.38.0 初始化新数据根。旧版数据根没有已签收的跨 schema 迁移/回退流程，必须保留在原兼容版本；不要用新包直接运行旧根。

## 0.37.0 — 2026-11-06

- 分歧答复可生成两项定向核对建议。读取和选择都复核当前答复与资料版本。选择后预填手动补采问题及缺口，采集网址由用户填写。[DEV040](docs/tasks/DEV-040.md)

## 0.36.0 — 2026-11-06

- 新增“资料说法可能不一致”答复。模型提出分歧时，服务要求两份当前来源各有一条可定位引文，并用原文生成保存与回放的正文。
- 模拟试用新增两份预约资料。上传后可在回答、历史和文本事件中核对两种说法。[DEV039](docs/tasks/DEV-039.md)

## 0.35.0 — 2026-11-06

- 新回答中的明确位置陈述须由同一来源版本的连续上下文和对应引文完整支持。无法确认时保存固定说明、模型与实际用量。
- 使用留存的检索片段重放 DEV016 错误位置反例。独立检查补上跨句引号的归属问题。[DEV038](docs/tasks/DEV-038.md)

## 0.34.0 — 2026-11-06

- 支持按实体查询当前主题全部可见片段中的入向和出向关系。结果优先展示直接关系，并保留两步路径、引文与来源版本。
- 本机工作区收到索引发布通知或用户显式刷新来源时，清除旧检索和关系结果。[DEV037](docs/tasks/DEV-037.md)

## 0.33.0 — 2026-11-06

- 检索页可查看当前候选原文声明的关系与两跳路径。每条关系附精确引文、来源版本和字符位置。索引变化时提示重新检索。
- 新建的模拟试用资料自带两条声明。已有工作区可上传自备标注资料。[DEV036](docs/tasks/DEV-036.md)

## 0.32.0 — 2026-11-06

- 模拟试用可按关键词发现三篇固定示例网页，只将用户所选网址加入草稿。采集沿用主题的主机授权、截止时间和显式提交。详见[DEV035](docs/tasks/DEV-035.md)。

## 0.31.0 — 2026-11-06

- DEV034会话目录、创建和历史回执先校验结构/主题/身份/排序/分页游标，异常数据不进入渲染；失败可显式GET恢复，未知创建保留原ID不重复POST。
- 首屏历史刷新清除旧游标；失败后不得跳过缺失首屏加载后页或解锁发送。保留原崩溃及独立P2证据，修正旧测试中与实际API不符的分页/跨主题fixture。
- 无后端逻辑/schema/外部依赖变化，仍仅合成数据验证，详见docs/tasks/DEV-034.md。

## 0.30.0 — 2026-11-06

- 修复合法主题ID personal与个人记忆组件key冲突：切范围必清旧编辑/删除确认与在途请求，避免误向个人范围发送旧主题删除。
- DEV032记忆写后读回失败时恢复“刷新记忆”，读到有效当前状态前仍锁住写入，不重发保存/忘记。记忆回执校验范围、格式、唯一键与CAS版本，异常数据不进入UI。
- 任务列表在隐藏/恢复、刷新版本变化时等旧fetch及JSON真正结束后再读，保持单在途；取消期间/结果未知不恢复自动读取或重发POST。
- 任务列表与取消回执先校验再使用，拒绝非法/跨主题/重复任务；切换主题隐藏旧列表。无schema、外部依赖或模型调用变化，证据见docs/tasks/DEV-032.md。

## 0.29.0 — 2026-11-06

- DEV031完整模拟流程体验后优化：首采集状态查询500ms；后台暂停并保持单请求、失败退避和有限查询。
- 手机布局将检索移至上传后，提供跳转；高级完整TXT导入默认折叠但保留进行中状态和未知key恢复。退出文案明确为退出登录。
- 手动采集与自动补采完成后刷新来源/任务并清理旧检索；不自动重复提问。授权快捷1h/24h/7d只填写期限，使用绝对时间修复DST回拨；权限范围拒绝提供记忆/授权处理指引。
- 无新schema、依赖、模型或真实外呼；验证及全部失败记录见docs/tasks/DEV-031.md与evals/dogfood-ux-v1/。

## 0.28.0 — 2026-11-06

- DEV030：显式保留模拟工作区与独立双击入口；正常stop保留资料/对话/偏好/模拟账本，重开不seed、不清unknown或重发回答，轮换令牌。原临时入口仍退出清空。
- 新trial.json模式标记、私有路径/文件/锁及运行资源绑定；复用正常PG配置/身份核验。只有完整正常停止才可继续，未完成状态或版本变化保留现场并拒绝，不自动迁移。
- 独立发现ambient libpq环境及API线程异常未闭合，已清PG*/VKA_并捕获异常/未请求退出、关闭后再次核验。Fix1实际两次正常启动与相同HTTP/SQL状态通过，spent78/unknown reserved9为模拟数字，第二次替身调用0、旧令牌401。
- 无新增依赖/供应商/模型下载/真实费用。首合成费用probe快照错误被正确拒绝；原失败保留。默认sdist误收未跟踪测试链接而失败，未交付，改为明确wheel构建。依赖原样、当前editable0.28；证据与成员见docs/tasks/DEV-030.md。

## 0.27.0 — 2026-11-06

- DEV029：显式upgrade-restore绑定原manifest字节摘要和版本变化确认，已知FORMAT3源版本恢复到全新根；保持相同SQL、迁移、Python/外部包、模型和snapshot helper，只允许记录本项目代码/启动器/Web等变化。
- 普通restore门禁等价保留。目标runtime前后复验、完整catalog/行/序列核对和私有回执成功后才ready；原库/备份不改，hold与unknown保留，不自动开启业务。
- 独立200项离线覆盖及实际0.26 wheel→0.27 wheel正常PG恢复、已有删除回执核对；首验证脚本表名错误与归档JSON层级错误保留，纠正后未重复种入未知费用或重跑已完成操作。开发环境已恢复editable0.27。
- 无新依赖/迁移/服务；跨schema升级、完整尾账/解除hold、DEV015异常信号和真实供应商质量仍不据此通过。证据见docs/tasks/DEV-029.md及evals/versioned-restore-v1。

## 0.26.0 — 2026-11-06

- 新增模拟试用启动检查、macOS双击入口，复用现有临时试用进程；不下载/安装/自动构建，缺条件静态提示。
- 检查已安装直接依赖、同仓库包、可服务的完整Web构建和PG17/pgvector；保持原模拟与临时数据边界。
- 首次试用文档补M1–M9用户操作记录，区分可操作工程流程和真实质量/持久恢复验收。

## 0.25.0 — 2026-11-06

- DEV027：停机锁内的财务/删除投影导出与纯文件比较；统一只读快照、严格schema/摘要/实例身份，10,000行和16MiB上限，不泄漏正文/凭据或核账说明。
- 区分备份后的删除遗漏、费用状态/金额变化和未决占额；检查次级唯一身份、账目汇总、授权主题关系和已释放却有费用。
- 私有独占文件与目录FD固定；相同投影也不授权恢复上线，不修改hold、不重放或自动清账。无新依赖/迁移。

## 0.24.0 — 2026-11-06

- DEV026：显式上传后先进行20MiB以内的本机文件读取，完成时复查15秒截止，再登记恢复key并发送内存Blob；保持原始二进制和媒体，不发送文件名。
- 读失败/超时明确未发送并允许重新选文件；切主题/卸载/登出取消读取，迟到与重复点击不产生POST。
- 真正POST后的超时、无效响应或恢复404保持原未知锁。无新API、依赖或迁移；高级完整TXT批次入口保持原契约。

## 0.23.0 — 2026-11-06

- DEV025：显式临时模拟试用入口，固定示例来源、模拟摘录/向量/费用，真实PG任务自动推进，正常退出清理自有数据。
- 通用七步首次使用引导、准确的本机模型配置帮助与操作手册；不预授预算或保存凭据。
- trial配置不继承环境/密钥；失效索引领取不会停止无关任务，不重新提交旧任务。无新依赖、API或数据库迁移。

## 0.22.0 — 2026-11-06

- DEV024：从DEV015草稿整合正常本机前台启动、停写备份和新根恢复；完整PrivacyRepository迁移，FORMAT3逐表核对privacy/research等七schema，缺失/未知项目schema拒绝。
- 停机锁保护的删除清单导出、恢复hold重放及原key回执恢复；复用privacy CLI并显式禁dotenv，不自动解锁hold、退款unknown或调用模型。
- 无新依赖，原catalog helper不变；FORMAT2旧草稿不兼容、跨版本自动升级未提供；原异常信号动态验证限制保持，操作见docs/LOCAL-RUNBOOK.md。

## 0.21.0 — 2026-11-06

- DEV023：预授权精确网址的零候选自动补采；同响应一次决定、同问题同授权版本去重、次数和请求额度PG预占，固定一轮且不自动再回答。
- 空主题入口由PG核对原件/待索引正文/向量事实；提交及交付再校验，未就绪或故障不冒充无证据。
- Web策略/进度/取消与严格topic/supplement回执；策略更新CAS，未知只读恢复；主题隐私清除包括研究政策/决定。
- 新queue006，无新依赖；停API/所有Worker显式迁移。真实网络搜索/语义多轮研究/答案质量仍未完成，升级回退见docs/automatic-research.md。

## 0.20.0 — 2026-11-06

- DEV022：整个主题的明确隐私清除，应用正文/原件/任务/记忆/派生索引清除，原topic永久封存；预览摘要与原UUID恢复，页面刷新后可找回隐藏主题回执。
- 同实例删除清单导出/停业务显式重放；保留费用数值、跨主题偏好、最小ID及可关联回执摘要，不声称匿名化或外部备份/WAL擦除。
- 清除后迟到usage仍核账，人工核账不再写回说明；CLI以固定目录FD跨数据库调用独占写回执，拒绝符号链接/硬链接输入。
- 新vector005，无新依赖；停API/所有Worker显式vka-privacy migrate，禁止降级到无封存检查的后端；回退见docs/topic-privacy.md。

## 0.19.0 — 2026-11-05

- DEV021：网页按来源版本显式移除，取消该主题过时的采集/导入，重建剩余有界快照；最后来源不建空索引。GET只读恢复不重发。
- SQL005将移除回执与实际重建任务独立映射；旧普通导入占key时墓碑仍提交、rebuild_required，不误认旧任务。
- 会话逻辑移除入口复用原持久删除/取消，清除选中响应与恢复key，费用不因移除自动退款；保留审计/原件/备份，隐私彻底清除另行实现。
- 无新依赖；新增迁移后旧迁移器拒绝005。停旧API/Worker后显式迁移，回退保留兼容读取/关闭入口或前向修复，不删迁移历史和墓碑。

## 0.18.0 — 2026-11-05

- DEV020：最近6轮之外增加按请求重建的较早原文摘录，最多12轮、2400文本字符、6000 JSON字节；保留轮次溯源与截短标志，不自动生成个人偏好。
- 忘记/纠错和源snapshot变化排除旧内容，完整审计保留；补context→search版本窗口校验，摘要仍需history外发授权。
- 可选SDK JSON字段保持旧五字段兼容，30000字节提示预算/单次调用和账本不变。无DB迁移或新依赖，回退停API后恢复0.17.0包。
- 合成数据与MockTransport验证工程行为；未实现LLM语义总结、全历史检索或真实答案质量验收。

## 0.17.0 — 2026-11-05

- DEV019：指定网址的问题补采；持久记录问题/用户声明的缺口、1–20请求限额与30–600秒总时限，复用原key恢复/取消及采集到索引流程。相同规范URL自动复用来源身份。
- 同一来源文字无变化时返回no_new_information且不建新索引；不同URL同文保留各自身份，部分变化仍完整主题索引。此停止条件不代表语义质量或问题已解决。
- 新queue004迁移、核心/API、Web、模拟fixture与回归；不新增依赖。升级停旧进程后显式迁移，旧版不支持新迁移/回执；回退保留兼容读者或关闭来源功能，不删除历史。
- 测试仅合成网页/向量；自动搜索供应商、Planner/多轮研究、自动重新回答及研究模型费用账本不在本票，详见docs/tasks/DEV-019.md。

## 0.16.0 — 2026-11-05

- DEV018：成功响应增加服务端证据状态；区分本次零候选、模型拒答及原文引用核验。旧结果无分类仍可读取，不追溯改写。
- 新拒答统一中文提示后再保存，历史/持久事件保持一致；零候选不调用模型，模型拒答保留实际usage和费用。
- Web明确证据状态和引用校验边界，显式返回当前主题补资料；不自动采集、重试或新增外发。
- 兼容：无DB迁移；旧严格API不识别新增字段，回退须关闭聊天或保留受审读取兼容层。真实语义质量和自动补采仍未验收。

## v0.15.1 — 2026-11-05 — DEV017中文短追问

- 本机检索识别“这份/这些/这段/这条/这项”及对应“那”字指代，解决DEV016 q13未带上一问的问题；保留48字符追问、160字符前文及256字符检索上限。
- 只使用当前有效owner/topic/conversation的最近用户问题，原问题继续传给SDK。新增离线边界和真实PG隔离/失效回归，旧DEV016冻结资料与报告不改写，新证据在evals/followup-context-v1。
- 包版本升为0.15.1，无依赖或schema变更；真实语义/拒答、自动补采和DEV015交付缺口仍待验收。实际测试及贡献见DEV017任务票。

## v0.15.4-eval — 2026-11-05 — DEV016合成场景（运行时仍0.15.0）

- 用户选择先用模拟资料；新增虚构青岚资料室8来源/16题、固定gold引用及checkout评测脚本。实际本机BGE/PG导入、检索与重启；SDK HTTP响应为机械模拟，不外呼供应商或站点。
- 分列Recall@5/MRR/冲突多源召回、无答案候选数、真实SDK对话/历史/显式记忆/幂等/错误引用及删除校验。错误结论配真实引用的反例只作能力边界观察，不计真实回答质量通过。
- 实际贡献：Singer语料，主Codex运行器/测试/集成，Rawls独立复核；准确结果/失败/未完成项见DEV016及evals/synthetic-scenarios-v1。DEV015仍在草稿PR13，不合并其交付工具或改变门禁。

## v0.15.0 — 2026-11-05 — DEV014有界来源（本地工程签收，发布待办）

- 静态HTML、UTF8 TXT/Markdown与文本PDF统一提取；pypdf固定6.21.4。HTTPS指定URL逐跳host/DNS/固定IP与TLS验证，严格HTTP framing，无脚本/OCR/视频或自动搜索供应商。
- 解析和抓取采用最小环境独立进程、私有文件、墙钟/租约/采样RSS监督；每个HTTP发送前父PG准入与计数完成后ACK。首版原件PG有界存储、source_collect持久队列、同事务来源溯源和txt_import交接，子索引持续受原授权约束。
- 干净wheel发现历史运行依赖httpx仅列dev，显式固定现有httpx0.28.1到runtime，含聊天的隔离app factory复跑通过；不靠开发依赖掩盖缺包。
- 增加source_*、fetch_supervisor、queue003、API来源路由与严格二进制上传例外、Web来源页面和原key恢复；修改Worker/config/import guard、测试与真实来源smoke脚本、依赖/文档。精确写集、实际开发者/复核者和验证结果见DEV014任务票；未宣告全MVP或真实供应商质量通过。

- 最终签收：主3393离线、306PG/4专用Redis另通过，独立修复原反例通过；真实本机BGE、最终浏览器与隔离wheel通过。原失败、参与归属和源/证据hash见evals/bounded-sources-v1。完整MVP与发布仍未完成。

## v0.14.0 — 2026-11-05 — DEV013授权对话（本地工程签收，发布待办）

- 增加显式PG账本与授权/三层预算原子准入，冻结模型/价格/月，unknown保留预留、原token迟到usage与人工核账幂等；不自动重发或切换供应商。
- 网页中文聊天、PG会话历史/记忆更正忘记、原key恢复/取消、模型配置/授权/用量；chat002迁移将输出/消息/事件同事务保存，SSE只交付持久验证结果。
- 修复SDK错误路径丢已知usage、重复取消提前释放槽、SSE背压撤权后旧正文交付和历史误解锁unknown请求；后端Meitner、前端Hegel已独立复验，主浏览器/隔离包通过。账本Peirce、SDK Hegel、网页Tesla；精确证据见DEV013任务和共享参与记录。
- 新增authorized_chat/provider_profiles/chat_stream/billing/billing_cli、SQL、APIchat_models/routes、对应测试、scripts/chat_fixture；更新config/runtime/core hook、API接线、client、pyproject/uv.lock/.env.example、包验证脚本和相关README/ARCHITECTURE/任务/本说明。细分验证见evals/authorized-chat-v1；不冒称真实模型质量或已推送。

## v0.13.0 — 2026-11-05 — DEV012证据问答与持久对话核心

- 工程及独立冻结签收通过（126项源码/脚本、41安装资源）；GitHub引用更新失败，尚未发布PR，不把本地完成当远端交付。回执和恢复入口见DEV012任务票。

- 新增独立显式chat迁移、完整文本历史、单会话在途/同key幂等、取消/过期、显式profile/topic记忆版本与忘记后上下文失效。CLI管理和历史导出使用独占0600文件，不打印正文。
- 固定openai-agents0.24.0，实际Agent/Runner/ChatCompletions适配；显式DeepSeek端点/模型、禁trace/重试/工具、响应和usage限界，资料只作数据。核心校验引用连续原文，交付前双重重验scope snapshot与记忆revision。
- 本票验证以真实SDK+合成HTTP和真实PG为工程证据，非真实DeepSeek或回答质量放行。网页聊天/流恢复与外发授权/费用账本由DEV013承接，不开放无授权模型API；签收和准确结果见DEV012任务票。
- 修复resolve等待期间撤销仍外发、begin提交时取消遗留running、忘记后旧key重放三项竞态；纳入13项独立离线与4项真实PG回归，保留初轮失败。最终主2067离线/209PG通过（4专用Redis跳过）、41包资源及9CLI/API启停通过；独立最终签收见任务票。
- 主Codex编排/CLI/集成，Hilbert持久层，Parfit SDK，Euler独立复核；实际调用和变更归属写共享参与记录。夜间计划见docs/OVERNIGHT-MVP.md，任务完成自动推进下一阶段。

## v0.12.0 — 2026-11-05 — DEV011本机Web工作区

- 工程及独立冻结签收PASS，交付入口[PR9](https://github.com/RicheTB/voice-knowledge-assistant/pull/9)；DEV011票v1.0.0与最终签收原件已纳仓，两成员已关闭。合并状态以GitHub/basic-book发布回执为准。

- React/TypeScript/Vite同源工作区：中文主题、TXT完整批次、任务状态/取消、未知结果按原key恢复、候选检索与证据重验；凭据仅内存，刷新重新登录。
- 追加PG主题名称迁移004与有界目录/来源/任务列表；旧主题兼容、服务端owner、无正文或租约泄露。workspace默认关闭，不自动建库/迁移/启动Worker，Python wheel需另配前端dist。
- 静态壳保留本机Host/Origin边界与CSP；独立复核修复编码换行路径别名及自有测试夹具继承PG环境两P2。页面修复轮询错误后切前台自动重试、任务成功目录元数据未更新。
- 真实自建PG/API/固定BGE-M3浏览器闭环、回执丢失恢复/取消、删除后409清旧、窄屏及重启恢复证据见DEV011任务票和evals/workspace-v1。合成资料工程验收不替代模型无答案/完整RAG/用户验收。
- 主Codex集成，Copernicus页面实现，Noether独立审查；真实ID、命令、首轮失败与最终状态见共享参与记录及任务票。Agents SDK问答、网页/PDF、语音与付费授权仍待后票。


## v0.11.0 — 2026-11-04 — DEV010混合检索与候选缓存

- 工程验收已完成；[PR8](https://github.com/RicheTB/voice-knowledge-assistant/pull/8)为交付入口，合并状态以GitHub/basic-book为准。主最终130文件lint/format，65签收hash未变；两成员已关闭。

- 固定jieba/词典→PG FTS simple、每代tsvector/GIN及兼容003迁移；dense50/FTS50等权RRF60。旧代保持dense，混合显式新key重建；默认dense/cache off。
- 专用私有Unix socket Redis，只缓存HMAC绑定的ID/score，TTL/内存/超时/零重试；命中跳过编码仍PG当前快照重验，Redis错回源，PG错不答复。
- 主1732离线/158PG/4Redis/38步真实HTTP、0.11.0独立安装包通过；Socrates独立560冻结测试/31安装资源/65文件签收，Bernoulli缓存及三个验收脚本。真实调用ID、测试归属、初始4skip及发布身份见DEV010任务票。
- 冻结题集hybrid Recall=.933333低于dense1.0，q10遗漏；MRR=.933333与dense.922222，无答案0/2FAIL。混合仅实验，model_approval=false，精排/拒答后票。
- 新增lexical/candidate_cache/vector003、混合/Redis/质量脚本与主/独立测试、任务及evals/hybrid-cache-v1；修改API/core配置和索引接线、依赖/锁、PG harness、迁移回归及对应文档。无新增供应商/费用。回滚dense/cacheoff，保留数据/兼容列，停旧Worker后迁移。

## v0.10.0 — 2026-11-04 — DEV009本机文本检索与证据重验

- 正式交付入口[PR7](https://github.com/RicheTB/voice-knowledge-assistant/pull/7)，任务票v1.0.0；主最终1365离线18.61s、109文件lint/format通过。独立签收/当前PR状态与本地/远端等tree身份见任务票，包仍0.10.0。

- 独立默认关闭的POST search/evidence/resolve；固定本地模型、显式绝对路径，无自动下载。严格query/JSON/来源、白名单证据及OpenAPI，保留本机认证/8业务在途；每实例1个完整search，查询编码30秒wall/4GiB观测RSS且不持DB事务/lease。
- 当前active短lease→dense排名→同scope锁校验active/data/index并resolve→finally释放。变化含ABA返回409，不交付旧正文；未知释放503无假成功。旧向量读取默认字段及retired reader行为保持，新交付才启用provenance字段；无SQL迁移或新依赖。
- 主Codex负责core/config/main/真实集成/发布，Descartes(gpt-6.1-sol/high)两路由文件和311测试，Wegener(gpt-6-astra/high)独立48故障/13PG用例及501冻结测试签收。实际ID/范围/证据见DEV009票；独立审核核对33产品/构建/验证文件hash、28安装资源。
- 主149真实PG通过，实际HTTP三TXT/固定模型Worker4.036秒、峰值采样树RSS1660289024字节、中文query2.724秒/top postgres、重验/两次PG及API重启/删除409通过。0.10.0无dev/embedding独立包、8CLI/API启动关闭和双开关factory通过。首轮旧响应字段148PG/1失败及沙箱ps导致19离线失败均保留，修复/权限复测分列；最终完整离线和证据索引见任务票。
- 新增local_search/search_routes、search_smoke、DEV009票、主离线/PG及独立复核测试、evals/http-search-v1；修改config/main/index_lifecycle/vector_store、http_import_smoke/PG harness、config测试、版本/lock/.env及README/ARCHITECTURE/API/tests文档。
- 只返回候选，不生成答案、不推断可回答性；中文词法融合/Redis/Agents SDK对话/Web仍待实现。model_approval=false和无答案FAIL不变。回滚关闭search开关，保留上传/Worker/资料；旧包移除新增配置键。

## v0.9.0 — 2026-11-04 — DEV008本机HTTP上传与任务管理

- 默认关闭的个人loopback API：上传UTF-8 TXT内容、按key/UUID恢复与查询、显式取消；owner由服务端确定，不接受服务器文件路径。沿用DEV007持久快照/Worker，HTTP不加载模型或自动迁移，无新增运行依赖。
- Host/Origin/实际loopback/Bearer检查先于body/DB，128KiB/5秒/8业务在途限额；shield保留断开请求仍运行SQL的容量，DB线程不阻塞健康。禁代理头及业务access log，严格JSON/base64/query、回执投影、静态错误和no-store；未知提交使用同key恢复。
- 主Codex负责ASGI/config/main/core bytes复用、PG/真实HTTP模型和发布；Sagan仅两路由/测试文件，218测试通过；Franklin独立预审/复核。首轮121PG通过/1取消回执失败已修（补cancelled/retry_exhausted类型），原始失败保留。
- 主937离线/122实际PG通过，实际HTTP三TXT/固定BGE编码/两次PG重启/查询及取消通过；Worker15.547秒、采样树RSS1221279744字节。0.9.0独立无embedding/dev安装，全部三包源码/SQL hash、8CLI和API启动关闭通过。独立125PG通过；三P2超时分类/Allow/失败报告已修，最后6回归/75文件hash签收。主最后948离线/58定向、97文件lint和重建包通过；PG/模型在最后HTTP错误处理修复前，不虚构重复执行。
- 新增API local_http/import_routes、三份主离线/PG测试、三份独立回归测试、http_import_smoke.py、DEV008任务与evals/http-import-v1证据；修改config/main/import_jobs、PG harness、pyproject/uv.lock、.env.example及README/ARCHITECTURE/API/tests文档。保留原Worker/SQL/模型profile；所有测试仅合成资料及自建资源。
- 回滚关闭API imports开关，保留原任务/事实/兼容Worker。无Web、网页/PDF/完整问答、Redis或付费调用；model_approval=false和无答案门禁失败保持不变。

## v0.8.1 — 2026-11-04 — DEV-007发布身份登记

- 仅DEV-007任务票和本日志更新为独立验收完成，登记PR5及等内容本地/远端SHA；包版本仍0.8.0。保留所有失败和真实模型未批准边界，共享参与及合并事实在basic-book登记。


## v0.8.0 — 2026-11-04 — DEV-007本机TXT任务闭环

- 完整主题TXT快照持久入队，Worker监督固定本地BGE-M3编码，同连接事务发布来源/向量/active指针/成功事件。输入1–16文件、64KiB/64块；幂等请求与首次DB快照分离；终态清任务payload，get只给无正文回执与result_current。
- queue新增txt_import kind及002迁移；noop所有默认入口隔离。旧Worker必须停止后升级，不支持混版本消费；保留旧事实/八代上限，不自动GC或物理隐私清除。显式vka-import-jobs命令，回执0/2/3，不打印成功stdout。
- 主Codex负责仓储/SQL/CLI/真实集成；Galileo限定编码监督/Worker及两测试；Avicenna独立复核。修复独立发现的锁等待stop失效、阻塞heartbeat延迟监督、容量VectorError逃逸；完整ID、实际范围和签收以DEV007票及basic-book为准。
- 主完整679离线17.58s、117PG46.24s，最后监控两行调整后78针对性6.38s；独立6回归+78针对性PASS；真实3TXT/1query、两次PG重启、取消/删除通过。最终两次Worker12.912/8.989s、采样树RSS约1.44/1.46GiB；model_approval=false。一次真实非零未留错误码原因unknown，后续有界复测PASS，失败与诊断改进保留。0.8.0包无dev/embedding安装校验及API loopback/8CLI帮助通过；安装检查器两次失败原因保留main-verification.json。
- 新增core/{import_jobs,import_cli,local_encoding}.py、sql/002_import_jobs.sql，三离线测试、两主PG导入测试、两Avicenna独立PG回归文件、scripts/import_smoke.py、docs/tasks/DEV-007.md和evals/import-pipeline-v1证据目录。修改queue.py、Worker main、pyproject/uv.lock、PG harness、旧迁移测试，以及README/ARCHITECTURE/Worker/infra/packages/tests文档和本日志。
- 仅受信本机CLI闭环；HTTP上传、Web、网页/PDF、混合检索/Redis、付费授权和证据问答仍未实现。回滚保留新schema兼容层，停imports后可继续新版noop；不DROP用户资料或伪造降级。


## v0.7.1 — 2026-11-04 — DEV-006交付登记

- 仅修改DEV-006票与本文件，登记已发布PR4、独立PASS、已关闭成员及等内容本地/远端实现SHA。包仍0.7.0；合并与共享最终参与记录见PR和basic-book。不修改已验收实现或冻结报告。

## v0.7.0 — 2026-11-04 — DEV-006索引原子切换与有界读者

- 主Codex实现IndexRepository、002迁移、向量仓储读锁/快照与真实生命周期smoke；Sartre实现vka-index七命令/测试；Mencius独立279离线和88实际PG（含5故障补测）及冻结向量复验。完整ID/返工/最终签收见DEV006任务票。
- 单scope唯一active，data_revision/index_revision单调，完整当前事实覆盖和CAS检查后原子切换；旧读者固定代次/profile，查询前后检查租约，删除/旧正文仍过滤。TTL1–60秒、硬300秒、128活读者，最多8代，旧代不物理回收。
- 0.7.0无新增运行依赖。主最终601离线、88实际PG、35真实向量切换/重启/删除和无dev/embedding独立安装通过；独立153定向/21真实断管进程关闭P2，最终PASS。88PG在移除成功stdout提示前运行，之后核心/SQL不变，真实进程及全离线复验；不虚构数据库重复执行。
- 新增index_lifecycle.py/index_cli.py/vector_sql/002_index_lifecycle.sql、生命周期与CLI离线/PG测试及Mencius五项过期故障回归、scripts/index_smoke.py、docs/tasks/DEV-006.md及evals/index-lifecycle-v1证据；修改vector_store.py、test_vector_store_pg.py、test_pg_queue.py、pyproject.toml/uv.lock、README/ARCHITECTURE/CONTRIBUTING及infra/packages/tests说明和本文件。
- 事实发布和索引激活独立：更新间隔允许少召回，不返回旧证据；返回的data_revision为当前事实版本，非原激活快照。002升级后不能直接降到只认识001的版本，保留兼容层或前向修复。API/Worker/RAG/Redis未接线，正式业务/模型门禁不变。

## v0.6.1 — 2026-11-04 — DEV-005交付身份登记

- 仅修改DEV-005票与本文件，登记PR3、等内容本地/远端提交及GitHub connector传输恢复；包版本仍0.6.0。共享准备文档及协作索引按basic-book版本审计。未修改已验收代码/冻结向量/原始结果。

## v0.6.0 — 2026-11-04 — DEV-005隔离开发向量仓储

- Banach实现VectorRepository/独立SQL迁移及测试；主Codex实现显式CLI、真实编码/PG闭环、版本CAS主审和交付；Averroes独立复核。完整调用ID、返工和签收见DEV-005及basic-book共享参与索引。
- 新增profile不可变、来源/正文版本/分块事实、每代独立vector(1024)表；同事务/幂等/owner-scope锁、版本CAS、完整块集合不可变、删除tombstone、交付前resolve、精确cosine。显式migration检查PG17/vector0.8.6及SQL校验和。默认API/Worker不接线，无业务active指针。
- 主最终438离线、68真实PG通过；18真实证据向量/17查询top10完全匹配内存；重启、两代删除和迟到写入验证通过。Recall=1/MRR=.922222不改变无答案0/2失败，model_approval=false。独立105仓储离线/68PG及3故障检查通过，外围四项返工后12定向PASS并签收。
- 0.6.0 sdist/wheel构建、无dev/embedding独立安装及console帮助通过，两套SQL和源码hash一致；仅增加命令入口，无新增运行依赖。离线安装因缓存缺失失败后按锁定版本/SHA下载补齐。
- 新增`packages/core/vka_core/{vector_store,vector_cli}.py`、`vector_sql/001_vectors.sql`；`tests/{test_vector_store,test_vector_cli,test_vector_smoke}.py`、`tests/integration/{test_vector_store_pg,test_vector_cli_pg}.py`；`scripts/vector_smoke.py`、`docs/tasks/DEV-005.md`、`evals/pgvector-smoke-v1/{README.md,encoded-corpus.json,encoding-watch.json,provenance.json,pg-result.json,pg-result-final.json,independent-evidence.json,independent-pg-result.json,independent-final-review.json}`。
- 修改`README.md`、`ARCHITECTURE.md`、`infra/README.md`、`packages/README.md`、`tests/README.md`、`scripts/test_pg_queue.py`、`pyproject.toml`、`uv.lock`和本文件。模型/私有数据/数据库不提交；共享记忆实际文件/版本见任务票。
- 独立反馈修复真实batch/profile/证据链绑定、提交成功后回执失败exit3、优化模式移除assert风险与重复输入/测试哨兵；原始报告不覆盖，最终报告另存。
- 回滚revert代码，保留事实/报告；仅脚本自建临时PG清理，不删除现有业务数据。不提供旧代自动GC或隐私物理删除。完整MVP仍需active生命周期、上传/Worker接线、混合检索/缓存、问答/无答案/引用及UI验收。

## v0.5.3 — 2026-11-04 — DEV-004真实评测完成

- 同SHA权重恢复完成，7资产共2284696739字节逐一验证；仅下载分发来源改变，冻结HF模型/profile不变。原失败证据保留，权重不提交。
- 主Codex实际运行：Recall@5/@10=1，MRR=0.922222，暖查询p95约141ms，峰值RSS1.593GiB、14.462秒墙钟。无答案空结果率0/2，整体质量预筛仍FAIL，model_approval=false。Averroes独立复算/资产复核PASS，评测任务done；正式生产选型及RAG未验收。
- 新增`evals/bge-m3-cpu-v1/{result.json,resource-watch.json,provenance.json,recovery.json}`；修改同目录README、根README、DEV-004票和本文件。运行基线7a61864，主最终321离线测试通过；本批只归档结果/说明，包版本仍0.5.0。

## v0.5.2 — 2026-11-04 — DEV-004真实评测续办

- 修改`docs/tasks/DEV-004.md`、`scripts/benchmark_bge_m3.py`、`tests/test_bge_supervisor.py`和本文件；包版本仍0.5.0。
- Averroes独立预审发现子进程末尾超过墙钟可能返回成功、sysctl非零未记观测错误；主Codex修复并补两项回归，8项监控测试通过。真实模型测量随后独立验收。
- 下载诊断发现CLI未继承已配置系统代理；直连有TLS/零字节失败，经已有本机代理探测同一官方Range成功。开始有界恢复，固定模型/门禁不变，不覆盖旧失败报告。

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
