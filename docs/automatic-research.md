# 预授权网址的自动补采

版本v1.8.0；2026-11-30；对应自动补采queue迁移007、[DEV-104部分回答补采](tasks/DEV-104.md)及[DEV-106补采草稿保护](tasks/DEV-106.md)。零候选补采既有行为与[DEV-023](tasks/DEV-023.md)、[DEV043草稿恢复](tasks/DEV-043.md)、[DEV047缺答子问题计划](tasks/DEV-047.md)保持兼容。工程验收状态与贡献真源见对应任务票。

用户先在“来源”授权精确host，再在“自动补采”授权1–5个精确HTTPS网址和限额。策略默认只对零候选回答补采。用户可再勾选“部分回答的明确缺答项自动补采”，该选择随策略revision持久化；旧策略及省略新字段的旧客户端PUT请求保持关闭。GET/PUT回执不增加字段：未单独授权时trigger继续为`no_candidates`，保留旧前端契约；单独授权后trigger为`no_candidates_or_partially_answered`，因此服务端与新前端需同版交付。API在保存成功回答的同一PG事务中决定是否安排一轮source_collect。部分回答仅对通过引用和原问题校验的缺答项补采。后台Worker获取指定网页、提取并索引。页面只读原response绑定的进度，索引完成后用户显式再次提问。

```mermaid
sequenceDiagram
  participant U as 用户/Web
  participant A as API/Conversation
  participant P as PostgreSQL
  participant W as 来源与索引Worker
  U->>A: 来源host + 精确URL/额度授权
  opt 用户另行启用部分回答补采
    U->>A: 显式启用部分回答缺答项补采并保存新revision
  end
  A->>P: CAS保存策略revision/期限/限额
  U->>A: 当前主题提问（原请求key）
  A->>P: 检索或确认初始空主题
  alt 真实零候选或部分回答有已核验缺答项
    A->>P: 保存回答，按原问题或缺答项检查去重及限额
    alt 已授权且有余额
      A->>P: 预占本轮全部请求额度 + 绑定实际任务ID
    else 过期/重复/额度耗尽/拒绝
      A->>P: 保存停止原因；不创建任务
    end
  else 其他回答或失败
    A->>P: 保留原回答状态
  end
  A-->>U: 已保存响应
  U->>A: GET原response的research
  A->>P: 只读决策和实际子任务
  P-->>U: 原始安排/停止及当前进度
  W->>P: 领取任务/每次请求计数/租约和授权校验
  W->>P: 持久原件/提取 → txt_import → 原子发布索引
  U->>A: 显式重新提问
```

## 硬边界

|项目|规则|
|---|---|
|发现与模型|仅registered_urls，无开放搜索；问题不拼接到外部请求；编排model_calls=0。精确URL自身是用户授权发送的内容|
|触发|已保存为succeeded。零候选须为no_candidates且provided_count=0。部分回答只有在策略`partial_answers_enabled=true`（独立显式勾选并保存新revision）时才可触发；还须有citations_validated、有效引文及快照，1–5个缺答项均须为原问题的连续原文。迁移前旧策略默认false。普通回答、模型拒答、冲突、检索异常及失效响应均不排队|
|初始空主题|sources开启，PG无活跃代次、data/index revision都0，且无vector sources、原件artifact、非空import payload；提交/交付再次核对。已上传待索引不能算空|
|预算|每revision最多1–5次；每轮1–20个HTTP请求、总预占1–20；单轮≥URL数且≤总额。含重定向的每次实际请求仍走原来源计数|
|时间|单轮30–600秒，总策略TTL1–86400秒；任务deadline不晚于策略到期，子索引沿用该期限|
|停止|同问题（NFC及空白归一）同revision只安排一次；额度耗尽/到期/撤权/排队上限/来源拒绝有明确原因；无新文字版本不重建索引|
|缺答项去重|同owner、主题和策略revision内逐项比较，空白归一仅用于比较；实际提交的补采问题在部分回答与零候选触发间共用空白归一后的哈希。已排过的缺答项即使取消也跳过；剩余项按回答列出顺序逐字保留，以一个空格连为一条本地missing_evidence任务；不从原始全部缺答列表构造未提交的聚合身份。全重复保存duplicate_question，新项额度不足保存budget_exhausted|
|额度不退|排队时预占完整单轮请求额度；取消、过期、失败、未知结果、提前无新内容均不退款。不把实际request_count当剩余额度|
|重配|expected_revision CAS，成功后递增revision并明确重授限额/期限，取消本功能关联在途采集与子索引；手动任务不受影响|
|隔离与隐私|owner固定服务端，所有路径限定topic；随机key只是内部任务标识，决策只认实际task_id；topic purge同时清理策略/决策/question hash|
|回答|自动补采不再调用收费模型，也不保证语义答案已找到；用户显式再次提问仍需现有模型/外发/费用授权|

