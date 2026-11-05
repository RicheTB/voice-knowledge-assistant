# DEV012 R1/R2/R3 修复后独立复验

结论：原报告R1/P1、R2/P2、R3/P1的确定性复现窗口均已修复，原独立断言没有放宽。可以将原同步栅栏探针纳入仓库回归。
本报告与首轮`REVIEW.md`分列；初轮失败日志`offline-review.txt`、`pg-review.txt`及其receipt均未覆盖。

## 本复核者实际执行

|范围|修复前|修复后|
|同一DEV012离线定向集合，277项|274 passed / 3 failed|**277 passed in 1.42s**|
|同一自建PG定向集合，45项|41 passed / 4 failed|**45 passed in 6.31s**|
|新增取消清理语义探针|此前未执行|**2 passed in 0.07s**|

没有skip；两轮主定向集合源码在运行前后SHA一致。PG仅使用本目录新建Unix-socket-only集群，未访问现有DB，包含自建集群真实重启；所有模型响应仍仅MockTransport，没有外网或真实DeepSeek调用。

确切命令：

```sh
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev012-review/run_review.py offline fix-r123
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev012-review/run_review.py pg fix-r123
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 PYTHONPATH=/Users/zyb/Desktop/mcp/voice-knowledge-assistant/packages/core \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B -m pytest \
 -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev012-review/pytest-settle \
 /private/tmp/vka-dev012-review/test_cancel_settle.py --tb=short
```

PG命令经本次隔离集群执行权限运行，普通沙箱仍可能被shmget限制。全部写入仅在本目录。
完整输出与前后SHA：`offline-fix-r123-review.txt`、`offline-fix-r123-receipt.json`、`pg-fix-r123-review.txt`、`pg-fix-r123-receipt.json`。

## 与修复的语义对齐

- R1：保留首次resolve的真实同步栅栏，forget/cancel在释放栅栏前提交；修复后两种情况都没有进入runtime/SDK transport，结果无正文。并非把“最终不落库”误作“没有调用”。
- R2：真实begin先提交再暂停包装器；取消task后让其处理一次取消，再释放线程。修复后await task仍传播CancelledError，而response已经failed/process_interrupted；没有模型调用。`_begin`只清理created=true的本次response/token。
- R3：先成功回答，再让旧key重放暂停在resolve；删除memory提交后释放。修复后抛出context_changed，未交付旧答案，也未再次调用模型。
- 新增`test_cancel_settle.py`：第一次取消发生在begin等待，第二次取消发生在fail清理等待；两个等待窗口slot均保持占用，清理完成后释放。另一个用例确认created=false时不调用fail，不改变其他写者的running response。

可以复制纳入仓库的测试：`test_independent_core.py`（原11项）、`pg-tests/test_independent_races_pg.py`（原4项真实PG竞态）、`test_cancel_settle.py`（新增2项）。只需调整导入及fixture。
真实PG竞态依赖`test_grounded_chat_pg.setup/runtime`；纳入主仓库后应使用已有pg_dsn隔离fixture，不复制本复核目录专用conftest。保留Event与try/finally释放逻辑、实际transport计数、begin提交后才设event，以及取消后给协程处理取消再释放线程的顺序；不能删改这些关键时序来让测试通过。

## 剩余边界

这些修复关闭已确认的等待窗口；多次读取并非事务化外发准入。DEV013仍需owner/scope锁内的持久dispatch admission，定义取消/撤权与已经准入调用的线性化语义及unknown费用状态。此项按原任务边界保留，不把授权/账本/网页漏列为本票新缺陷。
收到通知的SDK thinking/endpoint兼容增量尚未审查，本次SDK通过结果不能覆盖尚未落盘/冻结的新配置，也不代表真实模型在线兼容性或质量验收。
