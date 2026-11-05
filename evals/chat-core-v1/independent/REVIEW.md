# DEV012 独立复核首轮结论：请求修复 R1/R2/R3

最新定向运行：离线 **274 passed / 3 failed in 1.33s**；真实PG **41 passed / 4 failed in 6.60s**。均无skip；源码运行前后SHA一致。未批准本票关闭，待三个问题修复冻结后复验。

可直接复跑：

```sh
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev012-review/run_review.py offline
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev012-review/run_review.py pg
```

PG命令需要本机允许新建PG共享内存；只开本目录私有Unix socket，不接现有库。它包含一次自建集群真实重启。
完整输出：`offline-review.txt`、`pg-review.txt`。确切命令、退出码、前后源码SHA与无真实模型声明：`offline-receipt.json`、`pg-receipt.json`。

仓库只读；仅写本目录。未执行 Git、BM、浏览器、外网或收费调用，未连接已有数据库。
所有输入/输出正文为合成资料。SDK 是实际已安装 Agent/Runner/OpenAI/httpx 链路，供应商响应仅显式 MockTransport。
以下是本复核者实际执行的结果；不把作者报告归入独立实测。

## 已确认、待修复

### R1 / P1：调用前 resolve 等待期间撤销完成，仍进入模型 transport

位置：`packages/core/vka_core/grounded_chat.py`，原行77–86（state/context检查、await resolve、generate）。

真实PG复现：
1. 创建会话和显式profile记忆；调用 answer。
2. 在首次 `SearchService.resolve` 已完成真实查询、尚未返回时用 Event 暂停。
3. 另一个事务成功提交 `delete_memory`（revision递增）或 `cancel`。
4. 释放 resolve；实际SDK仍进入一次 MockTransport，forget情形payload仍含被删的合成记忆。
5. 最终 finish 正确拒绝发布；这不能撤回已经发生的调用。

探针：`pg-tests/test_independent_races_pg.py::test_real_pg_revocation_during_preflight_blocks_dispatch`，forget/cancel两项均实际失败，调用数实际1，期望0。

最小修复：耗时resolve之后、generate之前重新检查response state与context revision，并加入该同步栅栏回归。
这只能修补已确认的等待窗口，不能被宣称为绝对原子撤权保证。DEV013应在同owner/scope锁内完成持久dispatch admission，明确已准入调用与取消/撤权的线性化语义；不要求本票补完整授权/费用账本。

### R2 / P2：取消发生在 begin 已提交、尚未返回，遗留 running response

位置：同文件原行47–52、118–129。

真实PG复现：包装真实repo.begin，原方法已返回（事务已经提交）后暂停包装器；取消answer task；释放包装器。
没有模型调用，实际response仍为running，error_code为null。由于response_id/token只在await返回后赋值，取消清理跳过该response；同会话后续新key会busy，只能显式取消或等300秒过期恢复。

探针：`pg-tests/test_independent_races_pg.py::test_real_pg_cancel_during_committed_begin_is_terminal`，实际失败，期望failed/process_interrupted。

最小修复：为首次begin保存task并shield；取消时等待其最终结果，只对本次created=true的response/token做process_interrupted清理，不再次调用begin，不清理别人的幂等响应。清理结束后再释放本地slot、传播取消。

## 独立实际运行

### R3 / P1：新重放复核仍可在删除后返回旧答案（context.snapshot补齐后已确认）

位置：`grounded_chat.py::_validated_response`，当前行164–196。先读context并检查revision/snapshot，再await引用resolve，返回前没有再次核对context。

复现：先成功回答；第二次相同key触发重放；暂停本次resolve；真实PG提交delete_memory；释放resolve。实际仍返回succeeded旧正文，预期AnswerError(context_changed)，不发生第二次模型调用。

独立PG探针`test_real_pg_forget_during_old_key_revalidation_never_replays_answer`：context.snapshot补齐后实际 **1 failed / 3 deselected in 1.81s**，失败为`DID NOT RAISE AnswerError`。
最小修复：resolve之后、return之前再读context并比较revision/snapshot；保留同步栅栏用例。与R1同属检查顺序问题，但一个影响外发、一个影响交付，需要分别回归。
上面最小复现命令的`-k`换成`old_key`即可只运行此项。

