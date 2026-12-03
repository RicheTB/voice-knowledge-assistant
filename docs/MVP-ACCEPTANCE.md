# MVP验收入口

## 版本记录

|版本|日期|内容|
|---|---|---|
|v3.68.0|2026-12-03|DEV-125实现提交`4e76c7d`对应Actions run204通过Linux PostgreSQL17迁移矩阵24/24；Node24.22.2聚焦8 passed/19 skipped，TypeScript/Vite49 modules/diff通过，Bernoulli终审P0–P3=0。PR #42保持open/Draft/未合并；真实读屏、R-074/T-074、M8/MVP仍开放。|
|v3.67.0|2026-12-03|DEV-124提交`88f54c7`已同步PR #42；Knowledge Review已核实空候选单播，返修后6项聚焦回归、TypeScript、Vite49 modules及diff通过，Huygens终审P0–P3=0；Actions run202迁移矩阵24/24通过。PR保持Draft；真实读屏、R-074/T-074、M8/MVP仍开放。|
|v3.66.0|2026-12-03|DEV-124在Knowledge Review仅对成功核实的当前主题空候选列表进行单一状态播报；返修后6项聚焦回归通过/8项跳过、TypeScript与Vite49 modules通过，Huygens终审P0–P3=0。PR同步及新head CI待核；真实读屏、R-074/T-074、M8/MVP仍开放。|
|v3.65.0|2026-12-03|DEV-123验收摘要核对为5项聚焦回归（5 passed/43 skipped），修正M8状态行残留的终审待回；Actions run200在PR文档head `2b870a2`通过24项Linux PostgreSQL17迁移矩阵。真实读屏、R-074/T-074、M8/MVP仍开放。|
|v3.64.0|2026-12-03|DEV-123仅在成功确认主题目录或当前主题任务列表为空时启用`role=status`；Topics首屏加载、Jobs当前topic快照/隐藏初始挂载有门禁，SearchPanel零结果复用现有单一候选数播报。Node24.22.2五项聚焦回归5 passed/43 skipped，TypeScript/Vite49 modules及diff通过；Peirce终审P0–P3=0（只读，未运行测试/构建）；PR head d5a5cf6的Actions run199通过24项Linux PostgreSQL17迁移矩阵。真实读屏、R-074/T-074、M8/MVP仍开放。|
|v3.63.0|2026-12-03|DEV-123仅在成功确认主题目录或当前主题任务列表为空时启用`role=status`；Topics首屏加载、Jobs当前topic快照/隐藏初始挂载有门禁，SearchPanel零结果复用现有单一候选数播报。Node24.22.2五项聚焦回归5 passed/43 skipped，TypeScript/Vite49 modules及diff通过；Peirce终审P0–P3=0（只读，未运行测试/构建）；PR同步和head CI待确认，真实读屏、R-074/T-074、M8/MVP仍开放。|
|v3.62.0|2026-12-03|DEV-123仅在成功确认主题目录或当前主题任务列表为空时启用`role=status`；Topics首屏加载、Jobs当前topic快照/隐藏初始挂载有门禁，SearchPanel零结果复用现有单一候选数播报。Node24.22.2五项聚焦回归5 passed/43 skipped，TypeScript/Vite49 modules及diff通过；Peirce最终复核待回，真实读屏、R-074/T-074、M8/MVP仍开放。|
|v3.61.0|2026-12-03|DEV-122提交`3292e7c`对应Actions run197成功，24项Linux PostgreSQL17迁移矩阵全部通过；Banach终审P0–P3=0，Node24.22.2下命名group聚焦回归1 passed/59 skipped、TypeScript/Vite构建49 modules和diff通过。仅代码提交CI与局部体验工程切片通过，真实读屏、R-074/T-074、M8/MVP仍开放。|
|v3.60.0|2026-12-03|DEV-122会话选择列表`role=group`无障碍切片完成；修复前回归失败、修复后1 passed/59 skipped，Node24.22.2 TypeScript/Vite构建49 modules和diff通过；Banach终审P0–P3=0。DEV-121前一head `eed7f0d` 的Actions run196通过24项Linux PostgreSQL17迁移矩阵。仅局部工程证据，真实读屏、R-074/T-074、M8/MVP仍开放。|
|v3.59.0|2026-12-03|DEV-122修复会话列表只有aria-label而无分组语义的问题；回归在修复前失败、修复后1 passed/59 skipped，Node24.22.2 TypeScript/Vite构建49 modules及diff通过，独立只读复核待回。仅局部无障碍工程实现，R-074/T-074、M8/MVP仍开放。|
|v3.58.0|2026-12-03|DEV-121补齐会话目录待读取/已核实空态、未知创建结果、选中会话刷新及分页失败状态；定向4 passed/55 skipped、Node24.22.2 TypeScript/Vite构建49 modules、diff通过，Linnaeus最终独立复核P0–P3=0。仅工程切片，R-074/T-074、M8/MVP仍开放。|
|v3.57.0|2026-12-03|补记DEV-120当前head触发的GitHub Actions run 194成功：Linux PostgreSQL 17迁移矩阵24/24；该PR级CI与DEV-120本地5项聚焦回归和构建分开记录，不代表M8/MVP验收。|
|v3.56.0|2026-12-03|DEV-120补齐主工作区来源空态/数量与截断反馈、隐私页返回聊天再回资料时重读；5 passed/10 skipped，Node 24.22.2 TypeScript/Vite构建与diff通过，Erdos终审P0–P3=0。仅工程切片，不代表R-074/M8/MVP验收。|
|v3.55.0|2026-12-03|DEV-119提交`56aefc9`的GitHub Actions run 192（ID 47003721572）Linux PostgreSQL 17迁移矩阵24项成功；与本地12项workspace体验回归、TypeScript/Vite构建及Erdos终审分开记录。仅PR级CI证据，不代表M8/MVP验收。|
|v3.54.0|2026-12-03|DEV-119补齐来源GET失败在主工作区的恢复提示；合成体验回归12/12，最终新增回归1/11 skipped，TypeScript/Vite构建与diff通过。Erdos最终独立只读复核P0–P3=0。仅工程切片，不代表M8/MVP验收。|
|v3.53.0|2026-12-03|DEV-118补齐部分回答→精确未答问题→手动missing_evidence草稿的合成集成回归；1 passed/13 skipped，TypeScript/Vite构建与diff通过，Fermat最终独立只读复核P0–P3=0。仅记录M4界面工程切片，不代表答案语义质量、M4或MVP整体验收。|
|v3.52.0|2026-12-03|DEV-117实现提交对应GitHub Linux PostgreSQL 17 deadline matrix run ID 46996149217成功；该PR级迁移门禁与KnowledgePanel客户端12项定向回归、TypeScript/Vite构建分别记录。仅代表workflow通过，不代表M8/MVP整体验收。|
|v3.51.0|2026-12-03|DEV-117 KnowledgePanel隐藏页候选GET取消/清空/迟到隔离及前台显式刷新，导入/审核POST独立不取消；12项定向测试、TypeScript/Vite构建、diff通过。Node 23.11.0，仓库锁定24.22.2；Tesla初审P2/P3已修，McClintock最终独立复核P0–P3=0。仅关闭R-077/T-077一个工程切片，M8/MVP整体仍开放。|
|v3.50.0|2026-12-03|DEV-117为KnowledgePanel补充隐藏页候选GET取消/清空/迟到隔离及前台显式刷新，导入/审核POST独立不取消；12项定向测试、TypeScript/Vite构建、diff通过。Node 23.11.0，仓库锁定24.22.2；初审P2/P3已补，最终复核待回。仅记录R-077/T-077工程切片，M8/MVP整体仍开放。|
|v3.49.0|2026-12-03|DEV-116实现提交fdbe16a的GitHub Linux PostgreSQL 17 deadline matrix run 187（ID 46991061895）成功；与本地任务组件27/27、TypeScript和生产构建证据分列。Node为23.11.0，仓库锁定24.22.2。仅记录工程切片CI，不代表整体M8/MVP通过。|
|v3.48.0|2026-12-03|DEV-116为8种导入任务失败码补充中文原因、检查建议和保留诊断码；未来格式受限的错误码安全降级，不自动重试、重发或切换供应商。Schrodinger二审P0–P3=0；返修后27项定向回归、TypeScript、生产构建和diff通过。Node 23.11.0，仓库锁定24.22.2。仅关闭M8工程切片，不代表M8/MVP签收。|
|v3.47.0|2026-12-03|DEV-115增加清除后重放同一会话ID调用`begin()`的PG17.11回归，验证拒绝后无新response/message/event、旧response取消并脱敏、tombstone保留；1项定向测试，Ruff/format/diff通过。Boole最终独立只读复核P0–P3=0，未运行测试。仅关闭M7工程切片，不代表M7/M1–M9/MVP整体验收。|
|v3.46.0|2026-12-03|DEV-114补齐聊天完成与主题隐私清除竞态回归，覆盖两种锁顺序并通过PG17.11定向测试1项；Ruff/format/diff通过。Pascal最终独立只读复核P0–P3=0，验收文字精确对应哨兵断言：预期问题文本、2条消息、至少1条响应事件。仅关闭本工程切片，不代表M7/M1–M9/MVP整体验收。|
|v3.45.0|2026-11-30|DEV-113隐私清除隔离测试工程切片完成：同owner/同source_id下清除目标topic，核验target chunks/generation/物理表消失，另一topic source/version/chunks/generation/物理向量行保留。隔离PG17.11 1 passed，Ruff与diff通过；Laplace最终只读复审无具体缺陷且未运行测试。M2/MVP仍开放。|
|v3.44.0|2026-11-30|DEV-113增加同owner、不同topic但相同source_id的隐私清除隔离回归；目标chunks/generation/物理表须删除，另一主题来源、chunks、generation元数据和物理向量行须保留。隔离PG17.11 1 passed，Ruff与diff通过；最终独立复审待回。M2/MVP仍开放。|
|v3.43.0|2026-11-30|DEV-112工程切片完成：Obsidian预览指纹绑定排序后的source_id/version_sha256；来源排序、版本改变、异步准备竞态及sourcesReady/hasMore独立变化恢复回归23/23通过，TypeScript与diff通过。Erdos最终只读复审未发现问题且未运行测试。DEV-111原生目录选择与M2/MVP仍开放。|
|v3.42.0|2026-11-30|DEV-112为Obsidian预览指纹加入source_id与version_sha256；来源重排、版本变化、异步竞态及就绪/完整状态独立回归共23/23通过，TypeScript与diff通过；最终独立复审待回。DEV-111原生目录选择与M2/MVP仍开放。|
|v3.41.0|2026-11-30|将DEV-111原生目录选择器合成验收列为当前任务；用户选择仍待确认，导入/索引/检索/清理均未验证，M2/M1–M9/MVP不记为通过。|
|v3.40.0|2026-11-30|Codex；Hooke the 2nd、Ohm the 2nd（非盲AI辅助分题预评分）：18条非q15可评分答案暂评适用维度通过，q15原答暂评失败，q19排除；不是人工签收，不导入review。19条人工评分、T-031/M4/MVP仍开放。|
|v3.39.0|2026-11-30|Codex；Parfit the 2nd（q11–q20只读AI辅助语义复核及返修后静态复核）：DEV-108修复q15跨对象规则误推断并完成单题定向复测，返回insufficient_evidence/0引用；提示契约回归与Ruff/diff通过；静态复核P0–P3=0、未运行测试。19题人工评分、T-031/M4/MVP仍开放。|
|v3.38.0|2026-11-30|Codex；DEV-108完成受限合成DeepSeek评测19/19次、0失败；第二轮估算费用$0.0099276；修复旧报告格式兼容后219 passed/1 deselected。19题人工评分待完成，语义质量未测、模型未批准，T-031/M4/MVP仍开放。|
|v3.37.0|2026-11-30|Codex；Harvey（两轮只读文档复核）：第二轮P0/P1/P2=0、P3=1（复核状态未登记，现已补记；补记后未复审）；DEV-110修正时序与本次POST路径检查范围，M2/M1–M9仍开放。|
|v3.36.0|2026-11-30|Codex；Harvey（首轮只读文档复核）：修正DEV-110再次选择时序和路径检查范围；本次捕获的本机POST请求体不含合成vault根路径；人工原生OS对话框/真实vault与M2/M1–M9用户验收仍开放。|
|v3.35.0|2026-11-30|DEV-110自动化合成浏览器E2E通过：Obsidian文件夹19候选/忽略3项，选择2个同名文件、单次本机提交、索引和检索成功；根路径不在请求体。人工原生OS对话框/真实vault与M2/M1–M9用户验收仍开放。|
|v3.34.0|2026-11-30|DEV-109新增15个参数，相关回归98 passed/56 deselected，Ruff/diff通过；3项P2修复后Mill只读静态终审P0–P3=0（未运行测试），M4/T-031/MVP仍开放。|
|v3.33.0|2026-11-30|DEV-109修复两轮独立复核发现的3项P2；15个新参数，DEV-107/084/082兼容回归共98 passed/56 deselected，Ruff/diff通过；最终复核待回，M4/T-031/MVP仍开放。|
|v3.32.0|2026-11-30|DEV-109补日期前置星期目标校验；14个新参数，DEV-107/084/082兼容回归共97 passed/56 deselected，Ruff/diff通过；独立返审待回，T-031、M4及MVP整体仍开放。|
|v3.31.0|2026-11-30|DEV-109增加绝对日期—时刻同局部引文绑定；13个新用例，DEV-107/084/082兼容回归共96 passed/56 deselected，Ruff/diff通过。独立静态复核待回；T-031、M4及MVP整体仍开放。|
|v3.30.0|2026-11-30|DEV-108离线回归218 passed/1 deselected，Ruff/diff通过，Pascal最终静态终审P0–P3=0（审查者未运行测试）。指定密钥文件路径未找到，未读取凭据/调用DeepSeek；真实合成评测待用户确认路径，T-031、M4及MVP整体仍开放。|
|v3.29.0|2026-11-30|DEV-108实现受限DeepSeek答案评测执行器与发送前6000字节请求上限；216 passed/1 deselected，Ruff/diff通过；真实provider运行、最终独立复核和人工语义评审待完成，T-031、M4及MVP整体仍开放。|
|v3.28.0|2026-11-30|DEV-107返修后受影响合成回归83 passed/56 deselected，Ruff/diff通过；Boyle第八轮独立只读静态终审P0–P3=0。关闭工程切片，R-047/T-047通用忠实度、T-031、M4真实质量和MVP整体仍开放。|
|v3.27.0|2026-11-30|DEV-107区分背景星期与目标星期：泛化提问可用无日期限制的每日/通用时刻证据，星期专属证据仍拒绝；41个本票参数，相关回归83 passed/56 deselected，Ruff/diff通过。第七轮保守误拒已修，第八轮独立返审待回。R-047/T-047、T-031、M4真实质量和MVP整体仍开放。|
|v3.26.0|2026-11-30|DEV-107再次修复泛化问题中的背景星期误绑定、同句另一地点的排除误伤及说明词后的区间末时刻；40个本票参数，相关回归82 passed/56 deselected，Ruff/diff通过。第五、六轮发现的可复现问题已修；第七轮独立返审待回。R-047/T-047、T-031、M4真实质量和MVP整体仍开放。|
|v3.25.0|2026-11-30|DEV-107返修增加每日排除表达、同日营业时间区间、当前句内例外和问题目标星期识别；相关合成回归79 passed/56 deselected，Ruff和diff通过。第五轮发现4项可复现问题已返修，括号后置标签问题与既有通过回归不符；第六轮独立返审待回。R-047/T-047、T-031、M4真实质量和MVP整体仍开放。|
|v3.24.0|2026-11-30|DEV-107为明确星期的`HH:MM`回答增加日程绑定及范围/例外校验；相关合成回归75 passed/56 deselected，Ruff和diff通过。前三轮独立审查的具体发现已返修，第四轮请求因平台用量限制无结果，未宣称终审通过。R-047/T-047、T-031、M4真实质量和MVP整体仍开放。|
|v3.23.0|2026-11-30|DEV-106保护补采恢复过程中的未发送草稿：保留/替换、来源响应有效期、键盘焦点和跨会话草稿回归；返修后8 passed/47 skipped，Node 24 typecheck/Vite构建通过，Helmholtz第三轮P0–P3=0。仅关闭工程切片，M8完整用户验收及整体MVP仍开放。|
|v3.22.0|2026-11-29|DEV-104完成部分回答缺答项的独立持久授权、007默认关闭迁移、旧客户端兼容和跨触发去重；API/本机集成135项、PG17.11 8项、客户端202项及生产构建通过，Russell终审P0–P3=0；M3与整体MVP仍开放。|
|v3.21.0|2026-11-29|DEV-103新增合成隔离PG服务集成：选中子集经HTTP、真实Worker代码路径、PG发布和SearchService检索；PG17.11定向1 passed，Ruff/format/diff通过，Curie终审P0–P3=0。固定向量不代表语义质量，UI/原生目录选择器未验证；M1–M9仍开放。|
|v3.20.0|2026-11-29|DEV-102增加Obsidian vault超限子集选择及来源快照变动后的重预览/提交门禁；9项定向回归、TypeScript通过，Mencius终审P0–P3=0；真实vault与M1–M9仍待用户验收。|
|v3.19.0|2026-11-29|DEV-101合成异步导入回归及文档收口完成，独立终审P0–P3=0；仅关闭工程覆盖切片，M1–M9仍开放。|
|v3.18.0|2026-11-29|DEV-101真实异步状态转换回归覆盖202受理、排队UI、前台两秒轮询成功和目录自动更新；返修后1项合成回归通过，未改生产代码，整体验收开放。|
|v3.17.0|2026-11-29|DEV-100首次使用引导切片完成：Obsidian入口、发送内容与单批限制说明均已补齐；5项引导回归通过，Aquinas终审P0–P3=0；M2原生选择器/真实vault验收和M1–M9用户签收仍开放。|
|v3.16.0|2026-11-29|DEV-099工程切片完成：v5候选检索gate通过，独立复核P0–P3=0，提交已同步至open/Draft PR #42，Basic Memory需求/测试/参与/协作四页回读完成；T-031与MVP总体仍开放。|
|v3.15.0|2026-11-29|DEV-099补充可答空率的可追溯派生摘要，并区分baseline通用MRR .80检查与本票预声明 .85门槛；2项定向测试通过，独立终审P0–P3=0，MVP仍开放。|
|v3.14.0|2026-11-29|DEV-099独立v5中文合成holdout盲审冻结；BGE-small/reranker达到预声明候选检索gate，但分数范围重叠、不支持阈值；答案拒答与整体验收仍开放。|
|v3.13.0|2026-11-29|DEV-098代码、任务票及验收记录已同步至open/Draft PR #42；Basic Memory需求/测试/参与/协作四页更新并读回确认。整体MVP仍开放。|
|v3.12.0|2026-11-29|DEV-098当前代次显式关系路径问答证据通过8项定向单测、隔离PG17集成与独立复核P0–P3=0；整体MVP仍开放。|
|v3.11.0|2026-11-29|DEV-097独立返审P0–P3=0；记录真实SIGKILL未注入及M9/整体验收开放边界。|
|v3.10.0|2026-11-29|DEV-097按独立复核补齐中断后的本机PostgreSQL恢复与冻结顺序断言；7项CLI回归及隔离PG17端到端通过，返审与M9/整体验收仍开放。|
|v3.9.0|2026-11-29|DEV-097增加同版本恢复 review/activate 工程路径并验证隔离PG17恢复激活；外部费用/删除尾账、独立复核、M9及整体MVP验收仍开放。|
|v3.8.0|2026-11-29|DEV-096收口：更新GitHub/Basic Memory同步状态；保留R-008/M3、T-031及M1–M9未验收边界。|

