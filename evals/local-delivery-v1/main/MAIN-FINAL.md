# DEV015 最终主集成补充

版本v1.0.0；2026-11-05；主Codex / gpt-6-astra / 01a0c21b-9bf6-70d3-9896-385321ddb39e。此文件补充MAIN-ACCEPTANCE.md，不覆盖第五轮与旧静态结论。完整MVP仍未验收；DEV015状态以任务票为准。

## 冻结输入

|文件|SHA256|
|---|---|
|scripts/local_mvp.py|95a4a0f77c980a560324d875d2b718db26b2f2b86a811a8fb32e541dbe2ad3de|
|scripts/verify_backup_restore.py|10dbd7cf681e110bc0658fdd77a414bda15a1284af4ddbfc1cf61f48f4f30cc7|
|scripts/pg_snapshot.py|35522a14818833006f1019e18b1ff84adb988facd16bfa0c173199bcf7c68fc5|
|tests/test_local_mvp.py|7ffa696adf577f4399c81c9592d12929484744860fa8d6e9d89ff71bf7a16b45|
|tests/test_backup_restore_tool.py|ab5afda8bbf8df519a53fc95051a089753cdf415c674f416332fd47a2c1589d1|
|tests/test_pg_snapshot.py|f14a2fb165638394156b63bfb2d747614fe6a8559369fb8fe27c9ed5d7da42b5|

frozen-seventh保存六文件原字节；seventh-bound-prerequisites从实际init生成的manifest取得，绑定实际安装依赖/Web/模型/helper/launcher。source-sha256还绑定未改的业务实现输入；不得把历史通过套到未运行的新代码。

## 最终运行

- ops-owned-pg-final-f3.txt：85 passed in 1.61s，无skip，包含40个B确定性/边界测试、45个A/helper测试（包括真实私有PG）。不是独立复核者实跑计数。
- stack-seventh.json：18项完整流程通过；真实两Worker提取合成HTML并用本地BGE索引；正常停机/重启、停写backup、全新PG restore、恢复前后证据相同、核对页业务变更409、漂移/无效目标/dump拒绝；3次正常stop rc0。
- backup-bge-final-f3.json：真实双集群恢复与最终helper catalog通过；128个内部trigger、35表90行、两个sequence、原件/文本/向量/记忆/事件/费用unknown保持。派生BGE重建与search/resolve通过，旧chat delivery snapshot失效；source/target清理成功。
- ruff-final-f3.txt、format-final-f3.txt：6文件lint/格式通过。runtime业务代码未改，未重复DEV014全量3393测试或干净wheel；DEV015是checkout脚本，非新增wheel入口。

精确命令（均需新的report/basetemp，勿覆盖原件）：

```sh
DEV015_SNAPSHOT_PG=1 .venv/bin/python -B -m pytest -p no:cacheprovider --basetemp=/private/tmp/vka-dev015-main/pytest-final-f3-owned tests/test_local_mvp.py tests/test_backup_restore_tool.py tests/test_pg_snapshot.py -q
.venv/bin/python -I /private/tmp/vka-dev015-main/stack_smoke_seventh.py
.venv/bin/python -I scripts/verify_backup_restore.py --report /private/tmp/vka-dev015-main/backup-bge-final-f3.json --model-root /Users/zyb/Desktop/mcp/voice-knowledge-assistant/models/bge-m3-5617a9f --assets /Users/zyb/Desktop/mcp/voice-knowledge-assistant/evals/bge-m3-cpu-v1/assets.json
```

## 终止和独立范围

归档只读补审确认McClintock已有72-term-dump记录旧v3 SIGTERM直接终止并遗留PG；70/71启动取消无遗留、73 dump SIGINT无遗留、74/75业务写拒绝且表不变。原证据均保留，没有执行或重派被平台中断的B探针。

主用全操作cancellation_signals让终止进入Python清理；run_command只回收本次创建的Popen句柄。40个B测试包含直接调用handler和fake子进程的5项新回归，不发送真实OS信号。Helmholtz对该单次路径只读静态通过（local-static/REVIEW-termination-static.md），不签收重复取消、所有时序或真实信号动态验收。第二次取消可能打断清理、后代进程与启动超时pidfile迟到仍不是全面回收保证；手册保留失败现场与人工核对。正常流程实际通过不能消除这些边界。

A/helper原F1/F2与新F3分别由Pasteur实际独立复验，最终状态以backup-review的最终F3报告为准；不得仅凭作者/主通过标独立签收。所有当前测试用合成资料/自有临时服务，零外部模型/站点调用。用户实际RPO、保留、真实主题和DeepSeek质量、自动补采及最终验收未完成。

## 资源与原件

七个主stack根均验证配置所有权、无postmaster.pid/Unix socket后删除；所需PG日志与owned-cleanup*.json保存。已关闭复核者的7个明确自有local.json根同样回收，未标记替身/私有dump不接管且不纳Git；closed-reviewer-fixture-cleanup.json写明。归档前对这些已删除根的7个实际fixture凭据值扫描当时归档，匹配为0；后续只新增自有无凭据A/helper报告。没有用户持久根、权重、真实配置或数据库进入归档。

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|最终95a4/3552源码上的85项、第七轮及BGE证据；保留旧72失败与限定静态范围、真实中断未签收|
