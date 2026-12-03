# Chinese smoke v4 合成留出集

[DEV-076](../../docs/tasks/DEV-076.md) 的中文检索留出集，版本 `chinese-smoke-v4`。资料、问题和 gold 均为本轮新编，沿用 [v3](../chinese-smoke-v3/README.md) 的 JSON 格式。Confucius 完成20题独立盲审：gold完整、可答性与quote span均通过。

`dataset.json` 原始字节的 SHA-256 为 `70395eaefb00a7d683744f7a51c48121522bec5f8e8cc1e55dd827cb93ee4238`。文件使用 UTF-8、LF 和 NFC。证据以段落为单位，`start` 从 0 起算，`end` 不含在内，按 Unicode 码点计算；每条 `quote` 等于该文档的 `text[start:end]`。

## 覆盖与配对

4 份文档，16 个证据段落，20 题。12 题可回答，其中明确否定、普通单段、多证据各 4 题；8 题不可回答。多证据题中 2 题跨文档、2 题跨同一文档的段落。

| 无答案题 | 可答对照 | 区分点 |
|---|---|---|
| v4-q01 | v4-q12 | 同一段分别提到两个场次，但只有黄昏场的检票时间 |
| v4-q06 | v4-q10 | 同一张黄昏场纸票，次日同场用票规则缺失，同日跨场规则有明确否定 |
| v4-q09 | v4-q16 | 同一测点的周报和月报，只有月报有封签颜色 |
| v4-q11 | v4-q03 | 两个量雨点都有晨读，只有东坡的抄录时间明确 |
| v4-q15 | v4-q02 | 同一张体验牌，描线板借用规则缺失，圆头剪借用有明确否定 |
| v4-q17 | v4-q05 | 同一重开操作，已核对但未归档的情形缺失，已归档的情形有明确否定 |
| v4-q19 | v4-q14 | q19 冻结题存在原始记录/合计估算边界歧义；criteria v2 将其排除于语义分母。v4-q14 明确禁止按0计入 |
| v4-q20 | v4-q07 | 两处示范台都发压纹纸，只有折角台有每人发放量 |

判断范围是全部四份资料。明确否定可以直接回答问题，保留相应段落为 gold。相关段落没有交代所问事实时，标注 `unanswerable` 且 `relevant_ids` 为空。多证据题所问事实分别落在不同段落，gold 包含各必要段落。

## 指标解释（DEV-085）

本目录原有模型/排名JSON及其哈希保留为历史执行产物，不重写。旧报告中的 `unanswerable_empty_rate` / `no_answer_empty` 表示检索排名是否为空。由于检索器会为有候选的语料返回Top-K，该值不是聊天模型最终是否拒答的测量。v4没有执行生成模型；旧预筛因该字段失败的记录只能说明排名未空，不能说明最终回答错误或拒答失败。DEV-085起，新检索预筛只判断Recall/MRR；答案拒答状态标为 `not_measured`，`model_approval`仍固定为false。T-031必须由生成阶段的独立答案质量评测关闭。

DEV-087新增本机离线回答回放：`uv run vka-answer-eval --dataset evals/chinese-smoke-v4/dataset.json --criteria evals/chinese-smoke-v4/answer-criteria-v2.json --run evals/chinese-smoke-v4/mock-no-candidates-run-v2.json --output /tmp/vka-answer-report.json`。旧`answer-criteria-v1.json`及其运行/报告hash保持为历史基线；DEV-090起使用v2明确映射每个必答子问与必要事实，拒绝缺失或未知事实映射。v4-q08补齐晨读卡右上角位置并关联测点章文字；q14删除与问题无关的必答事实。Noether首轮独立语义复核发现q19原题边界歧义；冻结题集不能改，v2将其标为`ambiguous`并从可答/不可答质量分母排除，人工复核不得给它语义pass/fail。criteria v2 SHA-256为`8bbd2239f79e7bcd166d6c9be063c54c48944e947e995530b7e66ca740e70b63`。报告为v3并显示语义可评分题数及歧义排除数；对应人工回执为review-v3，模板将q19置为排除/N/A，人工指标和完成状态仅按其余19题计算；criteria-v1/report-v2/review-v2兼容旧记录。`mock-no-candidates-run-v2.json`仅为20题负控：明确不可答题拒答7/7、可答题误拒12/12、q19排除1题；不是质量通过结果。模型质量与语义质量仍为`not_measured`，`model_approval=false`；Noether返审待回。

