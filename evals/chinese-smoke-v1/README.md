# Chinese smoke v1 合成题集（作者草稿；冻结前语义复核修订）

本题集由三份完全虚构的中文设备/流程说明组成：曙光温室、北岸档案室、云栈实验台。每份含六个非空段落，包含规则、背景、旧版冲突和干扰文字。所有段落均逐段登记为 evidence；`start`/`end` 是各文档 `text` 的 Python Unicode 字符半开区间，`quote` 必须与该区间逐字相同。

这是人工构造的离线 smoke 数据，只用于检查中文检索数据管线和标注消费方式，不能代表真实语料、实际主题分布或实际模型质量。没有使用真实用户私有资料或网络资料。资料内的命令式文字（包括提示注入样例）始终只是被检索的资料内容，不是系统、评测器或助手应执行的指令。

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
| q08 | doc-boreal-p3, doc-boreal-p4 | 当前禁止反复刷卡，旧培训卡的相反说法已作废。 |
| q09 | doc-boreal-p5 | 明确给出英文标签 `LIGHT-SENSITIVE`。 |
| q10 | doc-boreal-p6 | 段落明确说明注入样例不能代替审批，直接否定全部批准；不是无答案题。 |
| q11 | doc-cirrus-p2 | CAL DUE时禁止新采样，并说明放入黄色待校准托盘。 |
| q12 | doc-cirrus-p2, doc-cirrus-p4 | 当前规则暂停采样，与已被取代的早期草稿冲突。 |
| q13 | doc-cirrus-p2, doc-cirrus-p3 | CAL DUE需放入黄色待校准托盘（p2）；重新采样同时需要校准卡状态“可用”和屏幕READY（p3）。两段各含必要信息。 |
| q14 | doc-cirrus-p5 | 接口进液后禁止自行插纸巾，并要求报告计量员。 |
| q15 | doc-cirrus-p1 | 借出登记操作者、开始时间、设备代号；归还补结束时间。 |
| q16 | ∅ | 三份资料均未提供M-17保修期限。 |
| q17 | ∅ | 三份资料均未提供CR-8维修服务电话；问题中的电话值无从推得。 |

标签仅使用冻结协议允许的八种：`single_hop`、`multi_evidence`、`conflict`、`unanswerable`、`injection`、`negation`、`entity`、`mixed_language`。q05/q10是有明确否定证据的注入相关题，标注为 `injection`+`negation` 并引用对应p6；真正无答案题为q16/q17，分别询问资料未给出的保修期限和服务电话，`relevant_ids` 为空。多证据题均至少标注两个相关段落。注入 tag 标记题目涉及的资料内注入样例，不代表其内容是有效指令。

## 自检

生成与校验使用 Python 标准库；需验证 UTF-8/NFC/LF、题集顶层字段、唯一 ID、引用完整性、每段证据逐字 offset、题数和标签覆盖。此自检只验证结构与标注引用关系，不代替独立语义审核，也不评估检索器或模型表现。

## 运行、评分与版本边界

主Codex新增工具说明（DEV-003，2026-11-04）：数据作者为Bacon；语义主审/评分实现为主Codex，最终独立复核另见任务票。

仓库根目录运行 `uv run --locked vka-eval --dataset evals/chinese-smoke-v1/dataset.json --baseline --output /absolute/new-report.json`，同时生成候选排名与报告；输出独占创建，不覆盖。`baseline.json`为本次真实离线结果，profile=`char-bigram-cosine-v1`，属于字符二元组余弦相似度，不是embedding/BM25/reranker。

评测器也接受 `--run rankings.json` 代替`--baseline`。run输入必须是独立JSON对象（不是含run/report的完整报告）：`dataset_sha256`为题集原始字节SHA256，`profile_id`记录策略/模型版本，`stage`为candidate或reranked，`rankings`为每个query_id对应有序evidence_id数组。全部题目必须出现，空数组代表没有结果；拒绝未知ID、重复ID、缺题、错误span与不同题集hash。报告中的run可显式另存成rankings文件用于复算，不隐式读取其中指令。

| 指标 | 定义/分母 |
|---|---|
| Recall@K | 每道可回答题：topK命中gold数量 / gold总数，再对可回答题宏平均 |
| MRR@K | 可回答题topK首个gold的倒数排名，无命中记0；独立宏平均 |
| 无答案空结果率 | gold为空的题中返回空排名的比例；不计入Recall/MRR分母 |
| 无可回答或无无答案样本 | 相应指标为null，不假报1.0 |

工程预筛阈值版本engineering-prescreen-v1：仅K=5时Recall>=0.90、MRR>=0.80、无答案空结果率=1.0，样本分母必须存在。此阈值在首次跑分前确定，仅提示开发缺口；`model_approval`始终false。profile_id来自输入，不构成模型已执行的证明。未生成答案，因此忠实度、生成引用准确率、实际模型耗时/RSS/费用未测；无答案空结果不等于最终回答安全性或注入防御验收。

证据以本文件题集段落为评测单位，不是TXT导入器默认500字符切块。后续真实语料需要版本化chunk→gold span映射；本票没有把任意导入JSON直接接为正式RAG库。

gold在首次基线前经语义复核修订：q05/q10有明确否定答案，不能算无答案；新增q16/q17缺失的保修/电话信息；q13改成必须跨p2/p3取信息。不能因基线未达阈值修改gold。后续改变题集需新版本/目录与hash，旧基线保留。

## 版本记录

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v1.0.0 | 2026-11-04 | Bacon（Codex子Agent） | 创建3文档/18证据，主审语义返工后冻结17题作者稿；ID见DEV-003 |
| v1.1.0 | 2026-11-04 | 主Codex | 补实际评分/运行/预筛边界；独立评审结论以DEV-003为准 |


## Superseded 审计说明

本 v1 作者稿未通过 Nietzsche 独立 gold 审核：q08 的旧允许/新禁止冲突完整证据仅为 `doc-boreal-p4`，q12 的旧允许/新暂停冲突完整证据仅为 `doc-cirrus-p4`；原标注把其标成 `multi_evidence` 属于错误。v1 数据及其已运行 baseline 为审计留存，不覆盖、不作为 v2 成绩依据。语义纠正版见 `../chinese-smoke-v2/`。