版本v3.45.0；2026-11-30；DEV033/DEV043/DEV044/DEV045/DEV046/DEV047/DEV048/DEV049/DEV050/DEV051/DEV052/DEV053/DEV056/DEV057/DEV058/DEV059/DEV060/DEV061/DEV062/DEV063/DEV064/DEV065/DEV066/DEV067/DEV068/DEV069/DEV070/DEV071/DEV072/DEV073/DEV074/DEV075/DEV076/DEV077/DEV078/DEV079/DEV080/DEV081/DEV082/DEV083/DEV084/DEV085/DEV086/DEV087/DEV088/DEV089/DEV090/DEV091/DEV092/DEV093/DEV094/DEV-095/DEV-096/DEV-097/DEV-098/DEV-099/DEV-100/DEV-101/DEV-102/DEV-104/DEV-106/DEV-107/DEV-108/DEV-109/DEV-110/DEV-111/DEV-112/DEV-113。DEV-113隐私清除隔离测试切片通过隔离PG17.11，Laplace最终只读复审无具体缺陷且未运行测试；DEV-112客户端预览版本失效切片完成，Erdos最终只读复审未发现问题。DEV-111仍等待原生目录选择，未验证导入/索引/检索/隐私清理。DEV-108 q15返修为单题工程结果、AI预评分非盲且非人工，均不视作人工语义评分或M4/T-031验收；完整需求/测试逐项状态只维护在basic-book项目共享页面。

DEV-106修复补采回执恢复会覆盖已有未发送聊天草稿的问题：空或完全相同草稿保留一键恢复；不同草稿明确选择保留或替换，替换前核验响应身份与输入状态。刷新、切换响应、发送、无效回执或切会话会撤销旧选择；两种选择均不POST。定向回归覆盖当前/历史响应、保留与替换后的跨会话往返、空/相同草稿、失效/刷新、全端点POST增量、键盘焦点和旧零宽字符原文。Node 24.22.2/Vitest 5.1.0下8 passed/47 skipped，TypeScript/Vite构建通过；Helmholtz第三轮只读终审P0–P3=0。仅关闭工程切片，M8用户完整验收、T-031和MVP整体仍开放。详见[DEV-106](tasks/DEV-106.md)。

DEV-110完成Obsidian目录选择到检索的自动化合成浏览器E2E：19篇Markdown候选、忽略3个配置/回收站/非Markdown项；两篇同名笔记按相对路径区分，经单次本机POST、索引和检索返回。本次捕获的POST请求体未含合成vault根路径。Harvey第二轮只读文档复核P0/P1/P2=0、P3=1（复核状态记录缺失，现已补记；补记后未再复审）。自动化文件选择器事件不代替人工OS对话框、真实vault或M2用户签收；详见[DEV-110](tasks/DEV-110.md)。

DEV-112修复Obsidian预览快照遗漏来源内容版本的问题：指纹按(source_id, version_sha256)排序，同ID内容变化会使旧预览失效，来源数组单纯重排则不会。23项ImportPanel回归、TypeScript与diff通过；Erdos首轮复核后的状态独立覆盖已补，最终复审待回。仅关闭客户端确定性工程切片，不代表DEV-111/M2/MVP用户验收完成，详见[DEV-112](tasks/DEV-112.md)。

DEV-113增加跨主题隐私清除隔离验证：同一owner两个topic使用同一个source_id，purge目标topic后其source/version/chunks/generation/relation/lease与物理向量表均删除，另一topic内容、索引元数据、chunks、generation和物理向量表行保留。测试断言数据库为PG17；通过scripts/test_pg_queue.py在私有Unix socket隔离PG17.11执行，1 passed。Laplace首轮审查发现的目标chunks、另一topic generation及运行时版本断言均已补；最终复审未发现具体缺陷，审查者未运行测试或核验运行器。仅关闭隐私清除测试工程切片，M2/MVP签收仍开放，详见[DEV-113](tasks/DEV-113.md)。

