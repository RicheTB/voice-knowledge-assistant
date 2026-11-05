# DEV014 F 独立复验：F1 / F2 / V1

2026-11-05。**当前精确 hash 下，F1、F2 修复复验通过，V1 原 stop 回归恢复通过；本次持久层修复可以签收。** 原 70 项和适配注入点后的独立 26 项全部通过；提炼交付的独立回归文件另有 3 项通过。未修改源码、仓库测试、Git、BM 或依赖。

这只解除原 REVIEW.md 中 F1/F2/V1 对该持久层切片的阻塞，不签收整个 DEV014/MVP，不替代主正在进行的真实 BGE、API/worker/fetch/parse 监督器或其他范围验收。PG bytea 适配器选择仍按已确认决策处理，不将未实现 S3 列为缺陷。

## 精确代码基线

只读 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`，写入限定 `/private/tmp/vka-dev014-review-pg/`。读取当前 AGENTS v0.3.0、DEV-014 v0.3.0，并对照首轮 snapshot 核验两文件修复。前后 SHA-256 完全一致，记录于 `retest/hashes-before.json`、`retest/hashes-after.json`：

| 文件（仓库相对） | 复验 SHA-256 |
|---|---|
| packages/core/vka_core/source_jobs.py | d05f9228ba770f3ed5cc547bbce67a9e698b8cd35f08715b9b133430c0e2df8a |
| packages/core/vka_core/import_jobs.py | bb92423f510b59b37e91ea081397ab9e6e25eb6f94152abc7481dc7cb9942c95 |
| packages/core/vka_core/queue.py | a6891c1db5d0d245423b32644f2fe17efaaac21b04c62c893877c8a283c7c235 |
| packages/core/vka_core/sql/003_source_collection.sql | 16c5a255fe88ec95d36e07ca2d0bc0247cff21cef55a59505388db3558dc6ed2 |
| tests/integration/test_source_jobs_pg.py | 8bdb82e559bc246cf78636bd039bb0a837bdf35fb295551d221925cab57c9504 |

queue / SQL / source 原测试与首轮 hash 相同；两个修复文件另存 `retest/snapshot/`。未读取或写入个人数据库、真实网络/provider，也未运行真实模型。

## 原 red 与注入适配

首轮 REVIEW.md、全部原日志、旧五文件 snapshot 和旧独立探针均保留不动。复验前后根据原 `evidence-sha256.json` 逐文件重新校验，全部一致。

原 70 项的六个测试文件逐字复制至 `retest/tests/`，并与当前仓库文件逐字 hash 比对；无断言改动。原 V1 `test_stop_after_last_lease_sql_rolls_back` 保留 `assert calls == 2`。

独立 26 项复制到新目录，仅按主授权改变两处注入索引：

```diff
# test_review_independent.py 的末次 _live 前 pg_sleep(0.5)
-        if checks==3:
+        if checks==2:

# test_review_additional.py 的末次 SQL 内 FROM pg_sleep(1.0)
-        return original(SlowLastSQL(conn) if checks==3 else conn,row,token)
+        return original(SlowLastSQL(conn) if checks==2 else conn,row,token)
```

完整 diff 为 `retest/probe-adaptation.diff`。程序检查确认两个新文件分别严格等于原文件仅替换 `checks==3` 为 `checks==2` 的结果。原异常/无来源断言、两个 pg_sleep、实际 SQL 谓词、原 `_public` 之后将 expires 设为 0.25 秒的注入都保留。F2 U+FEFF 测试函数没有任何改变。

## 修复行为与事务证据

**F1 通过。** `_collection_guard` 在 scope 锁内重新核验 policy revision/父任务状态，并把网络授权 expires 缓存在本次 row；`_public` 后再次取得该值。最终 `_live` 使用 `min(lease_expires_at, authorization_expires_at)` 与 Run deadline，在同一原 SQL 中判断实际 PG clock。最终 SQL 之后保留 stop 检查；总 `_live` 调用数恢复为两次。

两个原失败注入现分别得到：

```text
FINAL_AUTH_EVIDENCE:
error='lease_lost', live_calls=2, child='running', sources=0, expired=False