这是确定性领域编排，没有新增运行时Planner/Quality Agent；Agents SDK仍用于已有Conversation。公开网络搜索、语义多轮研究和真实生成质量不在本切片，不能把本地合成证据当真实质量验收。

## HTTP与恢复

所有端点在`/v1/topics/{topic}`下，继承sources开关、loopback/token/host/origin限制及no-store。禁止额外query、GET body和未知JSON字段。

|方法/路径|输入与返回|
|---|---|
|GET /research-policy|返回原有字段enabled/live/revision/urls/max_runs/per_run_request_limit/total_request_limit/run_seconds/expires_at/started_runs/allocated_requests、trigger（`no_candidates`或`no_candidates_or_partially_answered`）、discovery=registered_urls、max_rounds=1、model_calls=0。未配置或旧策略使用trigger=`no_candidates`，字段形状保持兼容|
|PUT /research-policy|新客户端JSON含enabled、partial_answers_enabled、expected_revision、urls、max_runs、per_run_request_limit、total_request_limit、run_seconds、ttl_seconds；兼容省略partial_answers_enabled并按false处理。停用时必须为false，且urls空、所有限额/ttl为0；回执不增加字段，trigger按持久授权选择|
|GET /research-runs|返回{runs,has_more}，最近20条created_at/run_id降序，不等于全历史|
|GET /responses/{response_uuid}/research|返回{run:null或Run}；只读取，不触发任务|
|POST /research-runs/{run_uuid}/cancel|JSON恰为空对象；返回{run:Run}，只取消绑定任务及子索引|

Run字段为run_id/response_id/policy_revision/decision/reason/created_at/collection。decision为最初queued或stopped，后续以collection.state/phase为准；queued必须有缺口补采元数据，stopped必无collection且有停止reason。复用现有来源回执，不暴露租约/问题摘要hash/数据库内部字段。

失去保存回执时只GET：新revision说明当前策略已变化，不证明本次请求获胜；revision未变化也不能证明没有延迟提交，页面保持锁定。取消只POST一次，丢回执后按原response或目录核对。刷新页面会失去浏览器内存中的待写尝试，仍应先GET当前事实再明确新授权，不推断旧操作未执行。

### 补采完成后恢复问题

原响应的补采回执保留经严格校验的`supplement.question`；同一研究运行后续读取必须与已知run身份及完整supplement字段一致。采集和索引进入`complete`后，聊天响应下显示“带入补采问题（不发送）”。输入框为空或内容完全相同时可一键恢复；如果已有不同的非空草稿，页面保留原文并给出“保留草稿”和“替换草稿”两个明确选项。确认替换才会将回执原文写入当前输入框及会话草稿并聚焦输入框；保留不会改写草稿。提示绑定来源响应与当前会话；开始核验另一响应、刷新回执、发起发送、回执读取失效或离开会话时提示关闭，替换前再次核验来源身份及输入可编辑状态。两项选择均不发送HTTP请求。零候选回执保存原补采问题；部分回答回执只保存本轮缺答项。若历史问题含输入框拒绝的字符，页面保留原文并显示警示，只有草稿有效时才清除。索引失败、取消、仍在运行、`no_new_information`或停止决定均不显示入口。刷新后展开会话历史、核验原响应，也可恢复同一回执中的补采问题。[DEV043](tasks/DEV-043.md) [DEV-106](tasks/DEV-106.md)

403表示缺授权，409为版本冲突，410为主题已永久清除，503 mutation为storage_outcome_unknown。任何未知提交不得自动重试或换key。所有新授权/再次提问由用户明确操作。

## 升级和回退

