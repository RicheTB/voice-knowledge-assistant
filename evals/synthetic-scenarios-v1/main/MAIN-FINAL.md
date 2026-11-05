# DEV016 主验证回执

版本v1.0.0；2026-11-05。主Codex / gpt-6-astra / session `01a0c21b-9bf6-70d3-9896-385321ddb39e`。

运行基线main `ab010d3ad68f9ddd9f65c1cfe1034d43213613a2` + 本票增量；最终实际输入59项SHA在run-03.inputs.json。Python3.11.16、PG17.11、现有固定BGE-M3 FP32；本机Unix socket、自建私有临时PG，正常停机清理。未调用真实供应商/站点，没有模型下载或业务库迁移。

|证据|实际结果|
|---|---|
|offline-03.txt|242 passed in 2.98s；22项新评测回归包含在内，不与前轮/独立计数相加|
|run-03.json/txt|exit0，64.747秒；真实Worker4.717秒，进程树采样峰值1759035392字节；采样值不是OS硬限制|
|真实召回|13有答案题每题相关来源top5全部覆盖；平均source Recall@5=1，MRR@5=1；19/19 gold逐字片段可在候选中找到|
|无答案|3/3均有5个相似候选；不能用候选非空作为可回答判断；真实拒答未评测|
|多轮诊断|q12查询用到previous_question，q13未用到；查询/上一轮原问/是否生效/限制均在每题行报告|
|SDK/持久层|16项工程契约检查；9次模拟transport调用，真实文本模型调用0；100/40 tokens是固定fixture值，不能用于成本投影|
|删除证据|先保存成功回答，再在下一次模型回调执行1次删除；2次fixture调用、精确evidence_changed；旧成功key拒绝重交付且无新增模型调用|
|语义反例|真实引用搭配“资料室在火星”的错误结论被接受，报告保留该观察；生成语义正确性无担保|

## 准确命令

```sh
.venv/bin/python -m pytest tests/test_scenario_smoke.py tests/test_grounded_chat.py tests/test_agent_runtime.py -q
PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py \
  --import-smoke-only --scenario-report evals/synthetic-scenarios-v1/main/run-03.json \
  --model-root models/bge-m3-5617a9f --assets evals/bge-m3-cpu-v1/assets.json
.venv/bin/ruff check scripts/scenario_smoke.py scripts/test_pg_queue.py tests/test_scenario_smoke.py
.venv/bin/ruff format --check scripts/scenario_smoke.py scripts/test_pg_queue.py tests/test_scenario_smoke.py
git diff --check
```

PG命令获准沙箱外执行，仅普通自有临时集群/本机模型。`--import-smoke-only`按显式参数跳过整个PG回归；本票不声称重跑DEV014的306PG或DEV015信号探针。所有报告文件路径必须新建，重跑时更换名字。

## 保留的失败与返工

- run-01：默认沙箱initdb exit1，未进入场景；历史脚本没有输出捕获的stderr，具体根因未知。run-02获准普通沙箱外运行通过。
- offline-01：命令误写不存在tests/test_chat_contracts.py，未执行测试；offline-02更正路径后234通过。
- Rawls独立F1：q13检索命中不能证明上一问进入查询；新增query_context诊断和q12/q13回归，产品指代规则本票未改。
- Rawls独立F2：原删除断言只检查失败，可能将无关故障计为通过；新增精确回调/调用数/错误码、已存结果重验和5个伪通过负例。run-02及独立原run-01保留，最终以run-03和独立修复后结果为准。

## 完成范围与接续

本票工程评测通过不等于完整MVP或模型选型通过；具体独立结论读reviewer/report.md，协调签收/发布读docs/tasks/DEV-016.md。完整MVP保留真实答案/拒答质量、自动问题驱动补采、DEV015交付异常动态签收和用户RPO/保留/验收缺口。下一开发优先项是q13这类指代扩展覆盖及证据不足处理的可验证方案；不能用这一小型合成题集调阈值伪造通用能力。

## 版本记录

|版本|日期|实际成员|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|主最终运行结果、F1/F2修复及未完成边界；原始证据另存不可变|
