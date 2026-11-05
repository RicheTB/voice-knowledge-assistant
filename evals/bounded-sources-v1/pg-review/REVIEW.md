# DEV014 F 独立持久层复核

2026-11-05；结论：**当前冻结版本不签收**。发现 2 个产品问题（P1 授权时钟、P2 版本溯源），另有 1 个原回归探针失败。主可据此结束本轮冻结、修复后送回相同探针复跑。本报告即给主的最终通知附件；未使用线程工具、未向祖先发送消息。

## 边界与精确基线

只读 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。已读 AGENTS.md v0.3.0、README、CONTRIBUTING、ARCHITECTURE、DEV-014 v0.3.0、PG runner/fixture，以及本轮五文件和 import/queue 增量。没有改仓库、Git、BM、依赖，也没有访问个人数据库、真实 HTTP/DNS/provider 或模型服务。写入仅 `/private/tmp/vka-dev014-review-pg/`。

五文件 SHA-256（开始与结束完全一致，见 hashes-before.json / hashes-after.json）：

| 文件（仓库相对） | SHA-256 |
|---|---|
| packages/core/vka_core/source_jobs.py | f520cf47340210aea61c67abc64d279e3e2161d65a55c060ed1ba3bc382d4d38 |
| packages/core/vka_core/sql/003_source_collection.sql | 16c5a255fe88ec95d36e07ca2d0bc0247cff21cef55a59505388db3558dc6ed2 |
| packages/core/vka_core/queue.py | a6891c1db5d0d245423b32644f2fe17efaaac21b04c62c893877c8a283c7c235 |
| packages/core/vka_core/import_jobs.py | 2b196e40ddb048a718456322ca9bc7071c988a4732ad4a14c61cef29337bd4fd |
| tests/integration/test_source_jobs_pg.py | 8bdb82e559bc246cf78636bd039bb0a837bdf35fb295551d221925cab57c9504 |

额外只读参考 pipeline：`tests/integration/test_source_pipeline_pg.py` SHA-256 `53ddfc264478c5af69016ef8c915e7a4533d59e3fed1231b9c1765d9af8759b0`；helper `tests/helpers/dev014_pdf.py` SHA-256 `eb65ce80a63bfb54021a6de00ba33bfa6f2dd437eaf1e1bf62d7b189ab55b125`。

PG bytea 是已接受的首个适配器；S3 未实现不列缺陷。API/worker/parse/fetch 监督器接线不属于这五文件签收范围。额外 pipeline 证据单列，不扩大代码复核结论。

## F1 / P1：最后一次租约 SQL 可跨过授权自然到期，仍发布成功

位置：`packages/core/vka_core/import_jobs.py:519-526`，特别是第 521 行 `_collection_guard` 后第 522 行 `_live`。

最终 `_collection_guard` 检查 policy 尚未到期，之后另一次 `_live` 只检查 lease/deadline。scope 锁不能冻结墙钟，policy 在最后 SQL 执行期间自然过期不会被再次检查。真实 PG 注入最后 SQL 的 server-side `pg_sleep(1.0)`，policy 提前设为 0.5 秒后自然过期；原租约和 Run deadline 均有效。最终 child=`succeeded`、sources=1、policy 已过期，publish 没有异常。没有伪造 PG 时钟或 guard 返回值。

独立探针：`tests/test_review_additional.py:12`。最后 `_live` 的原谓词保持原样，只添加 `FROM pg_sleep(1.0)`，让最后一个 SQL 本身耗时跨越授权截止点。证据：

```text
SLOW_SQL_EVIDENCE {'error': None, 'calls': 3, 'expired': [(True,)],
                  'state': [('succeeded',)], 'sources': [(1,)]}
```

另一个不同注入点 `tests/test_review_independent.py:114` 在末次租约 SQL 前用真实 PG sleep 也重现同一问题。普通的“发布前已到期/撤权”控制用例均通过；缺口确实是末尾检查之间的时间推进。

建议：让最后一次发布 SQL 同时判定源任务/授权 revision、network policy expiry、原 lease 和 deadline，执行后再检查 stop；避免授权检查后再执行一条不含授权时钟条件的 SQL。修复需保留原取消/租约/原子回滚断言，并复跑两个失败时钟探针。

