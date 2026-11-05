# DEV013 A 增量回执：unknown 接受合法迟到结算

本增量修正主稿§5.1/12.1的契约落差，替代旧 RECEIPT.md 中“unknown 只允许人工 reconcile、普通 settle 拒绝 unknown”的实现描述。该旧状态机限制不符合迟到合法收据独立结算要求，现已移除。

## 实际写集

仓库 /Users/zyb/Desktop/mcp/voice-knowledge-assistant 内仅修改：
- packages/core/vka_core/billing.py
- tests/integration/test_billing_pg.py

billing_sql/001_billing.sql 与 tests/test_billing.py 无需修改；未编辑网关、chat_store、其他文档、Git、BM或依赖。临时证据写在 /private/tmp/vka-dev013-billing。所有 Ruff 使用 --no-cache，pytest 使用 -p no:cacheprovider、PYTHONDONTWRITEBYTECODE=1。

## 行为变更

settle 的可结算前置状态从 dispatching 放宽为 dispatching 或 unknown，公开签名及返回结构不变。仍先校验 dispatch_token 和真实、严格非负整数 input/output usage，再检查 owner 范围 receipt 唯一键与同内容幂等，最后在 owner/operation 锁内完成余额、操作终态和 receipt 的同事务更新。

取消、撤权、response/operation 超期、recover/mark_unknown 均不会阻止合法迟到 usage 结算；没有 usage 仍不能结算或自动退款。reconcile 保留人工核对入口及 unknown 前置约束。settled/released 都保持终态：原事件准确重放可恢复，不同事件拒绝，不能双记费、双释放预留或二次人工退款。mark_unknown 如果在线程竞争中晚于 settle 则返回 operation_conflict，不把 settled 降级回 unknown。

receipt_key 仍全 owner 唯一；主已在网关 hash 加入 operation_id，本次未触碰该接线。

## 增补/修订的真实 PG 回归

1. recover→unknown→取消response及撤权→合法迟到settle：核验unknown仍保留20预留；错误token/缺input或output usage均拒绝且不改占额；合法真实usage4/2按冻结价计8，原预留释放；相同事件重放不改账，改usage/换receipt拒绝，终态后人工release拒绝，只有一条receipt。
2. mark_unknown 与 settle 的两种并发锁顺序：用线程事件确认第一个事务持有既有owner锁、第二个事务确实尝试锁而被阻塞，再释放第一个事务。unknown先行时随后settle成功；settle先行时随后mark_unknown冲突。两者最终均settled、spent=8/reserved=0、receipt=1，不回退或双结。
3. 人工 release_proven_unbilled 先完成后迟到settle：相同receipt键报idempotency_conflict，新键报operation_conflict，仍released/费用0/占额0，只有原audit receipt。
4. 人工 settle_usage 先完成后迟到正常settle：同键事件不同/新键均拒绝，原费用与余额保持不变。原人工reconcile幂等和actor冲突继续验证。
5. 旧“unknown普通settle必须失败”断言删除，人工reconcile路径仍独立覆盖。

## 实际命令与结果

工作目录：/Users/zyb/Desktop/mcp/voice-knowledge-assistant，使用现有 .venv，无安装或外呼，全部数据合成。

- PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider tests/test_billing.py -q
  实际88 passed in 0.29s，无跳过。
- .venv/bin/ruff check --no-cache packages/core/vka_core/billing.py tests/test_billing.py tests/integration/test_billing_pg.py
  All checks passed!
- .venv/bin/ruff format --no-cache --check packages/core/vka_core/billing.py tests/test_billing.py tests/integration/test_billing_pg.py
  3 files already formatted。
- PYTHONDONTWRITEBYTECODE=1 .venv/bin/python /private/tmp/vka-dev013-billing/run_pg.py > /private/tmp/vka-dev013-billing/pg-late-settle-final.log 2>&1
  使用现有PG17/pgvector，自建 /private/tmp/vka-pg-* 隔离Unix socket集群、无TCP，使用既有pg_dsn逐用例新DB，最后停机清理。内部仅运行 tests/integration/test_billing_pg.py。阶段结果54 passed in 9.24s，无跳过；最终补充人工settled终态防双记断言后的结果见下方回读。

## 边界

没有修改公开接口或金额/锁序/授权/公开投影契约；没有增加自动退款。未运行整个仓库回归或供应商请求；主集成及独立复核仍由主继续。无已知未解决的本次增量限制。

## 最终执行回读与源码摘要

```text
......................................................                   [100%]
54 passed in 9.35s
```

- `packages/core/vka_core/billing.py` SHA256: `3049a7e63d71f0409ca6fc2c3d78b6ce279add021a15640f8041900aa27ae99e`
- `tests/integration/test_billing_pg.py` SHA256: `10033b5e3892a454449c6db9cd206d2e9baa8a2d839a898c5815bfec089d0d8a`

最终54项真实PG全部通过、零跳过；本次增量无未跑的目标用例。

## 四文件冻结签收

冻结核验UTC：2026-11-05T04:08:23.879221+00:00。源码与先前已测试版本一致；此后作者停止写入，交主集成及独立复核。未新增测试或实施其他工作。

- `packages/core/vka_core/billing.py`: `3049a7e63d71f0409ca6fc2c3d78b6ce279add021a15640f8041900aa27ae99e`
- `packages/core/vka_core/billing_sql/001_billing.sql`: `1777dc5916355643652cff31346ba3b875a3364c84c00568a2da1b339998535f`
- `tests/test_billing.py`: `d9b5077d32b509d31a0cc8429640145008a7be5f9c4045341c49e0856dc7a4da`
- `tests/integration/test_billing_pg.py`: `10033b5e3892a454449c6db9cd206d2e9baa8a2d839a898c5815bfec089d0d8a`

增量实跑结果沿用上方实际执行：离线88 passed in 0.29s；隔离PG54 passed in 9.35s、零跳过；Ruff check及format --check通过。本次收口只做hash回读，不把回读算成重跑测试。