1. 停止API与全部来源/索引Worker，按既有一致备份流程保存事实和原件；用户部署需先核对删除/费用恢复清单。
2. 安装包含queue迁移007的包并设置原`VKA_DATABASE_URL`，显式执行`vka-privacy migrate`（涵盖vector/queue/chat/billing）。迁移把既有策略`partial_answers_enabled`设为false；不在HTTP启动时自动迁移。
3. 重启当前版本进程；sources默认关闭，启用后仍需产品内双授权。确认GET策略初始未授权，随后按操作流程显式设置。
4. 回退功能优先显式停用研究策略并核对关联任务取消，再停进程/关闭sources；旧迁移器拒绝未知007，不删除迁移记录或表来强行降级。保留兼容读取/隐私清理路径并前向修复。旧备份恢复保持限制并重放最新删除清单，不能自动恢复外发。

## 从分歧答复定向核对

`GET /v1/topics/{topic_id}/responses/{response_id}/supplement-plan` 只读已保存的分歧答复。处理请求时按 owner、主题和已存在会话读取，复核资料快照、上下文及授权，并要求两条独立来源的核验引文。成功体含现有 `response` 和两个 `steps`，每项为 `kind` 与可编辑的 `question`。先列 `effective_date`，再列 `applicability`。问题结合原问题与两份来源 ID，原问题若含控制字符或拼接后越界，仅用来源 ID 和核对方向生成合法草稿。

网页在预览和选择时分别读取，比较两条引文及步骤。无分歧候选返回 409 `plan_unavailable`；资料、上下文或授权变化返回原有失效码。建议读取期间，当前答复的核验和重连等待该读取结束。服务端确认资料、授权或会话已失效时，页面清除旧答复、引文、当前历史显示和草稿入口。选择只进入普通手动草稿并填好缺口。此后用户可编辑问题、设置来源授权、填写网址和限制，再显式提交。用户的手动提交继续按原指定网址规则处理。建议读取不调用模型、不生成网址、不创建采集任务。开放语义研究与自动多轮执行待后续开发。[DEV040](tasks/DEV-040.md)

### 部分回答的未答问题计划

DEV047复用当前已验证的`partially_answered`响应，将其中1–5条`unanswered_questions`逐字作为`missing_evidence`步骤返回。读取和选择都会重新获取当前响应；Web同时绑定响应ID、原问题、回答、缺答列表、引用、资料快照、上下文版本和上下文受限标记。缺答项或这些证据字段变化、响应失效时不转入草稿。用户选择后只预填该子问题和`missing_evidence`缺口类型；网址、网络授权、请求上限、总耗时与实际提交仍需用户填写和确认。

上述只读计划用于手动交接缺答项，不会判断缺口是否真实、改写问题、拆分新的研究任务、发现网址、调用模型或自动采集。显式启用自动策略时，另由保存回答的事务按上表触发一轮补采。手动计划不代表开放语义研究、质量检查或知识整理已完成。当前接口不新增持久计划或schema，M3/M4整体验收仍开放。

## 修改记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|建立自动补采时序、授权/限额/恢复和queue006升级回退契约|
|v1.1.0|2026-11-06|Codex|添加从分歧回答到手动问题补采的只读契约|
|v1.2.0|2026-11-23|Codex|约定补采与索引完成后从持久回执恢复问题草稿；用户手动确认发送，不触发自动模型/采集请求|
|v1.3.0|2026-11-23|Codex + Pascal（只读复核）|固定run/supplement不可变身份校验、逐字恢复与无效草稿警示，并明确历史响应核验路径|
|v1.4.0|2026-11-25|Codex + Linnaeus|扩展只读补采计划，将部分回答缺答项逐字交给手动补采草稿；定向回归与独立只读复核P0–P3=0，不自动发现来源或提交采集|
|v1.5.0|2026-11-29|Codex|扩展成功回答的自动触发范围，明确逐字缺答目标、同版本逐项去重、共用预占额度及手动再问|
|v1.6.0|2026-11-29|Codex|将部分回答补采改为独立持久授权；迁移前策略默认关闭，保存新策略revision后才生效|
|v1.7.0|2026-11-29|Codex + Russell|修正跨触发去重身份：实际提交问题共用空白归一哈希，合并后复用回执不会重复排队，未提交的原始聚合不误判为已采；最终独立终审P0–P3=0|
|v1.8.0|2026-11-30|Codex + Ptolemy + Helmholtz|恢复补采问题时保护已有草稿；显式保留/替换、响应身份失效门禁及会话级草稿恢复，8项定向回归与Node 24构建通过，Helmholtz第三轮终审P0–P3=0；M8/MVP仍开放，详见DEV-106|
