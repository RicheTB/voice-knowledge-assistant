# DEV015 主集成证据与边界

版本v1.0.0；2026-11-05；执行者Codex / gpt-6-astra / session01a0c21b-9bf6-70d3-9896-385321ddb39e。当前任务仍in_progress，原作者/独立报告分别保存，不替代其身份。

## 当前行为

个人本机checkout启动器提供init/run/backup/restore，PG17/pgvector、Redis、API及两个Worker仅使用显式项目自有根。未创建用户持久根、未安装全局服务、未读其他应用凭据；全部资料合成，零外部网站/供应商调用。固定已安装BGE-M3共7资产/2,284,696,739字节。

FORMAT2固定模型manifest、Web、PG配置、launcher/helper、Python、所有已安装发行包元数据、pyproject/uv.lock。dump和行/sequence/catalog精确校验；恢复只新根、默认hold，无key/worker核对模式拒绝业务写。恢复不自动解除付费运行，不承诺恢复备份点后事实/撤权/删除或外部费用。

## 真实结果与源码绑定

|证据|结果|范围|
|---|---|---|
|stack-first/second/third.json|failed，原样保留|PG权限显示单位与旧禁sources状态码预期错误，不重新标通过|
|stack-fourth.json|passed|旧FORMAT1正常闭环，不能替代FORMAT2|
|stack-fifth.json|passed，18条明确检查|真实HTML解析/两Worker/BGE/检索，正常启停、重启、真实dump/新PG恢复、原证据一致、hold/409、模型/Web/配置漂移、目录别名、坏dump/非空根拒绝；3次正常关停rc0|
|backup-bge-format2.json|passed|修复后A：35表90行、两个sequence、catalog、全文/记忆/任务/账本unknown一致；源库停后目标独立可读；真实BGE重建与search/resolve、旧chat快照失效|
|ops-offline-final.txt|53 passed / 18 skipped|离线调用，PG测试明确未启用；不是全通过|
|ops-owned-pg-final.txt|71 passed，无skip|显式开启自有PG；覆盖精度/catalog类别/事务/隔离与运维边界|
|format-equivalence.json|AST完全一致|第五轮B 3d33dc7bd17a1216dd185a86ecfc989400961558cf52dfd6043b8f10909618db → 最终4947c3716c63282601eb742ac78a41f5b32eb45616fb08e87052b7184c1e70cf，仅ruff折叠条件换行；旧源存frozen-fifth/|

A源码10dbd7cf681e110bc0658fdd77a414bda15a1284af4ddbfc1cf61f48f4f30cc7；helper7744e6b6f12186315e8135a61dbf29cf7d20ae6e27cf36b7813ffb6c0802ec49。全部最终输入见外层source-sha256.json；旧结果绑定其原SHA，不能混用。

第五轮dump89,530字节，0.466秒；只是小型合成库本机样本，不当容量/性能/RTO门槛。正常重启与SIGTERM关停通过，不冒充真实启动期SIGINT/SIGTERM异常窗口复验。该项原复核上下文被平台内容检查中断，随后只做安全的只读静态复核，不另派重放被中断探针。主确定性模拟+独立静态逻辑通过，真实异常窗口保持未签收。

## 精确命令

cwd=/Users/zyb/Desktop/mcp/voice-knowledge-assistant；Python3.11.16、PG17.11、pgvector0.8.6。自有本地服务操作由require_escalated审批通过，无工具自动审批拒绝。

```sh
.venv/bin/python -I /private/tmp/vka-dev015-main/stack_smoke.py > /private/tmp/vka-dev015-main/stack-fifth.txt 2>&1
.venv/bin/python -I scripts/verify_backup_restore.py --report /private/tmp/vka-dev015-main/backup-bge-format2.json --model-root /Users/zyb/Desktop/mcp/voice-knowledge-assistant/models/bge-m3-5617a9f --assets /Users/zyb/Desktop/mcp/voice-knowledge-assistant/evals/bge-m3-cpu-v1/assets.json > /private/tmp/vka-dev015-main/backup-bge-format2.txt 2>&1
.venv/bin/python -m pytest tests/test_local_mvp.py tests/test_backup_restore_tool.py tests/test_pg_snapshot.py -q
DEV015_SNAPSHOT_PG=1 .venv/bin/python -B -m pytest -p no:cacheprovider --basetemp=/private/tmp/vka-dev015-main/pytest-final-owned tests/test_local_mvp.py tests/test_backup_restore_tool.py tests/test_pg_snapshot.py -q
.venv/bin/ruff check scripts/local_mvp.py scripts/pg_snapshot.py scripts/verify_backup_restore.py tests/test_local_mvp.py tests/test_backup_restore_tool.py tests/test_pg_snapshot.py
.venv/bin/ruff format --check scripts/local_mvp.py scripts/pg_snapshot.py scripts/verify_backup_restore.py tests/test_local_mvp.py tests/test_backup_restore_tool.py tests/test_pg_snapshot.py
```

真实报告需要全新report/basetemp路径；不要照抄覆盖原证据。两轮main BGE报告区分2703旧源与10db新源。主五个stack根确认无pidfile/socket后清理，owned-cleanup*.json与选定PG日志保留；所有实际用户持久数据未建立。

## 独立复核入口

Harvey作者初版/返工在backup-author与backup-fixes；Pasteur初版F1/F2反例和最终复验在backup-review。McClintock原R1–R5在local-review/REVIEW.md；Helmholtz只读静态及restore隔离级别P1修复闭环在local-static。原失败不删除，不声称所有项都已独立动态签收。M1–M9仍以docs/MVP-ACCEPTANCE.md逐项验收，不以71通过换算百分比。

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|保存主第五轮/最终BGE/71项与SHA/AST绑定，明确独立范围、失败及真实中断边界|
