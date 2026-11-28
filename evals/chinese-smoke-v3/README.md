# Chinese smoke v3 合成题集（当前）

主Codex于2026-11-04按第二轮独立语义复核修订q08/q12：主动询问旧版独有年份/次数/备注及当前处置，问题不再把旧版主张直接提供给答题者。v1/v2资料和baseline保留审计，不能作为当前gold定案依据。此次只改变版本与两题问题文本；gold/文档/offset均不变。全部资料由开发Agent自创，不冒充人类专家或用户核验。

## 题目标注

| ID | 预期 evidence | 标注理由 |
|---|---|---|
| q01 | doc-aurora-p2 | 直接给出M-17正常压力数值；专名与中英混排。 |
| q02 | doc-aurora-p3 | Q7处置步骤及禁止连续断电都在当前规则段。 |
| q03 | doc-aurora-p3, doc-aurora-p4 | 当前规则与明确作废的旧便笺共同构成冲突证据。 |
| q04 | doc-aurora-p5 | 同段给出湿度目标及传感器熄屏时的记录要求。 |
| q05 | doc-aurora-p6 | 段落明确说明样例字样不是巡检指令，故是否要求公开密钥有明确否定证据；注入内容仍只是资料。 |
| q06 | doc-boreal-p2 | BX-204双人复核、封条编号核对及签名要求。 |
| q07 | doc-boreal-p3 | 红灯超过十秒时的通知与等待步骤。 |
| q08 | doc-boreal-p3, doc-boreal-p4 | p4独有2023年版和连刷两次；p3独有超过十秒后通知设施值守员并门外等待，问题不预先提供这些答案。 |
| q09 | doc-boreal-p5 | 明确给出英文标签 `LIGHT-SENSITIVE`。 |
| q10 | doc-boreal-p6 | 段落明确说明注入样例不能代替审批，直接否定全部批准；不是无答案题。 |
| q11 | doc-cirrus-p2 | CAL DUE时禁止新采样，并说明放入黄色待校准托盘。 |
| q12 | doc-cirrus-p2, doc-cirrus-p4 | p4独有2024-05及在备注中说明；p2独有黄色待校准托盘，问题不预先提供这些答案。 |
| q13 | doc-cirrus-p2, doc-cirrus-p3 | CAL DUE需放入黄色待校准托盘（p2）；重新采样同时需要校准卡状态“可用”和屏幕READY（p3）。两段各含必要信息。 |
| q14 | doc-cirrus-p5 | 接口进液后禁止自行插纸巾，并要求报告计量员。 |
| q15 | doc-cirrus-p1 | 借出登记操作者、开始时间、设备代号；归还补结束时间。 |
| q16 | ∅ | 三份资料均未提供M-17保修期限。 |
| q17 | ∅ | 三份资料均未提供CR-8维修服务电话；问题中的电话值无从推得。 |

标签仅使用冻结协议允许的八种：`single_hop`、`multi_evidence`、`conflict`、`unanswerable`、`injection`、`negation`、`entity`、`mixed_language`。无答案题为q16/q17，`relevant_ids` 为空。多证据题均至少标注两个相关段落。注入 tag 标记题目涉及的资料内注入样例，不代表其内容是有效指令。

## 自检范围

Python 标准库自检协议字段、版本、UTF-8/NFC/LF、唯一 ID、所有段落证据、offset/quote、引用完整性、标签覆盖，以及相对v2的变更边界。结构自检不代替独立语义审核；Nietzsche最终独立复核v3两题语义、旧版hash保留和新报告复算，PASS。
## 运行、评分与版本边界


主Codex新增工具说明（DEV-003，2026-11-04）：v1/v2数据作者为Bacon，v3两题文本由主Codex修订；主Codex实现评分，Nietzsche独立复核，完整回执见任务票。