## F2 / P2：二次 BOM 归一化使已成功索引来源永久丢失当前版本溯源

位置：`source_jobs.py:477` 存提取文本 hash；`source_jobs.py:547-549` 将提取文本再次交给 `documents_from_bytes`；`import_jobs.py:150-153` 的 `utf-8-sig` 二次去 BOM；`source_jobs.py:661-664` 要求来源 item 和当前 version hash 完全相等。

无需 mock 的输入：`b'<p>&#xfeff;Accepted HTML source.</p>'`。实际 extract_source 接受并返回以 U+FEFF 开头的 NFC/LF 文本，store_result 也接受。handoff 再用 UTF-8-SIG 解码时移除这一个字符，但未更新来源 item 的版本 hash。索引成功且 result_current=true，按实际索引 version 查询 provenance 返回 None；按旧 item hash 也不能通过当前版本联接。

独立探针：`tests/test_review_additional.py:80`，证据：

```text
indexed_version = 3d12f10e8e2542b926c5bc379c1e61c1e921e2e692aa38963112887f652c7c76
stored_version  = 9a289d89cf0b7bd7d5c47311bcbefbbefcd895e0a3c4ddc61f69bdf93b1c3337
provenance      = None
```

建议：统一提取后入库与索引输入的最终文本规范和 hash，确保原文/文本两种 hash 分离但来源 item 的 version 精确绑定实际发布版本。也可明确拒绝不能一致映射的文本，但不能先报索引成功再丢失溯源。此问题在本次 source→既有 import 接口组合中引入，不将既有 import 的 BOM 处理本身判为缺陷。

## V1：原回归探针失败，未改断言

`tests/integration/test_import_remaining_boundaries_pg.py::test_stop_after_last_lease_sql_rolls_back` 原样执行失败：`assert calls == 2`，实际为 3。本轮新增第二次末尾 `_live` 改变了调用次数；旧探针的“第二次即末次 SQL”假设不再成立。该用例实际收到 stopped 异常，因此本项不声称取消已失效，但原回归组不能标绿，末次 SQL 取消语义需要恢复明确验证。

所有仓库原测试均逐字复制到本目录运行，结束时再次比对相等；没有删除测试、降低/改写断言。建议结合 F1 合并最终授权/租约判断，恢复明确的末次 SQL 边界，再运行原用例。

## 真实 PG 结果与可重放命令

环境：macOS arm64，Python 3.11.16，pytest 9.2.0，PostgreSQL 17.11 Homebrew，现有 pgvector。使用现有 `.venv/bin/python`，没有 uv sync/安装。

runner `run_pg.py` 仿照 scripts/test_pg_queue.py：在本目录自建 `vka-pg-*` 0700 根目录、`DEV002_TEST_CLUSTER` marker、0700 私有 socket；`listen_addresses=''`，没有 TCP listener。每测试独立数据库；finally 停机成功后清理自建根目录。原 fixture 的父目录必须是 `/private/tmp`，与本次授权写路径不符，因此仅临时 conftest 改为验证 `/private/tmp/vka-dev014-review-pg`，仍严格验证 prefix/marker/socket，不放宽到其他库。pytest cache 禁用，bytecode 禁用，TMPDIR/basetemp 在授权目录。结束无剩余 `vka-pg-*`。

默认工具沙箱两次 initdb 失败（shmget Operation not permitted），并已清理；随后按已授权范围通过 require_escalated 运行自建 PG。不是 PG 产品测试失败，也不是自动审批拒绝。初始日志 original-regression.log / original-regression-retry.log 均保留。

工作目录统一为 `/private/tmp/vka-dev014-review-pg`。原组命令：

```sh
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B run_pg.py tests/test_source_jobs_pg.py tests/test_queue.py tests/test_queue_review.py tests/test_import_jobs_pg.py tests/test_import_independent_pg.py tests/test_import_remaining_boundaries_pg.py > original-regression-pg.log 2>&1
```

结果 **69 passed / 1 failed / 0 skipped**；其中原 source 14/14 通过，queue/import 55 通过、1 个 V1 失败。运行日志保留实际 pytest argv、测试逐项结果和清理路径。

