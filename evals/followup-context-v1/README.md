# DEV017 中文追问修复证据

版本v1.0.0，2026-11-05；已独立签收，任务真源[DEV017](../../docs/tasks/DEV-017.md)。产品0.15.1增加中文短指代覆盖，没有schema或供应商/依赖变更。原DEV016 corpus/cases与历史结果不改写，本目录只保存修复后的验证。

|验证|实际结果/范围|
|---|---|
|主离线|85 passed；含16个新的规则用例，原q12/q13现都预期使用前文；main/offline-01.txt|
|主PG|313 passed、4 skipped（专用Redis未启动）；新增7项已实际执行，不将skip计通过；main/pg-and-scenario-01.txt|
|真实本地BGE|同一8来源16题；q13由旧报告false变为true，q12仍true；13有答案题source Recall@5/MRR@5=1，3unknown仍有候选；main/scenario-01.json|
|对话工程|既有16项PG/真实SDK MockTransport检查通过，无真实文本API调用；语义质量未验收|
|包|离线构建0.15.1、源与wheel逐字一致，`python -I -S`直接从wheel导入规则通过；不是完整应用栈安装验收；main/build-01.txt、wheel-01.txt|

主场景墙钟64.307秒（不含此前PG回归82.53秒）；Worker4.883秒、采样进程树峰值1748189184字节。小型合成集的单机数据不是生产性能承诺。主运行的71项源码/固定输入身份在main/inputs-01.json；最终协作/独立结论另见任务票及reviewer/。

Goodall独立38离线、7真实PG测试通过，310项在子集中未选中、0跳过；已核验主真实BGE与71输入身份及857份旧证据不变。独立报告/命令/source-manifest在[reviewer/](reviewer/report.md)；本目录ARTIFACTS.json索引冻结主/独立产物。主与独立集合重叠不可累加，独立未重复BGE推理或wheel构建。实现锚点656fa5101319b8476d651443c33c53adf951176e。

## 复现

```sh
.venv/bin/python -m pytest tests/test_followup_query.py tests/test_grounded_chat.py tests/test_scenario_smoke.py tests/test_chat_independent_core.py -q
PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py \
  --scenario-report /private/tmp/new-followup-report.json \
  --model-root models/bge-m3-5617a9f --assets evals/bge-m3-cpu-v1/assets.json
```

以上PG命令运行全量集成测试、正常重启持久性和真实BGE场景，使用自有临时PG并正常清理；本次获准沙箱外执行。只复现新增PG回归可加环境 `PYTEST_ADDOPTS='-k followup_context'`（报告会明确deselected；不会执行BGE，除非同时传scenario参数）。需要已有PG17/pgvector/本地固定模型，不自动安装或下载，报告必须使用新路径。

## 真实边界

规则只取已按owner/topic/conversation与有效revision/snapshot筛选的最近用户问题。集成用例验证跨scope不借前文、无前文成功查询、有效本地前文正向命中、失败轮次排除、忘记/纠错/来源删除保留审计历史但不复用失效前文；model.question保持原问题。PG测试向量与文本响应为合成，单独BGE场景使用真实编码。

48字符/160字符/256字符限制不变。有限词法启发式仍可能误判同会话话题切换，不能理解所有指代；无答案判断、语义答案正确性/冲突推理/注入抵抗仍未评测。引用与语义正确性的区别不因本票改变。DEV015草稿、真实质量、自动补采与用户最终验收保持未完成。

## 版本记录

|版本|日期|实际成员|内容|
|---|---|---|---|
|v0.1.0|2026-11-05|Codex|主验证结果、准确命令和证据/语义边界；独立签收待回执|
|v1.0.0|2026-11-05|Codex|独立38离线/7PG签收、源/旧证据审计、最终归档入口与未覆盖边界|
