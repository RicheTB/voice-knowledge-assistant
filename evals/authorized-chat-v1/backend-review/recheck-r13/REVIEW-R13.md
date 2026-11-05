# DEV013 冻结增量独立复验：R1关闭，R3原窗口关闭但新增清理窗口仍未关闭

2026-11-05；Meitner / gpt-6-astra high，调用 01a1a9ce-8048-7743-be11-489a8dda4642。仓库只读，所有新增脚本、日志与回执仅写原复核目录。**本轮不是DEV013整票最终签收；R3b/P2仍需最小返工。**

## 当前结论

- **R1/P1在本次冻结源码上关闭。** 原4个SDK拒绝响应的独立探针及2个真实PG失败探针均原样通过。新增完整 answer → SDK MockTransport → PG组合验证：收齐usage后 response.close失败、close自身取消、调用者取消、SDK timeout，均保存严格计数、冻结价费用上界估算并释放预留差额；输出超界仍结算并冻结owner，另一topic的新准入被拒绝。未泄露失败正文、无自动重发。
- **R2保持关闭。** 原独立PG两次相同usage/缺省request-id、不同operation正确分别结算；新增同一个runtime先close异常、下一次成功且usage相同，均settled、两条不同receipt，总计26 microUSD、预留0，没有串用回执。
- **原R3在结算期间重复取消的窗口已关闭，但R3关联清理问题尚不能整体关闭。** 原探针未改且通过，新的调用者在close处取消、settle阻塞时重复取消也保持本地槽直到结算结束；初始取消分支的fail清理同样通过。另实测普通答案错误进入 `except Exception` 的fail清理时，取消会提前释放槽，详见R3b。
- **自然到期的正文重读/stream guard在本轮范围通过。** 用真实PG与2秒真实wall-clock有效期，无UPDATE grant或fake clock：到期前answer/snapshot/events可读；到期后context revision保持不变，直接 `_validated_response`、同key replay、snapshot、events首读及terminal cursor重连全部抛 `authorization_changed`。账本仍13、预留0，history审计消息仍存在，没有销毁历史或退款。

## R3b/P2：普通错误分支的fail持久化尚未被外层收束

定位：冻结 `packages/core/vka_core/grounded_chat.py:194–198`，尤其198行直接 `await self._db("fail", ...)`，随后finally在206行释放槽。180–193的初始取消分支已经保存Task并 `_settle`，普通异常分支未采用相同生命周期。

实际可复现流程：真实SDK返回合法usage=(12,7)，答案为非JSON；网关先正确settle 13 microUSD。`validate_answer` 拒绝答案，进入 `except Exception`。合成线程Event阻塞真实Repository.fail调用的入口，此时取消answer三次。

观察结果：

```json
{"outer_done":true,"slot_free":true,"response_state":"running","totals":[13,0,13,0]}
```

解除Event后实际PG fail才完成，response变failed、账务仍[13,0,13,0]。这证明任务生命周期尚可脱离后台写库；**没有复现漏账、退款、双调用或双计费**。初始取消的同构对照则outer_done=false/slot_free=false，待fail完成才释放。

最小修复：对普通错误分支的fail也创建并保存Task；正常await使用shield，若此时收到CancelledError则 `_settle(cleanup)` 收束再重抛取消，最后才释放槽。可提取同一受控清理helper避免两条异常分支再次分叉；需保持取消传播，不能仅用会吞掉取消的 `_settle` 后当正常错误返回。

独立探针：`test_fail_cleanup_pg.py::test_fail_persistence_retains_owner_until_repeated_cancellation_settles[invalid_answer]`。原始失败在 `fail-cleanup-pg.txt`，前后状态在 `cleanup-invalid_answer.json`；成功对照在 `cleanup-cancel.json`。本轮未改产品或为此弱化断言。

## 冻结与来源

先取hash再运行，前后及各PG子过程均无漂移。完整hash与命令在 `freeze-start.json`、`extra-source-hashes.json`、`execution-receipt.json`。

