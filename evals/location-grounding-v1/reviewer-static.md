# DEV038 独立复核（冻结前）

状态：仅完成现有调用链静态核对，等待主通知冻结；未运行任何测试或应用服务。当前读取到的后端尚未增加 location_unverified，不能视作实现缺陷或最终签收。

## 约束与依据

- 已读根 AGENTS.md、README.md、CONTRIBUTING.md、ARCHITECTURE.md、docs/tasks/DEV-038.md（v0.1.0）。任务票基线 16ae51d49a65e7e87d673f26aa62552b3ff091ec 仅引述任务票，未用 Git 核实。
- 用户最新约束优先：仅写本目录 reviewer-*；不重复已通过旧测试，不跑关系查询、PG、browser、外呼、安装、Git/BM、DEV015；不复制主的火星反例或前端作者用例。
- 当前仅读取生产代码及相关文档，不导入运行时、不运行测试、不调用网络或数据库。

## 静态影响核对

|面向|已有接点与需冻结后复核的条件|
|---|---|
|历史|GroundedChatService.answer 的旧 key 先 begin，再 _validated_response；后者仅验证已有 assessment/context/snapshot/citation，不重新 validate_answer。ChatRepository.context 从历史消息摘录，不重分类。新位置校验必须限新生成路径，不能塞入历史读回校验。缺省/null assessment 保持原义。|
|用量|AuthorizedChatService._generate 在返回 output 前调用 _account；GroundedChatService 随后才 validate_answer、附 usage/model_id。新位置拒答应转换为合法结果，不能抛异常使成功回执丢失已知 usage/model。计费 guard 仍按既有 operation/授权执行。|
|SSE|ChatRepository.finish 将结果、assistant 文本和成功状态同事务保存；ChatStreamRepository._current 调 validate_evidence_assessment，再核 revision/snapshot/授权。API Answer、Response、Snapshot 严格模型均须认识新 outcome。事件本体仅 text/state，不含 outcome，事件协议无需扩展。|
|自动补采|AuthorizedChatRepository._after_finish 对所有完成结果进入 trigger_connected；ResearchRepository.trigger_connected 首先精确比较 assessment == {outcome: no_candidates, provided_count: 0}。新 outcome/正 count 应在任何 policy/队列操作前返回；不能拓宽为所有 insufficient_evidence。|
|回滚|保留新 outcome 在 core reader / API Literal / client decoder 中的读取兼容，再撤新生成规则。不应重分类或删除已落库结果、usage、事件。当前尚待主补齐 DEV038 运维说明；不执行回滚。|

## 预备增量验证（最多三组；冻结后按主验证覆盖缩减）

1. 跨片段证据挪用：位置句真实出现在本次另一片段，但模型只引用不包含该句的片段。不能以“任一片段存在相同句子”替代“所引片段完整覆盖”。使用合成普通场馆，不使用火星反例。
2. 多句覆盖缺口：两条独立位置陈述，只有第一句被引用完整覆盖，第二句虽出现在未引用片段中仍须拒答。用于检查逐句量词及引用绑定，不重复否定/截取/报价范围主用例。
3. 历史恢复不重新生成：构造已存旧 answered/citations_validated（含今天规则会拒绝的位置句），以原 key 读回，断言原结果不变且 runtime.generate 调用为 0；另读新 location_unverified 的 core/API/snapshot 边界。仅内存替身，不接 PG。

这些仅为候选，尚无通过结论。新 outcome 的失败关闭、真实用量保留、SSE/补采可在同一小脚本内对内存结果和生产纯边界检查，避免旧套件重跑。冻结前不执行脚本。

## 命令与限制

冻结前执行的命令仅 pwd、rg --files/rg -n、cat、sed -n、ls 及 reviewer-* 文本写入；早期一条 rg 因误用 .tsx 扩展名返回 2，已直接读取真实 .ts 文件纠正，无测试失败。

最终记录将补充精确验证命令、输入 SHA-256、运行日志、通过/失败/跳过和冻结后是否漂移。目前没有动态验证结论，不代表 PG 事务、真实账本、真实 SSE HTTP、浏览器、实际模型或回滚执行已验收。主原有证据仅沿用，不冒充独立重跑。