DEV-109进一步限制显式日期问题的日程证据：日期格式仅接受 `YYYY-MM-DD` 与 `YYYY年M月D日`，无效/歧义日期、跨局部片段配对或日期冲突均拒绝。新增15个合成参数；DEV-107/084/082相关回归98 passed/56 deselected，Ruff/diff通过；两轮静态复核发现的3项P2均已修，Mill最终只读终审P0–P3=0（未运行测试/构建）。只关闭确定性规则工程切片，不代表真实模型日期理解、T-031或M4验收。

DEV-108受限DeepSeek合成答案评测已运行：冻结v4 + BGE-small/reranker Top-5，19次串行调用、q19跳过，384输出token；SDK请求体发送前6000字节限制，报告以0600新文件写入。第二轮19/19调用成功、0失败，usage 25,384输入/1,927输出tokens，估算$0.0099276；条件估算上限$0.0554496，不是账单硬上限。首轮192-token预算运行4次后停止，1次provider_error，原因未确定。旧报告兼容修复后离线定向219 passed/1 deselected、Ruff/diff通过。Pascal实现静态复核P0–P3=0但未运行测试。19条人工语义评分仍待完成，`semantic_answer_quality=not_measured`、`model_approval=false`；T-031、M4与MVP仍开放。私密报告不提交。详见[DEV-108](tasks/DEV-108.md)。

DEV-107要求明确问到周几时，回答中的营业时刻与引文里的同一天绑定；校验周几别名/范围/并列日、前置或紧邻括号后置标签、排除日和每日范围。对回答扩日、日期二选一、限定词串配及模糊表述保守拒答。受影响回归含33个本票参数，合计75 passed/56 deselected；Ruff和diff通过。前三轮只读复核提出的具体问题已返修并覆盖，第四轮审查因Agent平台用量上限无结果，未宣称独立终审通过。未运行真实模型、网站或生产构建；R-047/T-047通用忠实度、T-031及M4/MVP整体仍开放，详见[DEV-107](tasks/DEV-107.md)。

DEV-099新增独立v5中文合成检索holdout：4个虚构领域、8份文档、32段证据、48题（24可答/24不可答），由独立盲审修复4项P2后冻结SHA-256 `29e0d71a4f76607640c41ec4c25a11a796dc924e508bda78fda87d2bc555ea9e`。预声明Recall@5≥0.90、MRR@5≥0.85、answerable empty=0的候选检索gate在character-bigram与BGE-small/reranker测试中通过。通用baseline screen的MRR .80低于本票.85门槛；baseline实测.9792，另按本票门槛复核仍通过。派生摘要[retrieval-summary.json](../evals/chinese-smoke-v5/retrieval-summary.json)从已存排名计算空列表数并绑定原报告SHA，不重跑模型。cosine/reranker raw logit/gap范围仍重叠，不支持可答性阈值；候选空列表率不表示生成拒答，答案质量、模型审批和M1–M9用户验收仍开放。独立复核P0–P3=0，工程切片已同步至open/Draft PR #42；Basic Memory需求/测试/参与/协作页为v1.87.0/v1.95.0/v1.246.0/v3.4.0并已读回。模型输出和资源回执见[v5评测记录](../evals/chinese-smoke-v5/README.md)与[DEV-099](tasks/DEV-099.md)。

DEV-098让普通问答在基础候选含有问题明确提及的关系实体时，沿当前PostgreSQL活动代次补入端点均被完整提及的显式关系事实或两跳路径；两跳证据作为一组优先放入五块上下文预算，放不下时整组跳过并标记受限。关系引文按当前完整块重验，代次变化拒答；只读复核提出的中文复合词误命中与路径被预算拆分问题已修复。8项定向单测、隔离PostgreSQL17集成1项、Ruff lint、相关文件格式检查及diff检查通过；Poincare最终复核P0–P3=0。`tests/test_grounded_chat.py`基线原有格式差异未扩大格式化修改。本票不代表通用图搜索或R-036/MVP整体验收完成，详见[DEV-098](tasks/DEV-098.md)。

DEV-097为普通同schema备份恢复增加显式操作者核对与激活：比较原根和恢复根的费用/删除投影，要求六项确认；激活时先冻结账户并停用已有授权、再隔离原根、最后解除恢复根hold。复核返修增加中断后的匹配PG/stale PID恢复及冻结顺序断言；7项CLI回归、隔离PostgreSQL 17端到端1项通过，Wegener独立返审P0–P3=0。端到端测试没有真的SIGKILL CLI，而是预启动同根PG复现遗留实例。投影核对失败保持`prepared`，避免将恢复锁死。此为M9工程切片，不代表外部尾账、RPO/备份保留、用户恢复演练或M9/整体MVP签收完成；详见[DEV-097](tasks/DEV-097.md)。

DEV-096在问题补采表单中将当前问题作为模拟目录查询建议值；未手动修改的查询随问题更新，手动修改后保留，问题变化会清除旧预览并取消在途读取。预填和同步不自动预览/采集；候选仍经用户明确复核与提交。4项新增合成 UI 回归及TypeScript/Vite构建通过；前两轮独立复核提出的P3覆盖缺口均已返修，Hilbert最终复核P0–P3=0。实现提交b72afd9已同步至open/Draft PR #42且PR正文已更新；Basic Memory需求、测试、参与记录与协作总览均已同步。仅关闭M3交互便利切片，不关闭M3/R-008、T-031或M1–M9；详见[DEV-096](tasks/DEV-096.md)。

DEV-095补齐成功零候选回答进入问题补采的人工交接：在无已绑定自动补采run且只读状态核验成功时，原问题预填到既有补采表单并标记`missing_evidence`；点击不发送写请求。用户仍需指定网址、核对授权/限额并显式提交。仅为M3/R-008交互切片，不关闭M3/R-008、T-031或M1–M9；详见[DEV-095](tasks/DEV-095.md)。

DEV-094在引用重新核验成功后，按真实PDF页字符区间显示物理页码；区间通过来源版本绑定到现有采集JSONB，不新增schema migration。旧PDF缺少可信区间时提示“PDF页码不可用”，非PDF不显示页码。定向PG、API、UI和构建检查通过；Parfit终审P0/P1/P2=0、P3=1，剩余来源历史增长性能风险已记为未来实测项。此工程切片不替代M2/M4/M8或M1–M9用户验收，详见[DEV-094](tasks/DEV-094.md)。

DEV-093补齐M5个人记忆生命周期的合成集成证据：跨两个主题/会话读取个人记忆、隔离主题记忆；更正后owner revision使旧上下文失效并向后续调用提供新值；忘记后未来上下文不含该记忆，历史仍保留。记忆管理页现在明确范围和模型授权边界。真实模型语义质量与M1–M9用户验收仍开放，详见[DEV-093](tasks/DEV-093.md)。

DEV-092已从DEV-091干净检出准备入口走通临时合成浏览器路径：登录种子主题、使用固定夹具向量的本机dense检索（页面显示的BGE-M3 profile仅为元数据）、当前原文核验、明确模拟预算/数据授权、MockTransport回答与引用重新核验，最后`stop`删除临时根并释放端口。只证明工程流程和引用闭环，不证明真实模型语义质量/费用，也不替代M1–M9用户签收；详见[DEV-092](tasks/DEV-092.md)。

DEV-076完成评测器双向空结果指标与独立v4合成留出集；盲审20/20通过。字符bigram基线Recall@5=1.0/MRR@5=0.9583；复用本机INT8权重的离线评测Recall@5/10=1.0、MRR@5=1.0，但无答案题候选列表非空8/8（空列表0/8）；旧预筛失败仅说明排名未空，不测最终回答拒答。model_approval=false。DEV-076当时未运行BGE-small/reranker（DEV-079随后单独诊断）；T-031生成阶段拒答质量未测，生产默认不变。评测器33项、3项既有watchdog回归和2项新增CLI回归，Ruff与diff检查通过。详见[DEV-076](tasks/DEV-076.md)。

DEV-077开放正式渐进式主题的首采概览问题入口：索引完成后，用户显式准备可编辑草稿，复用已有聊天授权/发送门禁。两项定向UI回归和TypeScript通过；Ramanujan最终独立复核P0–P3=0。仅关闭首采到可编辑概览问题入口切片；真实回答质量、T-031、R-008/M3和整体MVP验收仍开放。详见[DEV-077](tasks/DEV-077.md)。

