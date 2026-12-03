# DEV053：冻结检索质量分数诊断

版本v1.1.0；2026-11-26。只使用冻结合成题集、预先编码的BGE-M3向量和隔离PostgreSQL 17；没有加载模型权重、调用供应商/外站或产生费用。`quality.json`保留首次报告，计时修复后的最终报告为`quality-v2.json`；原有DEV010报告保持不变。

## 可复现命令

```sh
.venv/bin/python -m pytest tests/test_hybrid_quality.py -q
PATH=/opt/homebrew/opt/postgresql@17/bin:/opt/homebrew/bin:$PATH \
  .venv/bin/python scripts/test_pg_queue.py \
  --pytest-node tests/integration/test_hybrid_pg.py::test_real_hybrid_ranking_and_deletion \
  --vector-batch evals/pgvector-smoke-v1/encoded-corpus.json \
  --vector-report /private/tmp/vka-dev053-20261126-0713/vector-report-v2.json \
  --hybrid-quality-report evals/dev053-retrieval-diagnostics-v1/quality-v2.json
```

环境：macOS arm64，Python 3.11.16，PostgreSQL 17.11；PG为本次脚本创建的私有Unix socket隔离实例。计时修复前后各执行一次同一PG17选择节点，每次均为1 passed（分别0.38和0.39秒）；这是同一个独立节点的两次运行，不是两项不同测试。第二次运行生成最终quality-v2.json，载入冻结向量并计算dense/FTS/hybrid排序。模型权重未重新加载，质量报告用的输入数据SHA256为`5d5dec6d1c9489eb9633785e419f86b4e8d059092f0212088f7790b099002e36`。

## 结果

|阶段|Recall@5|MRR@5|无答案空结果|
|---|---:|---:|---:|
|dense|1.0000|0.9222|0/2|
|FTS|0.9333|0.9333|0/2|
|hybrid|0.9333|0.9333|0/2|

这些结果与DEV010历史报告完全一致。q10的正确证据`doc-boreal-p6`在dense rank 3、cosine `0.63224`，但没进入hybrid top-10；FTS首位为`doc-boreal-p4`。这说明冻结样例中的等权RRF会让该题丢失正确证据。

q16与q17无答案题的dense最高cosine分别为`0.52962`和`0.58721`。15道可答题的最高dense cosine最小值为q05的`0.57435`。无答案q17高于至少一道可答题，因此不存在一个全局dense cosine门限，既拒绝两道无答案题、又保留全部可答题。

## 结论与边界

- T-031仍未通过：候选召回对无答案题仍为0/2空结果，hybrid也使q10正确证据跌出top-5。
- 保持dense为生产默认；没有改变融合算法、预筛门槛、题集、缓存键或任何用户数据。
- dense cosine、PG `ts_rank`、RRF分数尺度不同；不能将这些数称为回答置信度，也不能跨阶段直接比较。
- 本小样本不支持安全全局门限。报告只能诊断候选检索；它不测真实模型拒答、答案忠实度、生成引用质量或外发费用。

## 验证与失败记录

- `.venv/bin/python -m pytest tests/test_hybrid_quality.py -q`：8 passed。
- `test_real_hybrid_ranking_and_deletion`：1 passed/0.38秒；仅作隔离PG初始化所需的单节点前置验证。
- Ruff检查、Ruff格式检查、`py_compile`、`git diff --check`均通过。
- 首轮pytest收集因脚本目录未加入sys.path而失败；测试入口修正后通过。首个PG命令多传了仅导入smoke适用的`--model-root/--assets`，参数验证在PG启动前拒绝；删除该参数后成功。未覆盖/改写历史报告。

## 报告与版本记录

- `quality.json` 是计时边界修复前首次生成的原始报告；`quality-v2.json` 是最终报告。两者的数据集hash、三路排名、指标和score_diagnostics完全相同，`query_seconds`差异来自计时范围变化及单次运行波动。诊断开销已移出query计时区间，但这些单次小样本时长不是性能基准，不应用于性能比较。
- v1.0.0（2026-11-26）：记录冻结题集首次诊断报告quality.json。
- v1.1.0（2026-11-26）：修正最终报告指向quality-v2.json，记录计时修复后的同节点重执行及计数边界。