|源码|本轮SHA256|
|---|---|
|agent_runtime.py|3ebb6927405ed59be1fc1e4585ec9ac8f61c53a4cbb1c669b2c3e96b8b91613d|
|authorized_chat.py|3a45afdd5b675bbfe5bbcceac0652029fe1f255b17a1c27985f3df41a556d19c|
|grounded_chat.py|056dc7a8cbb2ff351197cbbbad38014de682b99152a0c76a8eb9bfebad64c3e2|
|chat_store.py|c97474e314603048c02f60c05f927258d23076738e6938e725b2eec6fa0d8830|
|billing.py|3049a7e63d71f0409ca6fc2c3d78b6ce279add021a15640f8041900aa27ae99e|
|billing_sql/001_billing.sql|1777dc5916355643652cff31346ba3b875a3364c84c00568a2da1b339998535f|
|chat_stream.py|762e6d45ee18a9b75f17f64143deef40f4f12d5270d2ddadecc721a4b0050b4e|
|chat_sql/002_chat_events.sql|a5b5b7da2ad26ddb4d5f1f883a0af0be2bb47ec8b6a28ebf94b99c890ca69170|

已读Hegel `/private/tmp/vka-dev013-sdk/REPORT.md`，其184 SDK+4原R1通过是**作者执行**，本轮没有冒充亲跑184项；实际源码/SDK测试hash与其回执相符。已读Peirce `/private/tmp/vka-dev013-billing/RECEIPT-late-settle.md`，88离线/54PG零skip及四文件冻结为**作者结果**；billing/SQL/PG测试hash与本轮一致。late-settle归属Peirce经主授权返工，非主直接改账本。

主提供的API11、事件7、HTTP25通过及测试夹具修正仅作为主报告接收，本轮未复跑，未作为独立API/UI签收。API routes/models/config及UI仍开发，留下一波。

## 本人实际执行

|阶段|命令入口/日志|结果|
|---|---|---|
|原独立离线，原文件/断言不变|`test_gateway_review.py`；original-offline.txt|15 passed in1.66s|
|原独立PG，原文件/断言不变|原 `run_pg_review.py`；original-pg.txt；pg-2xne4ng9/receipt.json|15 passed in3.26s，0skip|
|新增SDK/gateway/PG关闭、取消、超界、到期组合|run_extended_pg.py；extended-pg.txt；pg-u8r63khr/receipt.json|11 passed in7.31s，0skip|
|新增fail持久化取消两路径|run_fail_cleanup_pg.py；fail-cleanup-pg.txt；pg-2lg082q8/receipt.json|1 passed / 1 failed in2.30s，0skip；失败为R3b|

本轮合计离线15通过；PG分三轮共27通过/1失败。不同阶段与作者结果不得相加为独立用例数。旧失败日志保留，原探针、断言、失败原件hash未变化（execution-receipt.json的original_artifact_drift为空）。旧 `test_gateway_edges.py` 中“断言旧故障存在”的诊断未重跑、未改成通过测试；其旧hook签名也未偷偷改写。原规范性R1/R3/PG失败探针才是本次关闭证据。

实际PG入口均使用：

```sh
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev013-review/run_pg_review.py

env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev013-review/recheck-r13/run_extended_pg.py

env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev013-review/recheck-r13/run_fail_cleanup_pg.py
```

各runner环境限定LC_ALL=C、PYTHONDONTWRITEBYTECODE、no pytest autoload/cache、显式PYTHONPATH；精确pytest子命令及exit code保存在各receipt并汇总execution-receipt.json。独立PG fixture校验自有目录marker、空listen_addresses和实际data_directory，仅新建本目录内0700/Unix-socket-only PG17，每例独立DB，最后实际pg_ctl stop；最终没有残留postmaster.pid。真实SDK只接受MockTransport，默认网络transport/DNS禁止。检索为合成search/resolve，active index/账本/chat/事件为真实PG；未用真实模型、密钥或现有DB。

## 未跑及下一步

未跑全仓库/整套旧PG、API/UI端到端、浏览器、真实供应商、包发布；未声称供应商实际账单。费用为本轮已审核profile的冻结峰值cache-miss单价乘真实SDK响应计数的上界估算。

请主仅修复R3b并给出grounded_chat短冻结hash；届时原R3探针与本次两路径fail探针应保持原断言复验。R1关闭限定上述冻结源码与已测窗口，不代表整个DEV013最终签收。