DEV-078在回答引用卡片增加显式原文复核：严格验证坐标类型、引用身份、当前快照、分块区间、来源版本和精确引文；后台取消清除旧内容，旧请求不会解锁新核验。前两轮复核发现的6项问题均已修复，12项定向UI回归、TypeScript、Vite生产构建和diff检查通过；Laplace最终独立复核P0–P3=0，工程切片完成。T-031、R-008/M3和整体MVP验收仍开放。DEV-078提交[16b2559](https://github.com/RicheTB/voice-knowledge-assistant/commit/16b255932bf2f6e2a6518a91af2a505fd59f330d)已同步并核实于open/Draft PR #42。详见[DEV-078](tasks/DEV-078.md)。

DEV-079在冻结v4上完成BGE-small与reranker的真实本机离线排名诊断：Recall@5/10、MRR@5均为1.0，无答案候选非空8/8（空列表0/8），三种未校准信号范围重叠；v4未运行生成模型，故不测答案拒答。43项定向测试、Ruff和diff检查通过。McClintock最终只读复核P0–P3=0，模型未经审批、生产默认不变。仅关闭排名诊断工程切片，T-031答案质量及整体MVP仍未验收。详见[DEV-079](tasks/DEV-079.md)及[v4评测记录](../evals/chinese-smoke-v4/README.md)。

DEV-080工程切片已完成：有界Obsidian Markdown文件夹导入，忽略 `.obsidian`、`.trash` 和附件，来源ID为去根目录相对路径SHA-256，且请求不含路径；保留完整快照与16来源/64KiB/64块门槛。API 228项、客户端两文件20项及最终竞态单文件9项、TypeScript/Ruff/diff通过；Halley最终复核P0–P3=0。原生OS目录选择器、任意规模整库同步及M2/MVP整体验收仍未完成。详见[DEV-080](tasks/DEV-080.md)。

DEV-081实现回答引用的按需定位：点击/键盘激活后仅按原回答快照解析对应chunk，严格校验resolve响应结构、profile/source/version与Unicode码点跨度，成功时在规范化证据文本中高亮精确引文。返修后聊天46 passed、API 16 passed、DEV-078快照过期回归1 passed/81 skipped，TypeScript和diff检查通过；Zeno最终独立静态复核P0–P3=0。代码及交付文档提交[db2b88c](https://github.com/RicheTB/voice-knowledge-assistant/commit/db2b88cbf2091a330b09eded71156e5a1bf7c693)已推送并核实为open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42) head。此切片定位索引保存文本，不表示跳转原网页或PDF页；真实浏览器/读屏及整体MVP验收仍开放。详见[DEV-081](tasks/DEV-081.md)。

DEV-082完成回答明确时刻的窄范围引文支持校验：回答中的ASCII `HH:MM` 必须出现在本次实际引用跨度中，否则以 `time_unverified` 拒答并清空引用；非时刻问题、时间变更请求及清单语境保持原行为。核心回归28 passed，隔离PG持久化/历史/API/SSE回归1 passed，客户端回归2 passed/81 skipped，TypeScript/Ruff/diff通过。Huygens最终独立盲测6/6符合预期，P0–P3=0；错对象同时间仍可能漏判，且这不是真实模型质量评测，T-031保持红色。详见[DEV-082](tasks/DEV-082.md)。

DEV-083经复跑完成本机合成 Web 端到端验收：137字节 Markdown 以“仅本机”授权入库，PG/Worker索引成功；BGE-M3 dense 检索返回1条候选，分数0.6786（不是答案置信度）；当前快照resolve返回来源原文及18:25/19:10。采集任务 `9529bd74-4bf6-4c93-a893-ea15a81def44`，索引任务 `47cef566-e84f-4c94-8f00-c6a421fde55d`，来源版本 SHA-256 `0e4eb73215137dbb267d46bcb2960f91848b0e31dbb1b1ced91726ac2e50818c`。外部网页采集计数0/20；聊天页显示“模型未配置”且创建会话禁用，未创建会话或调用供应商。仅本机合成路径通过；T-031、真实模型/费用、语音及M1–M9整体验收仍开放。详见[DEV-083](tasks/DEV-083.md)。

DEV-084修复明确地点时间引用错配：完整地点名（含城市/区域）与完整ASCII `HH:MM` 必须在同一引用分句支持；多地点问题无法配对时拒答，且补齐“闭馆时刻”问法、编号子串和中文逗号边界。`tests/test_grounded_chat.py` 97 passed，Ruff/diff通过；Newton最终独立只读边界复核P0–P3=0，未运行测试。仅关闭该工程切片；地点词表不构成通用实体理解，T-031与整体MVP仍开放。详见[DEV-084](tasks/DEV-084.md)。

DEV-085完成评测语义分层：无答案题空排名率只说明检索候选结果为空，不等于聊天模型拒答；新预筛仅看Recall/MRR，报告明确 `answerability_abstention=not_measured` 且 `model_approval=false`。66项定向测试、Ruff、diff检查通过，Ampere最终独立只读复核P0–P3=0。实现提交[7ca664d](https://github.com/RicheTB/voice-knowledge-assistant/commit/7ca664ddb802fce1d97c9214574dec5d619d16f1)已推送到open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)。历史v4数据与产品运行时未改。仅关闭评测工程切片，T-031生成阶段回答质量及整体MVP仍开放。详见[DEV-085](tasks/DEV-085.md)。

DEV-086修正聊天结果、模型操作和授权页将模拟 usage 标成“真实”的误导文案；现改称运行时回报，并明确模拟试用中的 usage/费用是模拟值。返修后1项定向UI测试通过（46项按名称跳过），TypeScript、Vite生产构建及diff检查通过；Euler最终只读复核P0–P3=0。修复后本机合成浏览器验收通过：无授权发送被 `grant_required` 拦截；显式模拟授权后部分回答、引用、未答问题草稿和模拟usage标签正确，问题只进入草稿、无新增响应POST；零provider请求。临时PG目录已删除、服务停止、端口释放。不调用真实模型或产生费用。实现提交[9a28202](https://github.com/RicheTB/voice-knowledge-assistant/commit/9a2820227bb98086e4dafca895cb3d15d0e77840)已推送至open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)。T-031和整体MVP仍开放。详见[DEV-086](tasks/DEV-086.md)。

DEV-087新增冻结v4离线回答回放CLI，以实际问题/证据/原始输出复用现有回答契约和证据校验；逐题criteria为人工编写并冻结的检查要点，不宣称是独立语义答案金标。报告先进入0700私有暂存目录，文件权限0600，完整写入后原子不覆盖发布；目标符号链接不会被跟随。人工回执绑定题集、criteria和最终交付结果。定向测试12 passed，覆盖无效Unicode输出保留分母；Ruff/compileall/diff通过；20题全无候选负控为拒答8/8、可答误拒12/12，该反例不是质量通过。入口仅接受 `source=mock`；语义质量仍 `not_measured`、`model_approval=false`，T-031未关闭。Noether确认Unicode返修关闭其P2。实现提交[496d8c2](https://github.com/RicheTB/voice-knowledge-assistant/commit/496d8c27142a4625a06af542ae8892345625fc25)已推送并核实为open/Draft [PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42) head。详见[DEV-087](tasks/DEV-087.md)与[v4评测说明](../evals/chinese-smoke-v4/README.md)。

DEV-075为SearchPanel三类与EntityRelations一类POST只读查询加入后台取消、迟到回执隔离和显式恢复；隐藏清空候选/核验原文/关系结果并保留输入。返修后8 passed/34 skipped，Client TypeScript/diff通过，Fermat最终独立只读复核P0–P3=0。仅关闭工程切片，R-077/T-077和MVP仍开放。详见[DEV-075](tasks/DEV-075.md)。

DEV-074治理聊天页父级会话目录与模型配置GET的后台生命周期：隐藏时取消/忽略迟到结果，前台显式刷新才恢复核对；目录重查失败继续锁定旧目录，配置未核对时已有会话发送保持禁用，创建POST及未知ID不受影响。定向回归5 passed/21 skipped，TypeScript/diff通过；Godel最终只读复核P0–P3=0。本工程切片关闭，T-077/R-077与整体MVP仍开放。详见[DEV-074](tasks/DEV-074.md)。

DEV-073修复TXT导入按key恢复GET的后台生命周期：恢复读取与提交POST隔离，隐藏时取消并拒绝迟到回执，原key和未知提交状态保持不变；回前台由用户显式以原topic/key重查。定向回归2 passed/4 skipped，TypeScript与diff检查通过；Godel最终只读复核P0–P3=0。本工程切片关闭；T-077/R-077与整体MVP仍开放。详见[DEV-073](tasks/DEV-073.md)。

DEV-072修复SourcePanel手动恢复key查询的后台生命周期：独立by-key GET在页面隐藏时取消并拒绝迟到成功/失败；返回前台不自动重查，显式点击才按原key重试。新增两条定向回归（2 passed/75 skipped），客户端TypeScript与diff检查通过；Godel最终只读复核P0–P3=0，首轮P2并发缺口与文档P3均关闭。本票仅关闭该工程切片；仅合成UI/API，T-077/R-077与MVP整体仍开放。详见[DEV-072](tasks/DEV-072.md)。

DEV-071修复首次采集初次恢复by-key GET的后台生命周期：初始隐藏不读，读取中隐藏取消专用GET并拒绝迟到回执，前台恢复需显式查询。不同待确认key和已知task ID保持归属；待确认key B结束后仍可查询初次key A；普通重查锁语义不变，GET取消不影响在途POST。16 passed/59 deselected，TypeScript/diff通过；Beauvoir最终独立复核P0–P3=0。代码[019bfe8](https://github.com/RicheTB/voice-knowledge-assistant/commit/019bfe89db9ea0f8218d53060d3911582be431a7)已推送Draft PR #42。仅合成UI/API；未跑完整套件、生产构建或真实浏览器。R-077/T-077及整体MVP仍开放。详见[DEV-071](tasks/DEV-071.md)。

DEV-070修复SourcePanel来源溯源详情GET的后台可见性：隐藏取消读取、清除已展示元数据和旧错误；即使fetch忽略abort，迟到成功/失败也不能写回。返回前台不自动重读，提示用户显式点击；覆盖隐藏首次挂载后、监听注册前恢复可见的竞态。最终聚焦7 passed/62 deselected，TypeScript/diff通过；Carver两轮独立复核首轮P3修复后终审P0–P3=0。DEV-071随后补齐初次by-key恢复GET后台取消与显式核对；其他T-077/R-077路径仍部分覆盖，整体MVP仍开放。详见[DEV-070](tasks/DEV-070.md)。

DEV-069补齐SourcePanel网页采集授权GET的后台可见性门禁：页面隐藏时取消GET、清除旧授权并清空排队刷新；回到前台不自动重读，只有手动GET成功才恢复采集与授权修改。读与授权写入分离；pending POST跨后台继续运行，但回执不能跳过显式核验。另取消挂起的本地文件准备，避免后台周期后旧提交绕过授权门禁；即使FileReader迟到也不发上传POST。最终定向6 passed/58 skipped，TypeScript/diff通过，Copernicus独立终审P0–P3=0。合成数据，无生产构建/浏览器验收；T-077/R-077和整体MVP仍开放。详见[DEV-069](tasks/DEV-069.md)。

DEV053为T-031冻结检索诊断切片，已通过独立终审；最终报告为[quality-v2.json](../evals/dev053-retrieval-diagnostics-v1/quality-v2.json)。后续冻结排名离线交替回放把q10 gold提升至第4位，但Recall@5由0.9333升至1.0的同时MRR@5由0.9333降至0.9167，且无答案题仍0/2空结果；该规则已拒绝生产化，T-031仍红。真实回答质量与MVP整体签收仍开放。

DEV056验证了主题知识提案及其原文证据在隔离PG dump/restore后保留，并在删除清单重放后清除；FORMAT3目录与漂移校验覆盖新增表。此为M9工程回归，不证明正式本机CLI恢复、费用/删除尾账完整或用户签收通过。

DEV057通过隔离合成根实际执行本机`init`、`backup`、`restore` CLI，核对一条知识提案的完整状态和精确引文在恢复后不变，manifest记录新表，`restore_hold=true`且普通`run`被拒绝。使用合成资产验证器，不导入/运行模型依赖；Ptolemy独立只读复核P0–P3=0。正式用户数据恢复演练、权威费用/删除尾账和用户M9签收仍开放。

DEV058修正检索空态引导并增加1条定向回归（1 passed/6 skipped）；Ego Lite合成浏览器在390×844px核对视口宽度并作登录DOM/工作区截图视觉检查，在320×740px检查登录页/工作区DOM越界列表为空。Averroes独立上下文终审P0–P3=0。该工程切片完成不等于M8、移动端/读屏或M1–M9用户验收通过。

DEV059修复模型设置的过时操作提前清除新操作忙碌态：三条并发回归3 passed/22 skipped，覆盖乱序结果、旧读取迟到和撤权被新加载取消后的授权状态；TypeScript检查通过，Locke独立终审P0–P3=0。提交4ec2a03已同步至Draft PR #42并核对head一致。T-077仍部分通过，M8及整体MVP验收不变。

DEV060修复自动补采面板旧详情请求被取消时清除新列表加载状态的问题；一条新增并发回归修复前稳定失败、修复后1 passed/108 skipped，TypeScript与diff检查通过。Lorentz指出的两个断言缺口已补齐，Euclid独立终审P0–P3=0；实现提交[4872d4d](https://github.com/RicheTB/voice-knowledge-assistant/commit/4872d4d9102ca0bd6c84d3bebec0584f3fe168e4)已同步Draft PR #42。T-077仍部分通过，M8及整体MVP验收不变。

DEV061为授权保存请求增加等待态回归：pending时刷新/保存按钮、预算输入和同意勾选保持禁用，点击刷新不产生第二次配置读取，回执后显示新授权并释放忙碌态；1 passed/25 skipped，TypeScript与diff检查通过，Rawls独立终审P0–P3=0。它只补T-077一个客户端路径，后台暂停和其他读取面仍未覆盖。

DEV-062修复首次浅采集未知回执后切换主题会丢失恢复入口：恢复key在登录Session内按topic ID保存；A→B不向B发送A的key，返回A时只用原key GET恢复，登出后状态清除。新增合成跨主题回归2 passed/16 skipped，TypeScript检查、Vite生产构建及diff检查通过；Ampere独立终审P0–P3=0；实现提交[bace24b](https://github.com/RicheTB/voice-knowledge-assistant/commit/bace24b1f6fec9600f1cff58e628d0fa0c258664)已推送并在[Draft PR #42](https://github.com/RicheTB/voice-knowledge-assistant/pull/42)核实。该工程切片不代表R-008/M3或M1–M9验收通过。

DEV-063完成冻结17条合成查询的候选模型对照：BGE-small粗排Recall@5/10=1.0、MRR@5=.9556，reranker后MRR@5=1.0；BGE-M3 INT8 Recall@5/10=1.0、MRR@5=.8889。两条无答案题仍返回候选（0/2空结果），T-031保持未通过；质量筛选未通过，model_approval=false，BGE-M3 FP32仍是生产基线。INT8模型587,023,534 bytes，评测墙钟3.972s，峰值RSS约1.69GB；结果SHA256=46e41c0ab4216e334f47667b42abde0fea26537bb7498b9fca9aa20e4e05720e。详见[DEV-063](tasks/DEV-063.md)与[候选评测报告](../evals/dev063-model-candidates-v1/README.md)。

DEV-063复核返修将FP32/INT8 profile与精确manifest SHA固定配对；评测前重验模型快照；量化/推理均执行磁盘及RSS硬门槛。56项唯一相关测试、Ruff、compileall、diff通过；Boole第四轮终审P0–P3=0。此后保留本机INT8候选并在10,997,776,384 bytes可用空间时通过9GiB预检，完成真实离线推理，watchdog completed；T-031仍红且未批准候选切换生产FP32。

DEV-064补上聊天历史读取的后台取消：隐藏页面取消专用history GET并释放加载态；返回前台不自动重读，迟到回执不进入消息列表或解锁首次发送，用户需显式刷新。合成定向回归1 passed/15 skipped，TypeScript与diff检查通过；Ramanujan最终只读终审P0–P3=0。实现提交[461028e](https://github.com/RicheTB/voice-knowledge-assistant/commit/461028e1c5a70018da11ba21fa1718d47ba4aa7c)已推送Draft PR #42；任务票区分实现提交和后续交付文档，PR当前head以GitHub实时状态为准。T-077/R-077仍部分覆盖，M8与整体MVP验收仍开放。详情见[DEV-064](tasks/DEV-064.md)。

DEV-065补上模型设置页配置与授权GET的后台暂停。仅读取请求使用可取消通道；保存、撤权及账本核对POST保持原请求和忙碌状态。初始隐藏不发GET，活动读取取消后不自动重读，迟到回执不能覆盖界面，必须显式刷新恢复；未知写入回执及较迟核对回调不能自动清除警告。5条受影响回归通过（含1条既有保存等待态回归；24 skipped），TypeScript与diff通过；Peirce独立终审P0–P3=0。实现提交[e2dbdcf](https://github.com/RicheTB/voice-knowledge-assistant/commit/e2dbdcf3681b826727a75eec43ca88d9778851db)已推送Draft PR #42。T-077/R-077仍部分覆盖，M8与整体MVP验收仍开放。详情见[DEV-065](tasks/DEV-065.md)。

DEV-066暂停记忆管理页的主题/个人记忆GET：任意隐藏周期会取消读取、拒绝迟到回执并清除旧列表；隐藏启动和后台写后核对不发GET，恢复前台须显式刷新。保存/忘记POST独立继续；卸载期间隐藏仍给写入范围加手动核对门禁；本人更正回执只有匹配提交内容与预期版本，且GET再次匹配回执，才允许推进草稿CAS基准。12条定向回归、TypeScript/diff通过；Harvey独立终审P0–P3=0。代码提交[b8314fe](https://github.com/RicheTB/voice-knowledge-assistant/commit/b8314feca948c63c8b67486ad16101fcec7485ec)已推送到保持open/Draft的PR #42。Basic Memory测试/需求/开发者记录更新至v1.47.0/v1.39.0/v1.196.0。详情见[DEV-066](tasks/DEV-066.md)，R-077/T-077和MVP整体验收仍开放。

DEV-067补齐自动补采页后台读取暂停：隐藏时取消策略、来源授权、最近决定和单响应补采GET，拒绝迟到回执并清除旧结果；初始隐藏不读，回到前台不自动重读，策略/最近决定需分别手动刷新，单响应决定需单独手动刷新。Workspace回放来源授权GET也随隐藏取消、清空快照并等待显式重读。修复React未跟踪`document.hidden`导致恢复后按钮仍禁用的问题；策略保存PUT和取消POST不因隐藏而中止。4项ResearchPanel定向回归与1项Workspace生产路径回归通过；原研究测试112项在新增回归前全量通过；TypeScript/diff通过。Wegener独立终审P0–P3=0。代码[769c523](https://github.com/RicheTB/voice-knowledge-assistant/commit/769c5234322d3a81e60f7377f4df544fc9b5f6e3)已推送，PR描述已同步；任务票：[DEV-067](tasks/DEV-067.md)。Basic Memory测试/需求/开发者记录已同步至v1.48.0/v1.40.0/v1.197.0；T-077/R-077及整体MVP仍开放。

DEV-068补齐Workspace来源目录GET的后台取消与显式恢复：隐藏/初始隐藏不显示旧快照，回前台必须手动刷新；恢复期间发生来源变化会排队再读，成功核对前导入/移除继续锁定。隐私页往返保留手动刷新要求；独立读取取消不会中止移除POST。Node 24.22.2定向6 passed/5 skipped，TypeScript与diff检查通过；Hooke（gpt-6.2-sol）最终只读终审P0–P3=0。仅合成UI/API；无模型/provider/外站调用、用户资料或费用。未跑生产构建/真实浏览器，T-077/R-077仍部分覆盖；任务票：[DEV-068](tasks/DEV-068.md)。

DEV-104在用户另行启用并保存策略revision后，才允许已核验部分回答的明确缺答项进入既有精确网址、限额和Worker流程；原零候选策略与旧策略默认值保持安全。索引后仍由用户显式重新提问。该工程切片不代表开放搜索、真实回答质量、M3整体验收或M1–M9用户签收完成，详见[DEV-104](tasks/DEV-104.md)。

## 完整清单

在basic-book的`项目/语音知识助手MVP/质量验收/`读取：

- `MVP 需求清单与实现状态`：按模块列R编号、首版/后置、实现状态和验收目标。
- `MVP 测试清单与执行结果`：对应T编号、已通过范围、失败/未执行项、准确证据与完整测试文件索引。

需求R与测试T同数字对应；任务真源为[任务目录](tasks/)。DEV任务done仅代表本票范围，测试文件存在不代表测试通过；真实PG/BGE+合成数据不等于真实文本模型质量。DEV015异常信号探针因平台内容检查中断（非用户拒绝）而保持未验证；按原任务记录不重跑或委派。

## 执行顺序与通过门禁

|阶段|操作入口|需要的证据|
|---|---|---|
|M1 本机准备|[首次试用](FIRST-TRIAL.md)和[正式本机手册](LOCAL-RUNBOOK.md)|环境检查、登录和模型/外发配置；缺条件明确失败|
|M2 资料|上传TXT/Markdown/文本PDF、受限Obsidian Markdown批次，或已授权指定URL；DEV-102支持超限vault按相对路径选子集并在来源快照变化后重预览；DEV-103验证选中子集经HTTP→Worker→PG→SearchService的合成服务端链路（PG17.11 1 passed，固定向量）；DEV-110验证自动化合成浏览器从webkitdirectory选择、相对路径子集预览到单次POST/索引/检索（19候选、忽略3项、选中2篇，本次捕获的449字节请求体未含合成vault根路径）；DEV-094按精确引文区间显示PDF物理页码；DEV-100引导切片已完成|任务/原件/版本/索引/引用须一致；DEV-103固定向量不代表语义质量；DEV-110由Ego Lite自动化触发文件选择器，不代表人工操作macOS原生对话框或真实vault通过；M2整体与用户验收仍开放|
|M3 渐进补采|[有界自动补采](automatic-research.md)|创建主题时可选择仅本机或渐进网页授权；DEV048校验精确host/期限/同意。DEV049可预填最多3个host内的首采URL；DEV051问题补采可从本机模拟目录追加纯URL到草稿；DEV052模拟主题可预览最多3个首采候选，显式采集/索引后把概览问题带入可编辑草稿；DEV-077将首采完成后的概览草稿入口开放给正式渐进主题。只在用户显式发送时创建持久回答；DEV-062验证首次浅采集key跨主题切换后按原主题只读恢复，登出后清除且不重发采集/响应POST。DEV-104增加部分回答缺答项的独立持久授权，复用精确URL/额度，索引完成后由用户显式重新提问。候选逐项反馈重复/容量状态；候选不提交、建题不采集、完成Worker不自动调用模型；既有授权、数据范围和预算门禁保持有效。临时PG+MockTransport浏览器流程已走通，回答只引用合成证据。集中研究、真实搜索、通用自动研究规划、真实答案质量和整体M3仍待验。|
|M4 问答质量|[授权对话](authorized-chat.md)、冻结主题评测|DEV046要求缺证子问逐字绑定原问题、完整有效引用/assessment/current snapshot，history作为审计文本与当前响应/snapshot/SSE按各自契约校验。DEV-109要求显式日期问题的每个时刻由同一局部引文片段中的同日证据支持；15个新增合成参数及DEV-107/084/082兼容回归共98 passed/56 deselected，Ruff/diff通过；3项静态复核发现均已修，Mill最终只读终审P0–P3=0（未运行测试/构建）。DEV-107补充显式周几时刻必须由同日引文支持，防止用周六时刻答周日、跨时刻串配或把单日答案扩大为每天；相关合成回归83 passed/56 deselected，Ruff/diff通过；第五至七轮发现的8项可复现问题已修，Boyle第八轮独立静态终审P0–P3=0。此结论不替代真实语义或M4用户验收。旧DEV042根先SQL006审计，再执行receipt绑定的`migrate-chat`证明；缺少证明不得激活。最新迁移兼容回归覆盖source/target effect后崩溃续行、journal恢复前报告SHA/marker门禁、旧无报告根接管、report-before-step与开放准入保留、两处smart shutdown的连接竞态：重点PG17组合4 passed/99.75s；扩展后的连接竞态用例复跑1 passed/8.50s；迁移单测195 passed，Ruff/py_compile/diff通过。Maxwell对迁移恢复差异独立只读复核P0–P3=0，不代表完整DEV046或M4签收。receipt格式4写入后，旧CLI（仅支持formats 1–3）不可直接回滚使用。普通0.38本机根由`migrate-chat-local`显式inspect、确认baseline hash后升级，并拒绝额外DB客户端。结构契约不证明真实模型会正确拆问；语义评测与M4用户验收仍待进行|
|M5 多轮记忆|同会话追问、跨主题个人偏好、更正/忘记；DEV-093合成PG17验证两主题/独立会话、主题记忆隔离、偏好更正/忘记和历史保留|结构生命周期已验证；真实模型多轮理解与用户验收仍待进行；有限历史/摘录不等于无限历史语义召回|
|M6 持久交付|按原key/事件游标恢复，正常重开|先存后发、快照/全文一致；未知写入不重发|
|M7 安全删除|[隐私清除](topic-privacy.md)|权限/SSRF/输入限制、普通移除和隐私清除区别、迟到内容不复活；DEV-114覆盖chat finish与purge双向锁顺序，DEV-115覆盖purge后同会话begin重放拒绝|
|M8 可用体验|资料→问答→证据→补采→记忆/删除；DEV050补键盘焦点/播报，DEV058纠正检索空态提示，DEV-106保护草稿恢复，DEV-116解释8种任务错误码，DEV-117保护知识审核候选后台读取，DEV-119/120补来源目录读取失败/恢复/空态/数量/截断，DEV-121补会话目录读取状态与已核实空态，DEV-122为会话选项增加可访问分组语义，DEV-123为已核实为空的主题/任务列表播报状态，DEV-124为知识审核候选成功读回空态单播，DEV-125为记忆管理复用常驻状态区并仅播报已确认空态|DEV-125：聚焦回归8 passed/19 skipped、Node24.22.2 TypeScript/Vite49 modules和diff通过，Bernoulli终审P0–P3=0；实现commit Actions run204通过Linux PostgreSQL17迁移矩阵24/24。DEV-124返修后6 passed/8 skipped，Huygens终审P0–P3=0。DEV-123五项定向回归5 passed/43 skipped，Peirce终审P0–P3=0；run199/run200/run201迁移矩阵均24/24。DEV-122/121局部证据见上方版本记录。局部代码证据不代表全产品状态矩阵通过；其他组件空/加载/失败/超限/partial、真实移动设备/读屏与完整M8/MVP验收仍开放|
|M9 交付恢复|[正式本机手册](LOCAL-RUNBOOK.md)|DEV-097提供同schema核对、冻结账本授权、中断PG恢复与受控解除hold；返审、外部费用/删除尾账、RPO/保留期及用户演练仍开放|

DEV-088补齐M4离线部分回答报告：最终用户可见文本包含缺答子问，逐题SHA绑定展示文本和结构化缺答项；只用合成双子问回归，不修改冻结v4，不测真实模型质量。详见[DEV-088](tasks/DEV-088.md)。

DEV-089完成本机合成资料到聊天的整合走查，并修复上传成功后文件框仍显示旧文件的问题：只有受理回执校验成功才清空原生文件输入；读取失败或提交状态未知时保留文件。新增一项定向UI回归通过；走查使用本地MockTransport，无真实provider/费用。该证据不替代T-031真实答案质量或M1–M9用户验收。详见[DEV-089](tasks/DEV-089.md)。
DEV-090为v4回答criteria增加逐子问到必需事实的显式映射及加载校验，修正q08遗漏的晨读卡标识位置并保留v1/冻结题集；17项定向测试、Ruff、compileall及20题mock负控通过（可答误拒12/12、明确不可答拒答7/7、q19歧义排除1题）。review-v3将q19标N/A并排除出人工pending/完成门禁；criteria-v1/report-v2/review-v2保持兼容。Noether返审发现的P2/P3实现缺口已修复，最终只读复核P0–P3=0；实现已推送至open/Draft PR #42（commit 83bf893）；真实模型质量未测，T-031和整体MVP仍开放。详见[DEV-090](tasks/DEV-090.md)。

DEV-091为干净Git检出增加单命令本机合成试用准备器，覆盖锁定Python/前端依赖、固定Node24缓存运行器、前端构建和只读预检；不启动/连接数据库、不触碰工作区、不读取密钥或调用模型。25项聚焦测试、带`NODE_ENV=production`/外部uv重定向/模型密钥哨兵及`omit=optional` npm配置的隔离干净检出首跑和幂等运行通过。apps外链、源码/public环境文件、Vite临时写入外链及FIFO状态探针通过；旧dist中的.env/.npmrc按大小写不敏感文件名检出后强制清洁重建；客户端PUBLIC/.NPMRC也在安装前拒绝；平台optional包完整树/权限摘要能识别lib/tsc缺失或可执行位丢失并触发npm ci。Popper前六轮16项发现均已返修，第七轮最终窄范围独立终审P0–P3=0；此工程切片完成。此工程便利项不替代T-031或M1–M9。详见[DEV-091](tasks/DEV-091.md)。

每次验收记录版本/源hash、输入和模型/策略版本、执行人、命令、通过/失败/跳过、原件路径及剩余限制。历史失败保留，修复后的结果另写；不同票/重跑次数不能累加为全量测试数。实际命令应从对应任务和证据报告取，不直接盲跑可能包含被拒异常生命周期探针的旧全套脚本。

完整最小文本MVP要求所有本期需求都有可复核证据、阻断缺陷为零，并由用户完成[FIRST-TRIAL的M1–M9记录](FIRST-TRIAL.md#首次验收记录)。模拟闭环不替代真实模型质量或用户签收；语音、移动端、Milvus为后续范围。

## 版本记录

历史缺号说明：现存版本表未找到v1.2.0、v2.30.0、v2.31.0及v3.5.0的可核实记录，无法判断这些版本是未分配还是漏记；保留缺号，不推断或补造历史内容。

|版本|日期|成员|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|补缺失验收入口，链接两页单一清单，明确M1–M9执行与证据门禁|
|v1.1.0|2026-11-23|Codex|M3增加补采完成后恢复原问题草稿的验收点，明确仍由用户手动发送|
|v1.3.0|2026-11-24|Codex|更新M3局部验收证据，加入DEV044历史响应409后回执恢复与零POST模拟验证，保留整体签收门槛|
|v1.4.0|2026-11-24|Codex|记录DEV045历史响应并发核验修复；准确注明DEV015异常信号探针由平台中断且非用户拒绝，保留M3及M1–M9整体验收门槛|
|v1.5.0|2026-11-24|Codex|登记DEV046部分可答契约和持久事件一致性工程证据；保留真实模型语义质量与M1–M9用户签收门槛|
|v1.6.0|2026-11-24|Codex|记录DEV046首轮独立复核返修范围和迁移/重放/API兼容门槛；第二轮复核及真实质量、M1–M9签收仍开放|
|v1.7.0|2026-11-24|Codex|补充SQL006之后单独执行chat 003迁移证明的激活门禁；真实语义质量与M1–M9验收仍开放|
|v1.8.0|2026-11-24|Codex|登记普通本机根的显式002→003升级入口及PG17回归；DEV046最终独立复核和M1–M9验收仍开放|
|v1.9.0|2026-11-25|Codex|补充DEV046旧receipt-v2/audit-v2激活后续行、pending数据漂移失败门禁的PG17回归证据；明确Kepler最终复核、真实模型语义和M1–M9用户验收仍开放|
|v2.0.0|2026-11-25|Codex|登记marker摘要必须绑定durable intent与当前已验证marker的修复和PG17篡改负例；Kepler最终复核、真实模型语义和M1–M9验收仍开放|
|v2.1.0|2026-11-25|Codex + Arendt|记录恢复前marker门禁、普通启动schema-only校验与Web partial正文契约修复；当前复核及真实模型语义、M1–M9验收仍开放|
|v2.2.0|2026-11-25|Codex|更新receipt-v2旧根崩溃续行、activation report SHA预检及无报告旧根PG接管证据；独立终审、真实模型质量和M1–M9验收仍开放|
|v2.3.0|2026-11-25|Codex|同步DEV046提交`a160a72`的Ubuntu 24.04固定24-case迁移矩阵通过证据；独立终审、真实模型质量和M1–M9验收仍开放|
|v2.4.0|2026-11-25|Codex + Maxwell|记录receipt格式4回滚边界、PG smart shutdown入口/teardown竞态覆盖、195项迁移单测及Maxwell对迁移恢复差异的P0–P3=0复核；真实模型质量、完整DEV046与M1–M9验收仍开放|
|v2.5.0|2026-11-25|Codex|记录DEV047部分回答缺答项只读计划与手动草稿交接；不代替M3/M4语义质量或M1–M9用户验收|
|v2.6.0|2026-11-25|Codex + Laplace + Aristotle|记录DEV048主题创建模式与有界网页授权的工程验收；创建不抓取，M3初始概览/语义研究及M1–M9用户验收仍开放|
|v2.7.0|2026-11-25|Codex + Laplace + Aristotle|补充DEV048主题身份绑定同意、unknown冲突草稿恢复、已保存授权可见/可撤销；第二轮集成静态复核待完成，整体MVP仍开放|
|v2.8.0|2026-11-26|Codex + Linnaeus|登记DEV048最终限定复核P0–P3=0、3个前端文件175项定向回归及构建检查；M3与M1–M9整体验收仍开放|
|v2.9.0|2026-11-26|Codex + Newton|记录DEV049首采URL显式启动/unknown恢复路径、主题切换不重复、10项主题引导与51项来源回归、构建通过和Newton返修复核P0–P3=0；M3整体和M1–M9用户验收仍开放|
|v2.10.0|2026-11-26|Codex|登记DEV050键盘skip-link、检索/聊天异步焦点保持与status播报；25项定向测试、类型检查/构建和模拟浏览器验证通过，独立复核待回，M8/M1–M9用户验收仍开放|
|v2.11.0|2026-11-26|Codex|按首轮复核补常驻live region、真实Tab/Enter/Space路径、后续Tab焦点与进行中防重复提交回归；Node24.22.2下25项定向测试及构建通过；最终独立复核和M8/M1–M9用户验收仍开放|
|v2.12.0|2026-11-26|Codex + Darwin|登记DEV050最终独立终审P0–P3=0并关闭工程切片；M8整体和M1–M9用户验收仍开放|
|v2.13.0|2026-11-26|Codex + Pauli（范围建议）+ Erdos（终审）|DEV051定向18项、类型检查/生产构建通过，独立终审P0–P3=0；只关闭本机模拟目录补采切片，自动概览/集中研究和M3/M1–M9验收仍开放|
|v2.14.0|2026-11-26|Codex|登记DEV052合成主题概览工程切片和手动发送门禁；3项定向UI、2项Python、类型检查/生产构建通过；独立复核待执行，真实研究质量和M3/M1–M9验收仍开放|
|v2.15.0|2026-11-26|Codex + Chandrasekhar|DEV052最终UI10项/69筛除、Python2项/48筛除，TypeScript/Vite构建与diff通过，独立只读复核P0–P3=0并已推送；Node版本差异及未重跑PG持久层如实记录，R-008/M3/M1–M9仍开放|
|v2.16.0|2026-11-26|Codex + Nash|记录DEV052候选逐项反馈、普通模式授权文案、首采超限与URL规范化返修；受影响UI两文件32/32、构建/diff通过，Nash复核P0–P3=0；临时PG+MockTransport全流程和历史读回成功；真实搜索/模型质量及M3/M1–M9仍开放|
|v2.17.0|2026-11-26|Codex + Parfit|记录DEV053冻结检索分数诊断、8项单测与隔离PG单节点证据，Parfit最终只读复核P0–P3=0；T-031仍红，首版整体验收未完成|
|v2.18.0|2026-11-26|Codex|记录DEV056提案数据备份/恢复和隐私删除工程回归；M9 CLI演练、T-031及整体MVP验收仍开放|
|v2.19.0|2026-11-26|Codex|记录DEV057本机backup/restore CLI合成e2e及恢复hold门禁；独立复核待回，权威尾账、T-031和MVP用户验收仍开放|
|v2.20.0|2026-11-26|Codex + Ptolemy|记录DEV057独立终审P0–P3=0；PR同步、正式恢复演练、权威尾账、T-031和MVP用户验收仍开放|
|v2.21.0|2026-11-26|Codex|登记DEV058检索空态文案回归与390/320px窄屏浏览器证据；独立复核、M8/M1–M9整体用户验收仍开放|
|v2.22.0|2026-11-26|Codex + Averroes|补DEV058逐视口检查证据与独立终审P0–P3=0；M8及M1–M9用户验收仍开放|
|v2.23.0|2026-11-26|Codex|登记DEV059模型设置过时加载竞态的复现、初始定向回归与类型检查；T-077仍部分通过，独立复核/PR同步及M8/M1–M9验收仍开放|
|v2.24.0|2026-11-26|Codex + Bacon|增加乱序结果提交与撤权最终状态断言；3项定向回归、类型检查及diff检查通过；最终终审与PR同步待完成|
|v2.25.0|2026-11-26|Codex + Locke|DEV059最终独立终审P0–P3=0；PR同步及M8/M1–M9用户验收仍开放|
|v2.26.0|2026-11-26|Codex|DEV059提交4ec2a03已同步Draft PR #42，GitHub head核验一致；T-077部分通过，M8/M1–M9用户验收仍开放|
|v2.27.0|2026-11-26|Codex|DEV060修复自动补采列表旧请求提前解除新加载状态；新回归先复现后通过1项，TypeScript/diff通过；独立终审与PR同步待完成|
|v2.28.0|2026-11-26|Codex + Euclid|补齐DEV060回归的取消与加载完成断言；最终独立终审P0–P3=0，PR同步待完成|
|v2.29.0|2026-11-26|Codex|DEV060实现提交4872d4d已推送并在Draft PR #42核验；T-077仍部分通过，整体MVP验收仍开放|
|v2.32.0|2026-11-27|Codex · gpt-6-luna|DEV-062实现提交bace24b已同步并核实于Draft PR #42；PR保持open/Draft，R-008/M3和整体MVP验收仍开放|
|v2.33.0|2026-11-27|Codex · gpt-6-luna|记录DEV-063粗排/精排真实本机合成集候选指标与INT8转换未推理的资源限制；不改生产默认，T-031与MVP验收仍开放|
|v2.34.0|2026-11-27|Codex · gpt-6-luna；Boole · gpt-6-luna（复核发现返修、最终返审待回）|修复DEV-063模型精度/profile错标和下载/评测资源守卫；50项定向测试、Ruff、compileall、diff通过。现有模型指标未重跑，INT8推理待9GiB磁盘预检，生产基线与MVP门槛不变|
|v2.35.0|2026-11-27|Codex · gpt-6-luna；Boole · GPT-6 (Codex，独立复核)|修复DEV-063直接INT8入口可绕过9GiB磁盘门槛、量化器初始磁盘读取失败可能遗留子进程；统一README与任务票资源现状/门槛；56项唯一相关测试及静态检查通过，第四轮最终复核待回|
|v2.36.0|2026-11-27|Codex · gpt-6-luna；Boole · GPT-6 (Codex，第四轮终审)|补充推理期间磁盘下降调用链回归和布尔RSS收据拒绝；56项唯一相关测试与静态检查通过，第四轮终审P0–P3=0、无回归；DEV-063保持部分完成|
|v2.37.0|2026-11-27|Codex · gpt-6-luna；Archimedes · 只读定位；Ramanujan · gpt-6.2-sol（独立终审）|DEV-064修复会话历史GET未随页面后台暂停取消；返修3项P3后最终P0–P3=0；1条定向回归、TypeScript和diff通过，提交461028e已推送Draft PR #42；T-077与整体MVP仍开放|
|v2.38.0|2026-11-27|Codex · gpt-6-luna；Avicenna · gpt-6.2-sol（只读定位）；Peirce · gpt-6.2-astra（独立终审）|DEV-065暂停ChatSettings后台配置/授权读取并隔离POST写操作；5条定向回归、TypeScript和diff通过，两轮审查返修后P0–P3=0；提交e2dbdcf同步Draft PR #42；校正DEV-064当前head表述；T-077和整体MVP仍开放|
|v2.39.0|2026-11-27|Codex · gpt-6-luna；Ohm · gpt-6.2-sol（只读定位）；Harvey · gpt-6.2-astra（独立复核）|DEV-066实现MemoryPanel后台读取暂停、卸载期间写入门禁和严格更正版本核对；12项定向回归、TypeScript/diff通过；Harvey独立终审P0–P3=0；GitHub/BM同步待完成，T-077与整体MVP仍开放|
|v2.40.0|2026-11-27|Codex · gpt-6-luna|完成DEV-066代码提交、PR #42推送及Basic Memory三份项目记录同步；PR保持open/Draft，R-077/T-077和整体MVP仍开放|
|v2.41.0|2026-11-27|Codex · gpt-6-luna；Wegener · inherited model（独立终审）|DEV-067自动补采后台读取取消/显式恢复实现与4项ResearchPanel回归、1项Workspace生产路径回归；研究测试112项此前全量通过，新增用例通过；TypeScript/diff通过；终审P0–P3=0，PR同步待完成，T-077与整体MVP仍开放|
|v2.42.0|2026-11-27|Codex · gpt-6-luna|确认DEV-067代码已推送至Draft PR #42且PR描述已同步；Basic Memory记录同步至v1.48.0/v1.40.0/v1.197.0；T-077/R-077及整体MVP仍开放|
|v2.43.0|2026-11-27|Codex · gpt-6-luna；Hooke · gpt-6.2-sol（独立终审）|DEV-068来源目录GET后台取消/显式恢复、恢复期间来源变化跟进读取、隐私页门禁保留；6项回归通过、TypeScript/diff通过，终审P0–P3=0；代码提交274caf1及交付文档已同步PR #42，Basic Memory测试/需求/参与记录v1.49.0/v1.41.0/v1.198.0；T-077/R-077及整体MVP仍开放|
|v2.44.0|2026-11-27|Codex · gpt-6-luna；Lovelace · gpt-6.2-sol（实现）；Copernicus · gpt-6.2-astra（独立终审）|DEV-069分离授权GET与POST、后台清除授权门禁并阻止跨后台的旧文件提交上传；首轮P2/P3已修复，最终6项定向回归通过、TypeScript/diff通过，终审P0–P3=0；T-077/R-077及整体MVP仍开放|
|v2.45.0|2026-11-27|Codex · gpt-6-luna；Lovelace · gpt-6.2-sol（实现）；Carver · gpt-6.2-astra（两轮独立终审）|DEV-070来源溯源详情GET后台取消/显式恢复、旧元数据清除和订阅前可见性同步；返修后7项定向回归、TypeScript/diff通过；终审P0–P3=0；by-key/T-077与整体MVP仍开放|
|v2.46.0|2026-11-27|Codex · gpt-6-luna；James/Faraday/Dewey/Locke（多轮只读复核）；Beauvoir · gpt-6-astra（终审）|DEV-071初次恢复GET后台取消/显式核对、pending key与task ID归属保护；16项定向回归、TypeScript/diff通过；五轮返修后终审P0–P3=0；代码提交019bfe8已推送PR #42；T-077/R-077及整体MVP仍开放|
|v2.47.0|2026-11-27|Codex · gpt-6-luna|校正DEV-070历史状态：DEV-071已完成初次by-key恢复GET工程切片；其他R-077/T-077路径和MVP整体仍开放|
|v2.48.0|2026-11-27|Codex · gpt-6-luna；Carson · gpt-6-luna（独立只读复核）|DEV-063 BGE-M3 INT8离线候选评测完成；no-answer门槛0/2失败、model_approval=false，FP32生产基线不变；指标及网络审计边界经复核修订并推送commit 98659ff至Draft PR #42|
|v2.49.0|2026-11-27|Codex · gpt-6-luna；Godel · gpt-6.2-astra（首轮独立复核）|DEV-072手动恢复by-key GET后台取消与显式重试实现；2项定向回归、TypeScript/diff通过；首轮P2并发覆盖及任务记录状态待返修确认|
|v2.50.0|2026-11-27|Codex · gpt-6-luna；Godel · gpt-6.2-astra（最终独立复核）|DEV-072 P2并发覆盖与文档P3均关闭、最终P0–P3=0；本工程切片关闭，T-077/R-077及整体MVP仍开放|
|v2.51.0|2026-11-27|Codex · gpt-6-luna；Godel · gpt-6.2-astra（最终独立复核）|DEV-073 TXT导入恢复GET后台取消/显式同key重查；2项定向回归、TypeScript/diff通过；最终P0–P3=0；仅关闭本工程切片，R-077/T-077和MVP仍开放|
|v2.52.0|2026-11-27|Codex · gpt-6-luna；Godel · gpt-6.2-astra（最终独立复核）|DEV-074聊天页父级目录/config读取后台暂停及显式刷新；补齐已选会话发送门禁回归；5项定向回归、TypeScript/diff通过；最终P0–P3=0；T-077/R-077与MVP仍开放|
|v2.53.0|2026-11-27|Codex · gpt-6-luna；Fermat · gpt-6.2-astra（最终独立复核）|DEV-075四类POST只读查询后台取消和显式恢复；已显示结果隐藏清理与状态保留回归；8 passed/34 skipped、TypeScript/diff通过；最终P0–P3=0；R-077/T-077与MVP仍开放|
|v2.54.0|2026-11-27|Codex · gpt-6-luna；Meitner · gpt-6.2-sol（题集作者）；Confucius · gpt-6.2-astra（独立盲审）|DEV-076评测器双向空结果指标、v4合成留出集与协议基线；盲审20/20通过、定向33项单测/Ruff/diff通过；基线拒答筛选失败，T-031与MVP验收仍开放|
|v2.55.0|2026-11-27|Codex · gpt-6-luna；Meitner · gpt-6.2-sol（题集作者）；Confucius · gpt-6.2-astra（独立盲审）；Lorentz · gpt-6.2-astra（复核）|DEV-076复用本机BGE-M3 INT8资产完成v4离线评测；无答案空结果0/8、筛选失败；watchdog CLI扩展，3项既有+2项新增回归/Ruff通过；T-031保持红色|
|v2.56.0|2026-11-27|Codex · gpt-6-luna；Meitner · gpt-6.2-sol；Confucius · gpt-6.2-astra；Lorentz · gpt-6.2-astra（最终独立复核）|DEV-076 watchdog CLI覆盖与v4 INT8评测结果/收据校正完成；3项既有watchdog测试+2项新CLI回归通过；Lorentz终审P0–P3=0；T-031仍红|
|v2.57.0|2026-11-27|Codex · gpt-6-luna；Ohm · gpt-6.2-astra（缺口建议）；Ramanujan · gpt-6.2-astra（首轮复核）|DEV-077正式渐进主题首采恢复后，选择会话可见并编辑概览问题；不发送响应；2项定向UI回归通过/93按名跳过、TypeScript通过；首轮3项P3待返修后终审，R-008/M3/T-031仍开放|
|v2.58.0|2026-11-27|Codex · gpt-6-luna；Ohm · gpt-6.2-astra（缺口建议）；Ramanujan · gpt-6.2-astra（最终复核）|DEV-077正式首采概览问题进入可编辑输入框；2项定向UI回归、TypeScript通过，准备动作无响应POST；最终P0–P3=0；R-008/M3/T-031及整体MVP仍开放|
|v2.59.0|2026-11-27|Codex · gpt-6-luna|DEV-078回答引用卡片按原快照显式重新核验；3项定向回归、TypeScript和diff检查通过，尚未独立复核；仅关闭引用复核切片，T-031/R-008/M3和整体MVP仍开放|
|v2.60.0|2026-11-27|Codex · gpt-6-luna；Dirac · gpt-6.2-astra（首轮复核）；Erdos · gpt-6.2-sol（最终复核进行中）|DEV-078修复首轮1项P1、2项P2、2项P3；6项定向回归、TypeScript/diff通过；最终复核未签收，切片未关闭|
|v2.61.0|2026-11-27|Codex · gpt-6-luna；Erdos · gpt-6.2-sol（二轮复核）；Laplace · gpt-6.1-sol（三轮复核进行中）|DEV-078修复第二轮1项P2、4项P3；12项定向回归、TypeScript/diff通过；第三轮待回，切片未关闭|
|v2.62.0|2026-11-27|Codex · gpt-6-luna；Laplace · gpt-6.1-sol（最终独立复核）|DEV-078最终P0–P3=0；12项定向回归、TypeScript/diff通过；仅关闭会话引用复核工程切片，T-031/R-008/M3及整体MVP仍开放|
|v2.63.0|2026-11-27|Codex · gpt-6-luna|DEV-078补记Vite生产构建通过；独立复核结论与12项回归不变，整体MVP仍开放|
|v2.64.0|2026-11-27|Codex · gpt-6-luna|DEV-078提交16b2559已推送并核验于open/Draft PR #42；无代码改动/未重跑测试；T-031、R-008/M3和MVP整体仍开放|
|v2.65.0|2026-11-27|Codex · gpt-6-luna；Copernicus · gpt-6-luna；Mendel · gpt-6-luna；Harvey · gpt-6-luna；Bohr · gpt-6-luna|DEV-079完成真实BGE-small/reranker v4离线排名诊断；无答案候选非空8/8、未校准信号重叠；生成阶段未测，模型未批准|
|v2.66.0|2026-11-28|Codex · gpt-6-luna；McClintock · gpt-6-luna（最终复核中）|修复DEV-079缓存挂载卷监控与已校验HF符号链接复用；43项定向测试及静态检查通过；T-031和整体MVP仍开放|
|v2.67.0|2026-11-28|Codex · gpt-6-luna；McClintock · gpt-6-luna（最终独立复核）|DEV-079终审P0–P3=0，工程切片完成；43项定向测试和静态检查通过。T-031仍红、R-008/M3和整体MVP仍开放|
|v2.68.0|2026-11-28|Codex · gpt-6-luna|校正DEV-079入口摘要为终审P0–P3=0、工程切片已关闭；模型未批准，T-031与整体MVP仍开放|
|v2.69.0|2026-11-28|Codex · gpt-6-luna|记录DEV-080受限Obsidian Markdown导入、相对路径身份及容量/完整快照门槛；M2部分流程可用，整体MVP仍开放|
|v2.70.0|2026-11-28|Codex · gpt-6-luna|修复DEV-080路径信息进入来源ID与不可执行超限提示；完成控制字符校验及聚焦回归，独立终审/验收范围见任务票，MVP整体仍开放|
|v2.71.0|2026-11-28|Codex · gpt-6-luna；Kierkegaard · gpt-6.2-astra（二轮只读复核）|修正排除目录根选择、C1文件名过滤、完整快照成功后忽略计数；API 228、客户端20项及静态检查通过，最终终审待回，整体MVP仍开放|
|v2.72.0|2026-11-28|Codex · gpt-6-luna；Halley · gpt-6.2-astra（最终只读复核）|关闭DEV-080工程切片，终审P0–P3=0；API 228、前端两文件20及竞态单文件9项、TypeScript/Ruff/diff通过；原生浏览器及整体MVP用户验收仍开放|
|v2.73.0|2026-11-28|Codex · gpt-6-luna|DEV-080提交e753880已推送至Draft PR #42并确认远端head一致；PR仍open/Draft，未合并；未重跑测试，整体MVP仍开放|
|v2.74.0|2026-11-28|Codex · gpt-6-luna；Carver · gpt-6.2-astra（实现）；Nietzsche · gpt-6-luna（首轮复核）；Herschel · gpt-6-luna（二轮复核）；Kepler · gpt-6.2-astra（三轮复核）|DEV-081引用定位及前三轮问题记录；最终返修后的复核与PR同步待完成，原网页/PDF页跳转不在本切片内，整体MVP仍开放|
|v2.75.0|2026-11-28|Codex · gpt-6-luna；Pasteur · gpt-6.2-astra（最终复核中）|DEV-081修复多引用快照全局失效/迟到回执和U+0085空白差异；42项聊天回归、TypeScript/diff通过；最终独立复核与PR同步待完成，原网页/PDF页跳转及整体MVP仍开放|
|v2.76.0|2026-11-28|Codex · gpt-6-luna；Pauli；Turing；Zeno · gpt-6.1-sol（high）|记录Pasteur未返回结论、异快照/超时状态/焦点/竞态返修，46项聊天、16项API及旧快照聚焦回归通过，Zeno终审P0–P3=0；PR交付待核实|
|v2.77.0|2026-11-28|Codex · gpt-6-luna|DEV-081提交db2b88c已推送并核实为PR #42 head；未重跑测试。真实浏览器/读屏与MVP整体验收仍开放|
|v2.78.0|2026-11-28|Codex · gpt-6-luna|补齐DEV-082当前明确时刻引用支持工程交付的版本列表记录；PR #42 push/head事实见任务票及Basic Memory历史|
|v2.79.0|2026-11-28|Codex · gpt-6-luna|DEV-083真实浏览器本机合成资料主链路通过：上传/索引/dense检索/证据resolve；模型未配置门禁正确；T-031、语音和整体验收仍开放|
|v2.80.0|2026-11-28|Codex · gpt-6-luna|按DEV-083二审修订历史缺号说明与停机措辞；本机合成验收范围不变，MVP仍开放|
|v2.81.0|2026-11-28|Codex · gpt-6-luna|DEV-083最终只读文档复核P0–P3=0；仅更新任务状态，未重复执行代码测试；MVP仍开放|
|v2.82.0|2026-11-28|Codex · gpt-6-luna；Sartre；Epicurus；Newton|DEV-084三轮只读复核finding返修；聊天契约文件97项定向测试、Ruff/diff通过；终审P0–P3=0；T-031与整体MVP仍开放|
|v2.83.0|2026-11-28|Codex · gpt-6-luna|DEV-085初次更新：将无答案空排名解释为候选检索诊断并标记生成拒答未测；终版证据随后记入v2.84.0|
|v2.84.0|2026-11-28|Codex · gpt-6-luna；Ampere · gpt-6.2-astra（独立终审）|DEV-085完成检索/拒答指标分层；66项定向测试、Ruff/diff通过；最终复核P0–P3=0；T-031答案质量和整体MVP仍开放|
|v2.85.0|2026-11-28|Codex · gpt-6-luna|DEV-085实现提交7ca664d推送至open/Draft PR #42；版本列表保留v2.83、v2.84和最终交付修订|
|v2.86.0|2026-11-28|Codex · gpt-6-luna|记录DEV-086模拟usage标签修复、1项定向回归与生产构建；独立复核和PR推送待完成|
|v2.87.0|2026-11-28|Codex · gpt-6-luna；Euler · gpt-6.2-astra|DEV-086返修后独立终审P0–P3=0，定向测试、TypeScript/Vite构建和diff检查通过；修复后E2E未完成，PR同步待推送|
|v2.88.0|2026-11-28|Codex · gpt-6-luna；Euler · gpt-6.2-astra|DEV-086实现提交9a28202已推送至open/Draft PR #42；修复后E2E限制与T-031/MVP未关闭状态已同步|
|v2.89.0|2026-11-28|Codex · gpt-6-luna；Einstein · gpt-6.2-astra（设计只读评议）；Boyle · gpt-6.2-astra（独立复核）|DEV-087按5项finding返修；8项定向测试、Ruff、compileall、diff及负控CLI通过；返修终审与交付同步待完成，T-031/MVP仍开放|
|v2.90.0|2026-11-28|Codex · gpt-6-luna；Einstein · gpt-6.2-astra；Boyle · gpt-6.2-astra；Descartes · gpt-6.2-sol；Tesla · gpt-5.6-sol|DEV-087报告权限P2返修：O_EXCL/O_NOFOLLOW与0600，补权限/符号链接回归；校正文档中的逐题criteria描述和测试数。终审、最终验证与GitHub同步待完成，T-031/MVP仍开放|
|v2.91.0|2026-11-28|Codex · gpt-6-luna；Einstein · gpt-6.2-astra；Boyle · gpt-6.2-astra；Descartes · gpt-6.2-sol；Tesla · gpt-5.6-sol|DEV-087改为0700私有暂存+0600文件+原子不覆盖硬链接；解决macOS `/tmp`父目录符号链接兼容。11项定向测试、Ruff/compileall/diff与20题CLI负控通过；最终独立复核和PR同步待完成|
|v2.92.0|2026-11-29|Codex · gpt-6-luna；Einstein · gpt-6.2-astra；Boyle · gpt-6.2-astra；Descartes · gpt-6.2-sol；Tesla · gpt-5.6-sol；Noether · gpt-6.1-sol|DEV-087修复孤立Unicode代理项导致的评测中止，新增端到端负控；12项测试、静态检查及模拟CLI通过；Noether返修确认与GitHub同步待完成|
|v2.93.0|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol（最终返修复核）|Noether确认Unicode分母P2已关闭，复核未改文件/未运行测试；12项定向测试与CLI验证由Codex实跑；PR #42及Basic Memory同步待完成|
|v2.94.0|2026-11-29|Codex · gpt-6-luna|DEV-087实现提交496d8c2已推送到open/Draft PR #42并核实为远端head；工程切片交付，T-031/整体MVP仍开放|
|v2.95.0|2026-11-29|Codex · gpt-6-luna|DEV-088补齐部分回答最终展示/缺答项与SHA绑定；新增合成回归，真实T-031质量和整体MVP仍开放|
|v2.96.0|2026-11-29|Codex · gpt-6-luna|DEV-086修复后合成浏览器验收通过；明确授权门禁、部分回答和未答草稿行为；零provider请求，T-031和整体MVP仍开放|
|v2.98.0|2026-11-29|Codex · gpt-6-luna|DEV-089本机合成整合走查通过；修复上传受理后旧文件框残留，新增一项定向回归；未调用真实provider，T-031/M1–M9仍开放|
|v2.99.0|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol（独立语义复核首轮）|DEV-090新增criteria v2逐子问-事实映射与缺失映射拒绝；显式排除1道歧义题；首轮复核发现人工pending与v1标签限制缺口|
|v3.0.0|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol（返审发现P2/P3）|DEV-090修复人工review完成门禁及v1 ambiguous标签绕过；17项定向测试、静态检查和mock负控通过|
|v3.0.1|2026-11-29|Codex · gpt-6-luna；Noether · gpt-6.1-sol（最终只读复核）|Noether确认DEV-090两项返修均关闭，P0–P3=0；不代表真实模型质量或整体MVP验收|
|v3.0.2|2026-11-29|Codex · gpt-6-luna|DEV-090提交83bf893已推送并核实为open/Draft PR #42当前head；T-031和整体MVP仍开放|
|v3.0.3|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（首轮返修复核）|DEV-091聚焦测试、干净检出幂等运行及安全探针通过，等待第二轮独立复核；不替代T-031或M1–M9|
|v3.0.4|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第二轮返修复核）|DEV-091修复8项首/二轮finding；12项聚焦测试、omit=optional干净检出/幂等及安全探针通过，等待最终独立复核；不替代T-031或M1–M9|
|v3.0.5|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第三轮返修复核）|DEV-091修复前3轮10项finding；14项聚焦测试、旧dist清洁重建与旧回执失效验证通过；不替代T-031或M1–M9|
|v3.0.6|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第四、五轮返修复核）|DEV-091修复dist/.npmrc、平台optional包局部损坏及大小写变体文件检查；23项聚焦测试与隔离实跑通过；不替代T-031或M1–M9|
|v3.0.7|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第六轮返修复核）|DEV-091修复大写PUBLIC目录绕过和平台包可执行位完整性；25项聚焦测试及隔离恢复实跑通过；不替代T-031或M1–M9|
|v3.0.8|2026-11-29|Codex · gpt-6-luna；Popper · gpt-6.2-sol/high（第七轮最终窄范围终审）|DEV-091工程切片完成；独立终审P0–P3=0、25项聚焦测试及隔离恢复证据齐全；T-031与M1–M9仍开放|
|v3.0.9|2026-11-29|Codex · gpt-6-luna|新增DEV-092从干净检出到模拟回答/引用核验的浏览器工程证据；T-031语义质量和M1–M9用户验收仍开放|
|v3.1.0|2026-11-29|Codex · gpt-6-luna；Lovelace · gpt-6.2-sol（只读复核）|更正DEV-092检索表述为固定夹具向量，注明BGE-M3 profile仅是元数据；补齐复核与执行追溯入口|
|v3.2.0|2026-11-29|Codex · gpt-6-luna；Galileo · gpt-6.2-astra/high（独立只读复核及回执复查）|记录DEV-093跨主题个人记忆生命周期合成验证；复核P0–P3=0，保留模型语义/用户验收边界|
|v3.3.0|2026-11-29|Codex · gpt-6-luna；Parfit · 独立只读复核（返修复核中）|登记DEV-094 PDF引用页码及历史PDF降级提示；首轮1项P2已返修，最终复核待回执；M1–M9仍开放|
|v3.4.0|2026-11-29|Codex · gpt-6-luna；Parfit · 独立只读复核（最终返审）|DEV-094最终复核P0/P1/P2=0、P3=1；登记未测量的来源历史查询风险，不新增迁移；M1–M9仍开放|
|v3.6.0|2026-11-29|Codex · gpt-6-luna；Hypatia、Hooke · 独立只读复核（前两轮）|登记DEV-096补采问题建议查询与手动预览/提交边界；补旧候选/错误清理和在途取消/迟到回执两项P3回归；4项定向UI回归与生产构建通过，最终复核和整体MVP验收仍开放|
|v3.7.0|2026-11-29|Codex · gpt-6-luna；Hilbert · 独立只读复核（终审）|DEV-096前两轮P3均返修；最终P0–P3=0，4项定向回归、TypeScript/Vite构建、diff检查通过；待GitHub/Basic Memory同步，M1–M9仍开放|
|v3.8.0|2026-11-29|Codex · gpt-6-luna|DEV-096 GitHub与Basic Memory同步收口；M1–M9仍开放|
|v3.9.0|2026-11-29|Codex · gpt-6-luna|登记DEV-097同schema恢复激活，50项定向测试与隔离PG17端到端通过；独立复核、M9和整体MVP验收仍开放|
|v3.10.0|2026-11-29|Codex · gpt-6-luna；Wegener · 独立返审中|登记两项P2返修、7项CLI回归及隔离PG17残留进程恢复；未据此关闭T-070/M9或整体MVP验收|
|v3.11.0|2026-11-29|Codex · gpt-6-luna；Wegener · 独立返审|Wegener复核P0–P3=0；注明没有真实SIGKILL故障注入，T-070/M9与整体MVP验收仍开放|
