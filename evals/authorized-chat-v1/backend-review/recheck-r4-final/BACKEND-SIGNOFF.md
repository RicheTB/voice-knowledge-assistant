# DEV013 本后端范围独立签收

**结论：通过本次冻结后端范围的独立签收。R1、R2、R3/R3b、R4均已关闭；此范围无未关闭P1/P2。** 本结论不等于DEV013整票、UI/浏览器、真实供应商质量或发布包签收。

复核者Meitner / gpt-6-astra high，调用01a1a9ce-8048-7743-be11-489a8dda4642；2026-11-05。仓库只读，证据仅写/private/tmp/vka-dev013-review。

## 本轮亲自执行

- 原 `test_http_cli_pg.py`，未改断言：**6 passed in6.34s，0 failed/skip**。包括撤权和context变化的2项原R4失败探针、真实HTTP严格边界、gapless UTF-8/SSE断线后API实例重启恢复、HTTP超时后取消及迟到结算、真实CLI子进程精确大整数/私有回执。
- 原 `test_sse_late_guard.py`，未改断言：**2 passed in4.62s，0 failed/skip**。覆盖授权真实自然到期与明确删除profile记忆的2项原R4失败探针。
- 合计本轮**8通过、零失败、零跳过**，不是采用主27项测试代替独立执行。

4种背压情形都在started事件实际发送后、生成器继续yield正文前失效。修复后旧流不再发送text；自然到期/删除记忆回执均仅有started事件，新snapshot仍409，模型calls=1。原gapless/restart和CLI对照同时通过，未通过丢弃正常事件换取拒绝路径通过。

R4代码静态核验：预检只决定HTTP状态且数据丢弃；每次查询limit=1，发送headers/前一事件返回后重新PG事务校验；失效使用静态resnapshot提示，不持有DB锁跨网络。关闭证据是原失败探针真实loopback HTTP+PG实跑及此静态核验。

## 冻结绑定与先前关闭证据

- chat_routes.py：`48b19d16ccf2196e3a37ade3fd18edd9d48bae88add87e135cbc787aef1c489b`。
- grounded_chat.py：`9bce50e2969d0138032cbb38b1791dde9ff710998a2df17bf09590a02ce8b56f`；沿用recheck-boundaries的原R3、两路径fail、finish提交前/后取消保持槽的独立通过证据。
- R1/R2其余核心与上一轮一致，沿用recheck-r13的已知usage跨close/cancel/timeout结算、超界冻结跨topic及同usage不同operation独立PG证据。
- 其余API/schema/config/CLI冻结未变；本轮全部22项源文件开始/结束hash无漂移。原探针及旧失败日志/观测原件hash无漂移。完整hash与源码副本见start.json、execution-receipt.json及source/。

原探针固定写入的3个诊断/CLI回执文件，本轮新结果已归档到本目录，旧路径已恢复运行前保存的精确字节；artifact_drift为空。旧失败证据没有被通过结果覆盖或降格。

## 可复现入口与真实执行边界

```sh
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev013-review/recheck-boundaries/run_http_cli_pg.py

env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev013-review/recheck-boundaries/run_sse_late_guard.py
```

原始日志为http-cli-pg.txt、sse-late-guard.txt；准确子命令、执行环境、退出码及PG前后hash汇总execution-receipt.json，并引用本轮自有pg-353gd8oz/receipt.json、pg-_gsnq5d9/receipt.json。真实Uvicorn loopback TCP、真实HTTP client、真实PG，模型为真实SDK+显式MockTransport，无真实密钥/供应商/现有DB。所有自建HTTP线程与PG已停止，无残留postmaster.pid。

主65/2253离线、281PG/4Redis跳过、27路由测试仍属于主证据；本复核未重跑全仓库、整套旧PG、UI/浏览器或包构建发布。脚本chat_fixture只按前轮读取/hash范围记录，未执行其浏览器流程。费用语义仍是冻结审核单价乘合法usage的上界估算，不是供应商实际账单。

后续若冻结源继续改变，按对应hash重新绑定受影响验证；本签收可供主合并本后端范围证据，不能扩展为整个MVP最终验收。
