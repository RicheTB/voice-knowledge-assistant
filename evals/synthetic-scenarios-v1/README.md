# 中文合成主题分层评测

版本v1.0.0（2026-11-05）；已完成独立工程签收，结果以[DEV016](../../docs/tasks/DEV-016.md)为准。虚构8来源16题，语料与标签在实际模型运行前冻结，设计与来源题号矩阵见[DATASET.md](DATASET.md)。

最终主run-03与独立run-02：13有答案题source Recall@5/MRR@5=1，19/19 gold片段可定位；3无答案题均有候选。16项对话契约通过，真实供应商调用0。主242定向离线、独立22新回归/9840评分组合/288删除谓词组合通过；集合重叠不相加。独立发现并修正两处评测证据缺口，详见[主回执](main/MAIN-FINAL.md)和[独立报告](reviewer/report.md)。

|层|实际执行|能验证的范围|
|---|---|---|
|导入/检索|自有临时PG17、真实BGE-M3 FP32、Worker、重启、dense top5|中文合成资料的来源召回、原文引用覆盖与耗时|
|对话核心|实际Agents SDK + MockTransport + PG + 默认真实SearchService|历史/显式记忆范围、更正/忘记、幂等、错误引用拒绝、删除时晚到结果拦截|
|语义生成|无真实文本模型调用|未评测答案准确率、无答案拒答、时效/冲突推理或注入抵抗|

MockTransport从实际prompt摘录第一条证据，不读取gold或按题号给答案。`insufficient`是固定输出契约反例，不代表模型能判定信息不足。`semantic_mismatch`故意给真实引用配错误断言；若系统接受，报告如实保留，不能把引用合法当作答案语义正确。unknown只报告候选数，不能靠调相似度阈值把历史无答案门禁改为通过。缓存关闭，未重测HTTP/UI/费用账本；没有自动补采、网站访问、API支出或费用投影。

在仓库根目录运行（已有PG17、pgvector及固定本地权重，不自动安装/下载）：

```sh
.venv/bin/python -m pytest tests/test_scenario_smoke.py tests/test_grounded_chat.py tests/test_agent_runtime.py -q
PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py \
  --import-smoke-only --scenario-report /private/tmp/new-scenario-report.json \
  --model-root models/bge-m3-5617a9f --assets evals/bge-m3-cpu-v1/assets.json
```

报告路径必须不存在；失败原件不覆盖。脚本创建0700私有目录和Unix socket，正常结束停机清理；不会使用用户数据库。`--import-smoke-only`明确跳过全量PG回归，只跑这套场景。报告status=passed仅指工程契约通过；model_approval/retrieval_quality_approved仍false。

## 原始证据

`main/run-01.*`为默认沙箱initdb失败，未进入模型/场景；具体initdb stderr未被历史脚本输出，因此只记录exit1，不猜根因。`main/run-02.*`和`reviewer/run-01.*`是返工前正常自建集群结果，保留不覆盖。最终改进报告在`main/run-03.*`和`reviewer/run-02.*`，各自输入manifest明确源码身份。`main/offline-01.txt`保留首次测试路径错误，后续结果亦保留。主准确命令见`main/commands.json`；独立每条命令在相邻`*-command.json`。`ARTIFACTS.json`索引main/reviewer全部冻结证据，独立另有自己的签收manifest。

q12有效采用上一问，q13未触发产品原有指代启发式；本票只将该限制显式报告，未改变冻结资料或产品规则。真实引用配错误断言仍可通过契约，不能表述为质量通过。

## 版本记录

|版本|日期|实际成员|内容|
|---|---|---|---|
|v0.1.0|2026-11-05|Codex|建立重跑入口、质量声明边界与原始失败索引|
|v1.0.0|2026-11-05|Codex|独立F1/F2返工签收与最终主/独立结果，补冻结证据索引和实际产品限制|