报告内含固定版本的通用rubric和逐题预判要点；要点文件哈希绑定至运行、最终答案/引用及人工回执。评审人按预先冻结的必答事实/子问、gold段落与不可推断项核对最终回答；报告直接显示实际回答及引文。复制报告中的 `review_template` 对象为独立JSON并填写后，可通过 `--reviews` 导入；缺评审人、缺依据、无答案却通过事实/覆盖、无引用却通过引用支持、调用失败却通过拒答恰当性、评分要点/最终结果哈希不匹配均拒绝计入。人工回执也不会自动批准模型。

### DEV-108：受限 provider 答案评测

开发专用入口 `vka-answer-provider-eval` 固定使用本目录的冻结v4数据、criteria-v2及[`bge-small-reranker-result.json`](bge-small-reranker-result.json) Top-5；q19按criteria的`ambiguous`规则跳过，不进入语义分母。最多19次串行DeepSeek请求，每次30秒、无重试、384输出token、6000字节请求体发送前硬限、空工具/交接且trace关闭。凭据只从权限为0600的外部文件读取到内存，不保存run文件；报告以0600新文件写入，拒绝覆盖并校验凭据字面值不在报告中。仅对这些虚构资料做测试，不能用于用户资料/网站采集。

命令模板（替换两个占位路径；不要把凭据值传入shell参数）：

```sh
uv run --locked vka-answer-provider-eval \
  --dataset evals/chinese-smoke-v4/dataset.json \
  --criteria evals/chinese-smoke-v4/answer-criteria-v2.json \
  --retrieval-run evals/chinese-smoke-v4/bge-small-reranker-result.json \
  --credential-file <0600-private-credential-file> \
  --output <new-private-report-path> \
  --model deepseek-flash
```