统一解释器：仓库`.venv/bin/python`，Python3.11；`-B`与`PYTHONDONTWRITEBYTECODE=1`避免写仓库字节码，pytest cache关闭，basetemp只在本目录。

最新离线277项=作者四文件255项（核心36、SDK132、存储80、CLI7）+独立22项（核心11、SDK6、CLI5）。失败仅独立核心R1两项/R2一项。
最新PG45项=作者存储36+主集成5+独立4。作者41项全部通过；失败仅独立R1两项/R2一项/R3一项。
PG测试来自当前原件副本，主集成测试逐字复制；存储文件仅将chat_cluster夹具替换成复核者自建cluster，断言未改，以遵守唯一写入目录。由于没有PGTEST_DSN环境，存储重启用例实际调用了自建cluster.restart，不只是重连。
实际通过的PG专项包括同key/不同key并发、跨owner/topic、memory CAS、删除与finish竞争、scope锁后snapshot再验、user/assistant插入故障事务回滚、终态防复活、真实重启。未观察到新增锁序或原子性P1/P2；这不等于穷尽所有时序证明。

以下保留早期执行记录，避免把变化前后次数或作者报告混合累计：

|执行范围|实际结果|边界|
|独立核心11项 + 作者原核心32项|3 failed / 40 passed|R1两项、R2一项；合成仓储/检索/runtime，执行真实核心|
|作者冻结SDK用例|132 passed in 0.91s|本复核者重新执行，真实SDK+MockTransport|
|独立SDK探针|6 passed in 0.83s|已有ambient trace也无span；断连/503/缺usage同key不重调；错误链/日志隐私；单次端点/模型记录|
|独立CLI5项 + 作者CLI7项|12 passed in 0.11s|umask000仍0600；现存/悬空symlink不覆盖；并发写仅一成功；未用DB|
|主PG集成5项 + 独立PG竞态3项|3 failed / 5 passed in 3.23s|新建PG17、真实SearchService/SDK、合成单位向量/MockTransport；R1/R2被真实PG再次确认|

第一次PG尝试被沙箱shmget拒绝，8项setup error，未算运行通过；获得本次隔离PG执行权限后才取得上表真实结果。临时PG只开本目录私有Unix socket，测试后已停止。

核心原件SHA与只读副本：`initial-source-sha256.json`、`initial-source/`；首轮核心回执：`core-run.txt`。

最小独立PG复现命令（需允许新建PG共享内存；不会访问现有DB）：

```sh
cd /private/tmp/vka-dev012-review
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 TMPDIR=/private/tmp/vka-dev012-review \
 PYTHONPATH=/Users/zyb/Desktop/mcp/voice-knowledge-assistant/packages/core \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B -m pytest \
 -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev012-review/pytest-pg-reproduce \
 /private/tmp/vka-dev012-review/pg-tests/test_independent_races_pg.py \
 -k 'preflight or committed_begin' --tb=short
```

CLI复现：上述相同解释器/干净环境，选择`test_independent_cli.py`与仓库`tests/test_chat_cli.py`，basetemp替换为本目录下新路径。
SDK复现：上述相同解释器/干净环境，选择`test_independent_sdk.py`与仓库`tests/test_agent_runtime.py`。

## 未作最终结论

作者尚未整体冻结。新增独立重放并发探针首次运行在context.snapshot契约补齐过程中遇到provider_outcome_unknown，未抵达目标窗口，该次不列为缺陷；补齐后的确定性失败已单列R3。待修复冻结后复验。
主首轮PG原件确为169 passed / 35 skipped；其中存储专项因额外开关跳过，不算独立或作者通过。后续独立定向PG已真实执行36存储专项，结果见顶部，未将早期skip算通过。
静态锁序观察：写操作主要按owner→scope（需要时）→response/会话序列化，finish在同事务更新result与assistant message；相关实际并发/故障注入已在独立36项中通过，静态判断与运行证据仍分别陈述。
SDK未发现新增P1/P2；取消、坏usage、超限和本地拒绝结果都不能推断费用为0。后票授权、预算、unknown账本及网页/恢复不列本票漏实现。
没有真实DeepSeek外呼、在线兼容性或回答质量验收。