SLOW_SQL_EVIDENCE:
error='lease_lost', calls=2, state='running', sources=0, expired=True
```

前者 expired=False 是正确的整体回滚结果：`_public` 后改变 expires 的 SQL 与 publication 处于同一事务，拒绝发布时连该注入变更也回滚。后者 expires 在发布前独立提交，因此拒绝后仍自然过期。两个注入均命中真实末次检查，没有因为第三次调用不再出现而漏掉故障。

提炼文件又明确断言：注入执行且 calls==2；异常精确为 lease_lost；sources、versions、generations 均为 0；scope data/index revision 和 active_generation_id 完全不变；子任务仍 running 且原 token 保留；payload 保留、result_generation_id/result_index_revision 为空；没有子任务 succeeded 事件；已提交父子 handoff 关系和原始 raw 不变；事务内 expires 修改被回滚。没有半提交或伪成功。

**F2 通过。** `store_result` 在保存来源 item 之前，通过既有 `documents_from_bytes` 产生最终规范文本和 version hash，再存这两个一致字段；原件使用原 raw 保存。原输入 `<p>&#xfeff;Accepted HTML source.</p>` 仍先经实际 extractor 接受，之后索引版本与 item 版本一致：

```text
stored_version = indexed_version
               = 3d12f10e8e2542b926c5bc379c1e61c1e921e2e692aa38963112887f652c7c76
raw_sha256     = 0d8437ff26a5e13c46fc880ad6a073cb7ef63d678cd41a120b0fbf8bebf97249
raw_size       = 36
provenance     = 当前版本可查询，original_uri=resolved_uri='upload:html'
```

提炼用例进一步直接比对 PG artifact raw 与原输入 bytes 完全相等，raw hash 与文本 hash 分离；handoff 前 item 文本、子索引 payload 文本与最终版本一致，parser_version 保留。此处不是把 raw 改成规范文本来获得测试通过。

**V1 通过。** 原 `test_stop_after_last_lease_sql_rolls_back` 不改即可通过，仍检验实际末次 SQL 后 stop 导致回滚且 calls==2。

原组和独立组的 host 授权/请求计数、并发领取、租约恢复、撤权/自然过期/取消/删除、commit-unknown 保守计数与按 key 恢复、同事务 handoff、owner/topic 隔离、200MiB 实际容量、PG 重启等断言也全部通过。删除的不可见与保留原件容量仍是逻辑删除语义，不称擦除历史或备份。

## 命令、环境与结果

运行环境沿用已有 Python 3.11.16、pytest 9.2.0、PostgreSQL 17.11 Homebrew/pgvector；不安装依赖。runner 未改动，PG 必需共享内存通过已授权 require_escalated 使用。所有命令工作目录均为 `/private/tmp/vka-dev014-review-pg`。

```sh
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B run_pg.py -s retest/tests/test_source_jobs_pg.py retest/tests/test_queue.py retest/tests/test_queue_review.py retest/tests/test_import_jobs_pg.py retest/tests/test_import_independent_pg.py retest/tests/test_import_remaining_boundaries_pg.py retest/tests/test_review_independent.py retest/tests/test_review_additional.py > retest/full-96-pg.log 2>&1
```

结果：**96 passed in 40.40s；0 failed，0 skipped**。其中原 70（包含 source 原 14 和 V1）全部通过，独立 26 全部通过。

```sh
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B run_pg.py -s retest/tests/test_source_fix_regressions_pg.py > retest/extracted-probes-pg.log 2>&1
```

结果：**3 passed in 2.64s；0 failed，0 skipped**。该文件为自包含的两个回归主题（F1 两种故障注入参数，F2 一个原文/版本用例），只依赖仓库现有 `pg_dsn` fixture，无需导入本临时目录其他测试 helper，可供主纳入 `tests/integration/`；本复核没有写入仓库。

两次自建集群根目录分别 `vka-pg-267qryd_` / `vka-pg-u9w3ryqf`，均位于授权目录，带 `DEV002_TEST_CLUSTER` marker，0700 Unix socket，`listen_addresses=''`。每测试独立库，结束均停机成功并清理根目录；日志保留 CLEANED 证据。没有 TCP 服务、个人库或外部请求。pytest cache 禁用、bytecode 禁用，TMPDIR/basetemp 位于本目录。

## 交付边界

交付 RETEST.md、`retest/full-96-pg.log`、`retest/extracted-probes-pg.log`、两份适配探针、`retest/tests/test_source_fix_regressions_pg.py`、精确 diff、修复 snapshot、前后 hash 与复验 evidence manifest。旧 REVIEW.md 和 red 日志不覆盖，继续作为缺陷历史证据；本 RETEST.md 对上述新 hash 的修复状态作出通过结论。

本轮没有重跑额外 pipeline 或扩展 RSS/真实模型范围，也不将首轮 pipeline 的文件保护/RSS 环境失败改记为通过。真实 BGE 及其他接线由主并行完成；本报告不替代这些结果。