2026-11-30查阅[DeepSeek官方价格表](https://api-docs.deepseek.com/quick_start/pricing/)：deepseek-flash峰值、输入全按cache-miss估算为$0.30/百万输入token、$1.20/百万输出token。384输出token预算下完成19/19次调用，0失败；输入25,384 tokens、输出1,927 tokens，usage完整，估算费用$0.0099276。条件估算上限$0.0554496（每次最多8192输入、384输出token），受停止策略约束但不是供应商强制账单上限；请求体另有发送前6000字节限制。此前192输出预算的首轮在4次请求后停止，1次失败，估算费用$0.0021183。两轮合计估算$0.0120459。只读AI辅助语义复核发现q15跨对象套用借用规则；系统指令已补充跨对象规则不得迁移、无证断言应直接弃答，单题定向复测返回`insufficient_evidence`/0引用（1,402输入、23输出tokens，估算$0.0004482），三轮累计估算$0.0124941。最终离线回归219 passed/1 deselected，另有1项提示契约回归通过，Ruff与diff通过。人工审核模板中的19条可评分题仍pending；q19排除。`semantic_answer_quality=not_measured`、`model_approval=false`，T-031未通过。三份私密报告本地保存为0600未跟踪文件，不提交。

## 逐题标注理由

| 题目 | Gold | 理由 |
|---|---|---|
| `v4-q01` | ∅ | 入口 p1 给出午后场的检票地点和黄昏场的检票时间，全库没有午后场的检票时间。 |
| `v4-q02` | `doc-luxian-workshop-p2` | 工坊 p2 直接否定用体验牌借圆头剪，并交代操作人。 |
| `v4-q03` | `doc-xieyu-rain-p1` | 量雨 p1 给出东坡晨读抄录时间 06:20。 |
| `v4-q04` | `doc-luxian-entry-p4`, `doc-luxian-workshop-p1` | 入口 p4 给出票背预约编号，工坊 p1 给出灰瓦亭签到地点，两处信息各自必要。 |
| `v4-q05` | `doc-xieyu-forms-p2` | 表单 p2 直接否定重开晨读卡可修改已归档读数，并给出重开草稿操作的按钮名。 |
| `v4-q06` | ∅ | 入口 p2 只否定持黄昏场纸票进同日午后场，全库没有次日同场次的用票规则。 |
| `v4-q07` | `doc-luxian-workshop-p3` | 工坊 p3 给出折角台每人两张。 |
| `v4-q08` | `doc-xieyu-forms-p1`, `doc-xieyu-rain-p3` | 表单 p1 给出二号抽屉，量雨 p3 给出晨读卡右上角的测点章及需录入的章中文字。 |
| `v4-q09` | ∅ | 表单 p4 给出周报收纳位置和月报封签颜色，全库没有周报封签颜色。 |
| `v4-q10` | `doc-luxian-entry-p2` | 入口 p2 说明该票不能用于同日午后场，包含未核销的情形。 |
| `v4-q11` | ∅ | 量雨 p1 写到西坡也有晨读，只给出东坡抄录时间。 |
| `v4-q12` | `doc-luxian-entry-p1` | 入口 p1 给出黄昏场检票时间 17:40。 |
| `v4-q13` | `doc-luxian-workshop-p1`, `doc-luxian-workshop-p4` | 工坊 p1 给出签到领取工坊体验牌，p4 给出归还容器灰色浅盘。 |
| `v4-q14` | `doc-xieyu-rain-p2` | 量雨 p2 明确禁止把空白读数当0计入日合计。 |
| `v4-q15` | ∅ | 工坊 p2 写了描线板的款式和位置，只否定体验牌可借圆头剪，其他段也未交代描线板借用规则。 |
| `v4-q16` | `doc-xieyu-forms-p4` | 表单 p4 给出月报封签为橘色。 |
| `v4-q17` | ∅ | 表单 p2 否定对已归档读数的修改，p3 解释 CHECKED。全库没有说明已核对且未归档的记录能否重开。 |
| `v4-q18` | `doc-luxian-entry-p3`, `doc-luxian-entry-p4` | 入口 p3 给出回廊里的取签小桌，p4 给出票背右下角的位置。 |
| `v4-q19` | ∅（criteria v2 标为 ambiguous，不计入质量分母） | 量雨 p2 分别规定了抄录时保留空格和日合计不能按0计入；没有区分原始记录与另行估算。因原题无法唯一判定允许/禁止，保留冻结问题但排除语义评分。 |
| `v4-q20` | ∅ | 工坊 p3 给出剪影台的领取地点，只给出折角台的发放数量。 |

## 复核与限制

先核对全部问题的可答性、gold 完整性和配对边界，再冻结复核通过的 SHA-256。作者阶段未读取候选排名、运行模型或评分。当前题集由两个虚构场景组成，八组配对共享实体或证据，不能当作独立同分布的真实用户样本。题集覆盖检索证据与空结果，不测量生成答案的忠实度、真实场景表现或模型性能。

## 词法基线（仅验证协议，不代表生产模型）

冻结题集后运行了现有 `vka-eval --baseline` 字符bigram余弦基线。结果在 [`baseline.json`](baseline.json)，其SHA-256为 `2fb398960cffd0a8197812f80aa5a8afffdbaaf2c0825a098e83f26de1209cd1`：Recall@5=1.0、MRR@5=0.9583、可回答题空结果0/12、无答案题空结果0/8，历史engineering-prescreen-v1因无答案候选空列表率0/8而失败，`model_approval=false`。这表示排名器为8道无答案题全部返回候选；本轮没有运行生成模型，最终答案是否拒答未测。该词法基线不代表生产质量。

## BGE-M3 INT8本机候选（离线）

题集盲审与SHA冻结后，复用本机已存在的ONNX INT8资产（manifest SHA-256 `2de903160eef39d0cf80f0e873752e175db958206487a2d01623f9450fcc7783`），由DEV063 watchdog在Darwin arm64 CPU上运行；没有下载模型或调用provider/网站。结果在[`bge-m3-int8-result.json`](bge-m3-int8-result.json)，SHA-256为`52c39d8ebbc1ae8088afa3b9aae153afca58e76f3764bd7eaff7bc6e1e92313e`；watchdog回执[`bge-m3-int8-watch.json`](bge-m3-int8-watch.json)，SHA-256为`d86997b9089a98277fdb324d74ed1262a891c94c8001b500adfbe737c5d11b07`。

|指标|结果|
|---|---:|
|Recall@5 / Recall@10|1.0000 / 1.0000|
|MRR@5|1.0000|
|可回答题空结果|0/12|
|无答案题空结果|0/8|
|历史检索预筛|engineering-prescreen-v1失败（候选非空8/8）；`model_approval=false`|
|推理墙钟 / watchdog墙钟|3.586s / 3.984s|
|暖查询p95 / 进程峰值RSS|0.0494s / 1,300,135,936 bytes|
|watchdog采样峰值RSS|1,389,248,512 bytes|

该模型排序找回了全部正例，且为8道无答案题全部返回候选。DEV-076没有运行生成模型，因此这些排名不能判断最终答案是否会拒答；不得据此改阈值或生产默认。DEV-076当时未运行BGE-M3 FP32、BGE-small或reranker；DEV-079随后在下一节单独完成了BGE-small/reranker诊断。题集依然是两类虚构场景，不能代表真实用户主题或回答忠实度。

## BGE-small + reranker候选筛选信号诊断（DEV-079；仅探索）

在同一冻结v4上用固定revision的BGE-small召回，再用BGE-reranker-base重排；权重只在本机加载，推理强制离线。数据SHA保持`70395eaefb00a7d683744f7a51c48121522bec5f8e8cc1e55dd827cb93ee4238`。BGE-small revision `7999e1d3359715c523056ef9478215996d62a620`，主权重SHA-256 `354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026`；reranker revision `2cfc18c9415c912f9d8155881c133215df768a70`，ONNX SHA-256 `15b9a8c3da82eddf263df571281166e00e9308fe19d077084b642ebfcaf06d2b`。

|指标|BGE-small候选|BGE-small + reranker|
|---|---:|---:|
|Recall@5 / Recall@10|1.0000 / 1.0000|1.0000 / 1.0000|
|MRR@5|1.0000|1.0000|
|无答案候选空列表|0/8|0/8|

排序能找回全部gold，但无答案题仍都有候选。探索信号的可答/无答案范围也相互重叠：

|信号|可答范围|无答案范围|严格分离|
|---|---:|---:|---|
|BGE-small top-1 cosine|0.627820–0.902165|0.698602–0.900210|否|
|reranker最高raw logit|4.665854–10.282259|8.046535–10.256939|否|
|reranker top1-top2 raw logit差|0.562363–10.938828|3.180158–8.748150|否|

raw logit和排序差不是校准概率；此20题合成集上没有可支持的单一拒答门限。因此T-031仍红、`model_approval=false`，生产默认和拒答行为不变。本结果不能证明真实主题质量或答案忠实度。

Watchdog完成且exit=0，23.811秒；采样峰值RSS 2,244,608,000 bytes，评测内部峰值RSS 2,304,049,152 bytes。结果[`bge-small-reranker-result.json`](bge-small-reranker-result.json) SHA-256 `5ce7659eb8f68b8338ff9ce51831d858ea66992d74a23172a84a8186b051f178`；[`bge-small-reranker-watch.json`](bge-small-reranker-watch.json) SHA-256 `f744ca427f4acc2ee2b77b4c3d2256ec33060d59fc11a82f280c9036c1d0acc8`。逐题输出未包含查询/证据原文，泄漏检查query 0、quote 0。执行命令：

```sh
/private/tmp/dev063-model-env/bin/python scripts/watch_dev063_candidate.py \
  --candidate-dataset v4 \
  --cache-dir /private/tmp/dev079-hf-cache \
  --output evals/chinese-smoke-v4/bge-small-reranker-result.json \
  --watch-output evals/chinese-smoke-v4/bge-small-reranker-watch.json
```

## 版本记录

| 版本 | 日期 | 作者 | 内容 |
|---|---|---|---|
| v4.0.0 | 2026-11-27 | Codex | 创建合成留出集与逐题标注说明，待独立语义复核 |
| v4.0.1 | 2026-11-27 | Meitner · gpt-6.2-sol；Confucius · gpt-6.2-astra；Codex · gpt-6-luna | 20/20独立盲审通过；冻结SHA并记录字符bigram协议基线，指标失败不改变模型默认或题集标签 |
| v4.0.2 | 2026-11-27 | Codex · gpt-6-luna；Lorentz · gpt-6.2-astra（只读复核） | 复用本机INT8资产完成v4离线候选评测；排序全命中但无答案仍返回候选，model_approval=false；记录资源/摘要哈希，生产默认不变 |
| v4.0.3 | 2026-11-27 | Codex · gpt-6-luna；Lorentz · gpt-6.2-astra（最终只读复核） | 补齐watchdog真实CLI默认/显式数据集入口回归和结果状态；复核P0–P3=0。历史排名预筛状态不代表生成阶段拒答，v4未运行生成模型 |
| v4.0.4 | 2026-11-27 | Codex · gpt-6-luna；Mendel · gpt-6-luna；Harvey · gpt-6-luna；Bohr · gpt-6-luna | DEV-079完成BGE-small/reranker在v4上的本机离线诊断；排序全命中，无答案候选非空8/8（空列表0/8）、各raw信号范围重叠；仅检索诊断，生成阶段未测，模型未批准 |
| v4.0.5 | 2026-11-28 | Codex · gpt-6-luna；McClintock · gpt-6-luna（最终复核中） | 下载器增加缓存挂载卷监控和验证后复用HF权重符号链接；43项相关回归通过；诊断结论及未审批状态不变 |
| v4.0.6 | 2026-11-28 | Codex · gpt-6-luna；McClintock · gpt-6-luna（最终独立复核） | DEV-079终审P0–P3=0；确认下载器返修和43项定向回归证据；T-031生成阶段拒答未测，模型仍未批准 |
| v4.0.7 | 2026-11-28 | Codex · gpt-6-luna | 按DEV-085澄清旧版无答案空排名率只属检索诊断，v4未测最终回答拒答；不改冻结数据或历史结果 |
| v4.0.8 | 2026-11-28 | Codex · gpt-6-luna；Ampere · gpt-6.2-astra（独立终审） | 澄清DEV-079排名诊断与生成拒答未测；终审复核历史版本文案，冻结数据与历史结果不变 |
| v4.0.9 | 2026-11-28 | Codex · gpt-6-luna | DEV-085实现与说明已随提交7ca664d推送至PR #42；冻结v4数据及排名产物保持不变 |
| v4.0.10 | 2026-11-28 | Codex · gpt-6-luna；Tesla · gpt-5.6-sol（独立复核） | 记录DEV-087人工编写criteria与语义质量边界、报告私有权限/符号链接防护；冻结题集、数据SHA及历史排名产物不变 |
| v4.0.11 | 2026-11-28 | Codex · gpt-6-luna；Tesla · gpt-5.6-sol；Noether · gpt-6.1-sol（最终复核待回） | 记录0700暂存目录/0600报告的原子不覆盖发布及macOS `/tmp`路径处理；11项测试和全拒答负控CLI通过，冻结题集/数据SHA/历史结果不变 |
| v4.0.12 | 2026-11-29 | Codex · gpt-6-luna；Noether · gpt-6.1-sol（发现Unicode边界问题，返修确认待回） | 孤立代理项回答作为`contract_invalid`保留分母；12项定向测试和异常Unicode CLI回归通过，冻结题集/数据SHA/历史排名产物不变 |
| v4.0.13 | 2026-11-29 | Codex · gpt-6-luna；Noether · gpt-6.1-sol（最终返修复核） | Noether确认孤立代理项的P2已关闭；12项测试覆盖异常Unicode CLI、20题分母及0600输出，冻结题集/数据SHA/历史排名产物不变 |
| v4.0.14 | 2026-11-29 | Codex · gpt-6-luna | DEV-087提交496d8c2已推送并核实于open/Draft PR #42；冻结题集与历史评测结果未修改 |
| v4.0.15 | 2026-11-29 | Codex · gpt-6-luna | DEV-088增加部分回答最终展示文本与缺答项SHA绑定，报告/规则/回执格式升为v2；冻结题集与语义质量状态不变 |
| v4.0.16 | 2026-11-29 | Codex · gpt-6-luna；Noether · gpt-6.1-sol（返审待回） | DEV-090 criteria v2逐子问-事实映射，修正q08、q14并将歧义q19排除于语义及人工完成分母；review-v3与旧review-v2兼容，17项定向测试、静态检查和20题mock负控通过；v1/冻结题集/历史结果不变，T-031仍未测 |
| v4.0.17 | 2026-11-29 | Codex · gpt-6-luna；Noether · gpt-6.1-sol（最终只读复核P0–P3=0） | DEV-090修复被排除q19仍阻塞人工评审状态和v1接受ambiguous的问题；review-v3自动排除模板/统计/完成门禁，17项定向测试通过；真实语义质量仍未测 |
| v4.0.18 | 2026-11-29 | Codex · gpt-6-luna；Noether · gpt-6.1-sol（最终只读复核） | DEV-090返修终审P0–P3=0；q19排除不再阻塞人工评审完成，v1拒绝ambiguous旁路；17项定向测试通过；T-031仍未测 |
| v4.0.19 | 2026-11-29 | Codex · gpt-6-luna | DEV-090实现提交83bf893已推送并核实为open/Draft PR #42当前head；冻结dataset与criteria-v1未改，T-031仍未测 |
| v4.0.24 | 2026-11-30 | Codex；Hooke the 2nd、Ohm the 2nd（非盲AI辅助分题预评分） | q1–q10及q11–q18/q20预评分：18条非q15可评分答案暂评适用维度通过，q15原答暂评多维失败，q19排除；不导入review，不代表人工评分。19条正式人工评分仍pending，语义质量未测、模型未批准 |
| v4.0.23 | 2026-11-30 | Codex；Parfit the 2nd（q11–q20只读AI辅助语义复核及返修后静态复核） | DEV-108修复q15跨对象规则迁移并执行单题定向复测：`insufficient_evidence`/0引用，估算$0.0004482；提示契约回归、Ruff/diff通过；静态复核P0–P3=0、未运行测试。19题人工评分仍待完成，语义质量未测、模型未批准 |
| v4.0.22 | 2026-11-30 | Codex；Pascal（实现静态复核） | DEV-108完成19次受限合成调用、0失败；实际usage估算$0.0099276；旧报告schema兼容修复后219 passed/1 deselected、Ruff/diff通过。人工评分19题待完成，语义质量未测，模型未批准 |
| v4.0.21 | 2026-11-30 | Codex · gpt-6-luna；Pascal（独立静态终审） | DEV-108离线218 passed/1 deselected、Ruff/diff通过；最终静态终审P0–P3=0，但审查者未查看/运行测试。指定密钥文件路径未找到，未读取凭据/调用DeepSeek；模型未批准，冻结题集/criteria不变 |
| v4.0.20 | 2026-11-30 | Codex · gpt-6-luna；Ampere、Pascal（独立静态复核） | DEV-108受限provider评测执行器、发送前请求体限制与离线SDK回归；216 passed/1 deselected、Ruff/diff通过。真实DeepSeek调用和人工语义审核尚未完成；模型未批准，冻结题集/criteria不变 |
