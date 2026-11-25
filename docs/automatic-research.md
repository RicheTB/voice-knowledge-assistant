# 预授权网址的自动补采

版本v1.4.0；2026-11-25；对应0.21.0/DEV023、[DEV043草稿恢复](tasks/DEV-043.md)与[DEV047缺答子问题计划](tasks/DEV-047.md)。工程验收状态与贡献真源见对应任务票。

用户先在“来源”授权精确host，再在“自动补采”授权1–5个精确HTTPS网址和限额。回答提供0个候选且完成为no_candidates后，API在保存回答的同一个PG事务中安排source_collect；后台Worker获取指定网页、提取、索引。页面只读原response绑定的进度，索引完成后用户显式再次提问。

```mermaid
sequenceDiagram
  participant U as 用户/Web
  participant A as API/Conversation
  participant P as PostgreSQL
  participant W as 来源与索引Worker
  U->>A: 来源host授权 + 精确URL自动补采授权
  A->>P: CAS保存策略revision/期限/限额
  U->>A: 当前主题提问（原请求key）
  A->>P: 检索或确认初始空主题
  alt 有证据
    A->>A: 原授权模型回答路径；不自动补采
  else 真实零候选
    A->>P: 同事务保存拒答 + 去重/限额判断
    alt 已授权且有余额
      A->>P: 预占本轮全部请求额度 + 绑定实际任务ID
    else 过期/重复/额度耗尽/拒绝
      A->>P: 保存停止原因；不创建任务
    end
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
|发现与模型|仅registered_urls，无开放搜索；问题不拼接到外部请求；编排model_calls=0。精确URL自身是用户授权发送的内容|
|触发|已持久succeeded且evidence_assessment恰为no_candidates/provided_count=0；model_abstained、低相似度、检索异常均不自动触发|
|初始空主题|sources开启，PG无活跃代次、data/index revision都0，且无vector sources、原件artifact、非空import payload；提交/交付再次核对。已上传待索引不能算空|
|预算|每revision最多1–5次；每轮1–20个HTTP请求、总预占1–20；单轮≥URL数且≤总额。含重定向的每次实际请求仍走原来源计数|
|时间|单轮30–600秒，总策略TTL1–86400秒；任务deadline不晚于策略到期，子索引沿用该期限|
|停止|同问题（NFC及空白归一）同revision只安排一次；额度耗尽/到期/撤权/排队上限/来源拒绝有明确原因；无新文字版本不重建索引|
|额度不退|排队时预占完整单轮请求额度；取消、过期、失败、未知结果、提前无新内容均不退款。不把实际request_count当剩余额度|
|重配|expected_revision CAS，成功后递增revision并明确重授限额/期限，取消本功能关联在途采集与子索引；手动任务不受影响|
|隔离与隐私|owner固定服务端，所有路径限定topic；随机key只是内部任务标识，决策只认实际task_id；topic purge同时清理策略/决策/question hash|
|回答|自动补采不再调用收费模型，也不保证语义答案已找到；用户显式再次提问仍需现有模型/外发/费用授权|

这是确定性领域编排，没有新增运行时Planner/Quality Agent；Agents SDK仍用于已有Conversation。公开网络搜索、语义多轮研究和真实生成质量不在本切片，不能把本地合成证据当真实质量验收。

## HTTP与恢复

所有端点在`/v1/topics/{topic}`下，继承sources开关、loopback/token/host/origin限制及no-store。禁止额外query、GET body和未知JSON字段。

|方法/路径|输入与返回|
|GET /research-policy|返回enabled/live/revision/urls/max_runs/per_run_request_limit/total_request_limit/run_seconds/expires_at/started_runs/allocated_requests及固定trigger/discovery/max_rounds/model_calls；未配置revision0，其余可配项0/空|
|PUT /research-policy|JSON恰为enabled、expected_revision、urls、max_runs、per_run_request_limit、total_request_limit、run_seconds、ttl_seconds；停用urls空且所有限额/ttl为0；返回新策略|
|GET /research-runs|返回{runs,has_more}，最近20条created_at/run_id降序，不等于全历史|
|GET /responses/{response_uuid}/research|返回{run:null或Run}；只读取，不触发任务|
|POST /research-runs/{run_uuid}/cancel|JSON恰为空对象；返回{run:Run}，只取消绑定任务及子索引|

Run字段为run_id/response_id/policy_revision/decision/reason/created_at/collection。decision为最初queued或stopped，后续以collection.state/phase为准；queued必须有缺口补采元数据，stopped必无collection且有停止reason。复用现有来源回执，不暴露租约/问题摘要hash/数据库内部字段。

失去保存回执时只GET：新revision说明当前策略已变化，不证明本次请求获胜；revision未变化也不能证明没有延迟提交，页面保持锁定。取消只POST一次，丢回执后按原response或目录核对。刷新页面会失去浏览器内存中的待写尝试，仍应先GET当前事实再明确新授权，不推断旧操作未执行。

### 补采完成后恢复原问题

原响应的补采回执保留经严格校验的`supplement.question`；同一研究运行后续读取必须与已知run身份及完整supplement字段一致。采集和索引进入`complete`后，聊天响应下显示“带入原问题（不发送）”：将回执原文填入草稿并聚焦输入框。用户可检查或修改，再显式点击发送。若历史问题含输入框拒绝的字符，页面保留原文并显示警示，只有草稿有效时才清除。该操作不写服务端、不创建任务、不触发模型或采集；索引失败、取消、仍在运行、`no_new_information`或停止决定均不显示入口。刷新后展开会话历史、核验原响应，也可恢复同一回执中的原问题。[DEV043](tasks/DEV-043.md)

403表示缺授权，409为版本冲突，410为主题已永久清除，503 mutation为storage_outcome_unknown。任何未知提交不得自动重试或换key。所有新授权/再次提问由用户明确操作。

## 升级和回退

1. 停止API与全部来源/索引Worker，按既有一致备份流程保存事实和原件；用户部署需先核对删除/费用恢复清单。
2. 安装0.21.0并设置原`VKA_DATABASE_URL`，显式执行`vka-privacy migrate`（涵盖vector/queue/chat/billing），新增queue `006_automatic_research.sql`。不在HTTP启动时自动迁移。
3. 重启当前版本进程；sources默认关闭，启用后仍需产品内双授权。确认GET策略初始未授权，随后按操作流程显式设置。
4. 回退功能优先显式停用研究策略并核对关联任务取消，再停进程/关闭sources；旧0.20迁移器拒绝未知006，不删除迁移记录或表来强行降级。保留兼容读取/隐私清理路径并前向修复。旧备份恢复保持限制并重放最新删除清单，不能自动恢复外发。

## 从分歧答复定向核对

`GET /v1/topics/{topic_id}/responses/{response_id}/supplement-plan` 只读已保存的分歧答复。处理请求时按 owner、主题和已存在会话读取，复核资料快照、上下文及授权，并要求两条独立来源的核验引文。成功体含现有 `response` 和两个 `steps`，每项为 `kind` 与可编辑的 `question`。先列 `effective_date`，再列 `applicability`。问题结合原问题与两份来源 ID，原问题若含控制字符或拼接后越界，仅用来源 ID 和核对方向生成合法草稿。

网页在预览和选择时分别读取，比较两条引文及步骤。无分歧候选返回 409 `plan_unavailable`；资料、上下文或授权变化返回原有失效码。建议读取期间，当前答复的核验和重连等待该读取结束。服务端确认资料、授权或会话已失效时，页面清除旧答复、引文、当前历史显示和草稿入口。选择只进入普通手动草稿并填好缺口。此后用户可编辑问题、设置来源授权、填写网址和限制，再显式提交。用户的手动提交继续按原指定网址规则处理。建议读取不调用模型、不生成网址、不创建采集任务。开放语义研究与自动多轮执行待后续开发。[DEV040](tasks/DEV-040.md)

### 部分回答的未答问题计划

DEV047复用当前已验证的`partially_answered`响应，将其中1–5条`unanswered_questions`逐字作为`missing_evidence`步骤返回。读取和选择都会重新获取当前响应；Web同时绑定响应ID、原问题、回答、缺答列表、引用、资料快照、上下文版本和上下文受限标记。缺答项或这些证据字段变化、响应失效时不转入草稿。用户选择后只预填该子问题和`missing_evidence`缺口类型；网址、网络授权、请求上限、总耗时与实际提交仍需用户填写和确认。

这只是已生成缺答项的安全交接，不会判断缺口是否真实、改写问题、拆分新的研究任务、发现网址、调用模型或自动采集；它不代表开放语义研究、质量检查或知识整理已完成。当前接口不新增持久计划或schema，M3/M4整体验收仍开放。

## 修改记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|建立自动补采时序、授权/限额/恢复和queue006升级回退契约|
|v1.1.0|2026-11-06|Codex|添加从分歧回答到手动问题补采的只读契约|
|v1.2.0|2026-11-23|Codex|约定补采与索引完成后从持久回执恢复问题草稿；用户手动确认发送，不触发自动模型/采集请求|
|v1.3.0|2026-11-23|Codex + Pascal（只读复核）|固定run/supplement不可变身份校验、逐字恢复与无效草稿警示，并明确历史响应核验路径|
|v1.4.0|2026-11-25|Codex + Linnaeus|扩展只读补采计划，将部分回答缺答项逐字交给手动补采草稿；定向回归与独立只读复核P0–P3=0，不自动发现来源或提交采集|