独立组命令：

```sh
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B run_pg.py tests/test_review_independent.py > independent-pg.log 2>&1
REVIEW_WRITE_FENCE=1 PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B run_pg.py tests/test_review_additional.py tests/test_source_pipeline_pg.py > additional-and-pipeline-pg.log 2>&1
```

独立持久层合计 **23 passed / 3 failed / 0 skipped**（16 项组 15/1；追加 10 项组 8/2）。3 个失败分别为两个 F1 注入和一个 F2。真实 PG 成功覆盖：

- 8 线程 32 次并发准入恰好 20 次成功、12 次 attempt_limit；序号连续 1–20，无丢计数；同 Run 8 线程仅一人领取。
- 租约过期恢复为失败，无自动重抓，旧 token 拒绝；heartbeat 对撤权、到期、快照改变持久写 failed/error，清除 transient text，产生一条 failed 事件。
- source 准入/handoff 末尾自然过期整体回滚；撤权、到期、取消、删除后的迟到 store 和 child publish 拒绝，无新原件/来源/索引代。
- handoff 最后写后异常及提交前连接丢失均回滚父状态、子任务、result_import_id、事件，保留可恢复 transient text；原 stop 故障探针亦通过。
- submit/admit/handoff 真提交后模拟回执丢失，用 key 查询恢复；admit 保守保留 1 次计数，不重试未知外呼，恢复后不可重领；handoff 仅一个子索引任务。
- 实际 PG restart 保留 policy、request_count、原始字节和 handoff，重启后子索引可发布（向量为合成，不是模型验证）。
- owner/topic 原件不跨域去重；相同内容不同 source 身份保留；逻辑删除后 provenance 不可见但原始字节仍存在。
- 实际提交 10×20MiB 字节并逐一取消，累计 200MiB；第 200MiB+1 byte 拒绝，未产生半任务；同 owner/topic 已有原件仍可去重。未把猴子补丁缩小容量当作实际容量实测。
- 原 14 中的 raw/text hash 分离、正常版本溯源、成功采集与 index_queued 分离、完整快照/64 块边界等通过；F2 是这些常规探针遗漏的合法文本边界。

## 新 pipeline 的额外证据与限制

新增 pipeline 原样 6 用例在额外文件写保护中执行：**1 passed / 5 failed**，五项均为 monitor_failed。为严格遵守不写仓库/依赖，使用 macOS sandbox-exec 文件写保护（仅允许本临时目录和 /dev/null）；因为解析 CLI 的 `-I` 会忽略 PYTHONDONTWRITEBYTECODE，不能仅靠环境变量保证无 bytecode 写入。独立小探针确认该保护下启动 `/bin/ps` 本身得到 `PermissionError: [Errno 1] Operation not permitted`，所以当前证据是 RSS 可观测性被环境阻断、监督器失败关闭；不归因为这五文件缺陷，也不能报 pipeline 通过。文件保护没有解除，监控也没有 mock 成功。

修正 PDF fixture 的完全相同字节 `%PDF-1.7\nbroken private pdf` 已另行经真实 `python -I -m vka_core.source_parser --media-type application/pdf` 执行（文件写保护继续开启，无 RSS 包装）；exit=2，stdout=`{"error":{"code":"parse_failed"}}`，stderr=`parse_failed`。精确 argv/input/输出见 corrected-pdf-exact.json。这证明 fixture 的错误码预期正确，不代表完整 Worker/PG pipeline 已在本复核环境通过。

本轮没有执行真实外部 fetch、provider、BGE-M3 推理、API/UI 端到端或备份擦除。真实 PG 事务与合成向量证据分开；raw 的逻辑不可见/保留容量不是物理擦除承诺。不能据本报告签收整个 MVP。

## 交付与清理

保留 run_pg.py、原样测试副本、独立探针、五文件 snapshot、前后 hash、各次日志、实际 parser 结果。本目录外无本复核修改。所有自建 PG 已停止、数据库及临时数据目录清理完毕；不删除本次日志/报告证据。请主先修 F1/F2 并处理 V1，再复跑原探针与两个独立文件；pipeline 在具备 RSS 可观测性且满足只写约束的环境另行完成。