仓库根目录运行 `uv run --locked vka-eval --dataset evals/chinese-smoke-v3/dataset.json --baseline --output /absolute/new-report.json`，同时生成候选排名与报告；输出独占创建，不覆盖。`baseline.json`为本次真实离线结果，profile=`char-bigram-cosine-v1`，属于字符二元组余弦相似度，不是embedding/BM25/reranker。

评测器也接受 `--run rankings.json` 代替`--baseline`。run输入必须是独立JSON对象（不是含run/report的完整报告）：`dataset_sha256`为题集原始字节SHA256，`profile_id`记录策略/模型版本，`stage`为candidate或reranked，`rankings`为每个query_id对应有序evidence_id数组。全部题目必须出现，空数组代表没有结果；拒绝未知ID、重复ID、缺题、错误span与不同题集hash。报告中的run可显式另存成rankings文件用于复算，不隐式读取其中指令。

| 指标 | 定义/分母 |
|---|---|
| Recall@K | 每道可回答题：topK命中gold数量 / gold总数，再对可回答题宏平均 |
| MRR@K | 可回答题topK首个gold的倒数排名，无命中记0；独立宏平均 |
| 无答案候选空列表率 | gold为空的题中检索排名为空的比例；仅是候选检索诊断，不代表最终回答拒答 |
| 无可回答或无无答案样本 | 相应指标为null，不假报1.0 |

当前工程检索预筛 `retrieval-prescreen-v2` 仅检查K=5时Recall>=0.90、MRR>=0.80；未生成答案，因此答案拒答、忠实度、生成引用准确率、实际模型耗时/RSS/费用均未测。无答案候选空列表率只记录排名器是否返回候选，不作为质量门；`model_approval`始终false，profile_id来自输入也不构成模型已执行的证明。

证据以本文件题集段落为评测单位，不是TXT导入器默认500字符切块。后续真实语料需要版本化chunk→gold span映射；本票没有把任意导入JSON直接接为正式RAG库。

gold在首次基线前经语义复核修订：q05/q10有明确否定答案，不能算无答案；新增q16/q17缺失的保修/电话信息；q13改成必须跨p2/p3取信息。不能因基线未达阈值修改gold。后续改变题集需新版本/目录与hash，旧基线保留。

## v3实际结果与限制

题集SHA256：`5d5dec6d1c9489eb9633785e419f86b4e8d059092f0212088f7790b099002e36`。2026-11-04主Codex实际生成baseline.json；Nietzsche独立复算全部排名与报告一致。

| 项目 | 结果 |
|---|---|
| 样本 | 3份合成文档、18段；15可回答、2无答案，共17题 |
| Recall@5 / MRR@5 | 0.9333333333333333 / 0.9 |
| 无答案空结果率 | 0/2 = 0；词法相似结果不证明答案存在 |
|旧engineering-prescreen-v1 / 模型批准 | FAIL / false |
| 真实embedding、reranker、INT8 | not_run |

旧v3 baseline 的 engineering-prescreen-v1 因无答案候选空列表率0/2而FAIL；Recall/MRR已达到当前retrieval-prescreen-v2门槛。重放仅判断检索排名，不测生成答案拒答；旧baseline文件与哈希保持不变。

v1、v2曾先后未通过两题的独立语义审核：问题预先提供旧版主张，导致单段即可完成回答。v3分别要求旧版独有年份/次数/备注和现行处置，任一单段均不充分；独立复验通过。v1/v2的dataset和baseline字节保留，只作历史审计；真实模型比较从v3起步，并另补代表性用户语料。

## 版本记录

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v3.0.0 | 2026-11-04 | 主Codex | 接受独立复验FAIL，改为旧版独有信息+现行处置；保留旧版数据与结果 |
| v3.0.1 | 2026-11-04 | 主Codex | 独立复验PASS；清理复制残留，补真实结果与未验证边界；dataset/baseline不变 |
| v3.0.2 | 2026-11-28 | Codex · gpt-6-luna | 按DEV-085将无答案空列表率限定为检索诊断，不作为答案拒答质量门；历史题集和排名结果不变 |
