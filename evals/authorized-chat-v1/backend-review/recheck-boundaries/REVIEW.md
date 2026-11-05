# DEV013 独立复核：R3b关闭，HTTP持久SSE新增R4/P1

2026-11-05。Meitner / gpt-6-astra high，调用01a1a9ce-8048-7743-be11-489a8dda4642。仓库只读；所有探针、日志、PG集群及CLI回执仅在原复核目录。**不最终签收整票：新增R4/P1须修复。**

## 结论

- R3/R3b在本次grounded_chat冻结hash **9bce50e2969d0138032cbb38b1791dde9ff710998a2df17bf09590a02ce8b56f** 上关闭。原R3结算等待探针、原两条fail清理路径未修改断言，全部通过；新增finish写线程在提交前/提交后等待确认时取消也保持槽，写库结束才传播取消，已成功结果按原key可恢复，不二次调用或计费。
- R1/R2沿用前轮独立关闭证据，本轮其相关源码hash没有变化；未把主65/2253离线、281PG/4Redis skip当成本人执行。
- 真实loopback HTTP、SDK MockTransport、真实PG联合验证确认：严格请求/auth/scope拒绝、应用进程内实例重启后的SSE游标恢复、UTF-8批次、HTTP超时后按原key取消及迟到费用、CLI实际子进程精确整数/0600回执均通过。
- **R4/P1：已经打开的SSE在撤权、上下文变化、自然到期或明确忘记后，仍发送同页缓存中的尚未发送正文。** 不是重连首次查询漏guard；是同一打开流在两个yield之间未重验。

## R4/P1复现、影响和最小修复

定位 `apps/api/vka_api/chat_routes.py:271–283`：first/page在短PG事务中读取最多64事件且校验授权/上下文，随后 `for event in result["events"]` 无条件逐个yield。两次yield之间可以经历发送背压；已读入内存的后续文本不会再调用 `_current`/result_guard。`result["done"]` 为true时甚至直接结束，不会再触发下一页检查。

独立复现使用真实Uvicorn loopback TCP、真实HTTP client、真实PG、实际SDK+MockTransport。仅在外层ASGI send中加入同步栅栏：先真正发出started事件，然后暂停返回send，**生成器尚未恢复到任何text事件的yield**。此时另一个HTTP请求撤权/改变记忆/删除profile记忆，或等待真实2秒授权自然到期。新snapshot已409，说明存储guard正确识别失效；解除背压后旧流却继续返回text及succeeded terminal。

|变更|新的snapshot|旧已开流实际发送|
|---|---|---|
|POST model-policy/revoke完成|409|started → text正文 → succeeded terminal|
|POST memories改变context revision|409|同上|
|真实时钟自然到期，revision 1→1|409 authorization_changed|同上|
|明确POST memories/delete，revision 2→3|409 context_changed|同上|

原始数据见 `sse-natural_expiry.json`、`sse-delete_profile_memory.json`；均calls=1，正文是合成“项目资料由PostgreSQL保存。”。首轮名为forget的参数实际是新增记忆导致context变化；后补delete_profile_memory用例才是明确删除，已分别记账，未混称。

本问题违反docs/authorized-chat.md中“中途版本失效只关闭流要求重新读取，不泄露旧正文”的交付边界。这里不要求收回网络上已经发出的字节；缺陷仅针对撤权/忘记已提交后，生成器**新yield**的正文。没有发现新增供应商请求、重复计费或预算退款。

最小修复：每个尚未发送的文本批次（包括首个text）交付前重新执行当前授权/上下文/snapshot guard；可每次取一条经当前事务校验的事件，避免整页跨yield复用。若失效，丢弃页内所有未发送正文，保持最后已发送cursor，发静态resnapshot提示并结束。不要持有owner/scope数据库锁跨网络发送，不要重新生成模型答案。修复后必须原样重跑本轮4个背压/撤权探针，以及重启重连/gapless对照。

复现脚本：

- `test_http_cli_pg.py::test_open_sse_revalidates_before_text_after_authority_changes[revoke]`
- 同函数 `[forget]`（context变更）。
- `test_sse_late_guard.py::test_no_new_text_is_emitted_after_expiry_or_explicit_forget[natural_expiry]`
- 同函数 `[delete_profile_memory]`。

## 本人实际执行与证据

|阶段|本人结果|日志/回执|
|---|---|---|
|原R3离线单项|1 passed in1.31s|r3-offline.txt|
|原两路径fail + 新finish两路径PG|4 passed in2.91s，0skip|ownership-pg.txt；pg-1phueowy/receipt.json|
|真实HTTP/SSE/CLI联合|4 passed / 2 failed in6.42s，0skip|http-cli-pg.txt；pg-b4vyl5km/receipt.json|
|SSE真实到期/明确忘记背压对照|2 failed in4.73s，0skip|sse-late-guard.txt；pg-anwrgu2n/receipt.json|

四个失败均为同一R4缺陷的独立条件，不是四个不同漏洞。所有原断言保持，无xfail/skip；所有失败原始日志保留。

实际入口（详细pytest参数、环境、时间、exit code汇总execution-receipt.json）：

```sh
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev013-review/recheck-boundaries/run_ownership_pg.py

env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev013-review/recheck-boundaries/run_http_cli_pg.py

env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev013-review/recheck-boundaries/run_sse_late_guard.py
```

实际HTTP用Uvicorn线程及随机127.0.0.1端口，不是TestClient/ASGITransport；全部HTTP server正常停止。PG用已有PG17/pgvector、独占0700目录/Unix socket、listen_addresses=''，验证marker/data_directory后每例新建DB，finally实际pg_ctl停止。无现有DB、真实密钥或真实模型访问。外部DNS/非loopback Python连接、默认异步HTTP transport被探针禁止；模型只用显式MockTransport。CLI子进程环境清空，只有指向本次自建库的显式DSN，cwd为本目录内临时子目录，不读仓库.env。

原fail探针内部写死了上一轮cleanup JSON路径，重跑会更新该诊断；本轮已将新观测复制至本目录，并按前轮保留失败日志/已记录观测恢复旧失败JSON原值。详见diagnostic-output-note.txt。旧probe代码/断言、旧fail-cleanup-pg.txt及初轮失败日志未改。当前新 `cleanup-invalid_answer.json` 显示outer_done=false、slot_free=false，最终failed/账务13，正是R3b关闭证据。

## 已通过边界的具体范围

HTTP：错误Bearer401、错误Origin/Host403、JSON重复key400、客户端owner字段422、重复query400、POST夹带query400、未知owner query400；均无供应商调用、无operation写入，no-store有效，公开config无key。跨topic读取会话404；OpenAPI /v1明确Bearer安全声明。

持久SSE：合成中文/emoji长答案，读取started和首text后断线；关闭并重建API实例、复用同一自有PG；以原cursor取余事件，stream_seq连续、batch_seq连续、每批UTF-8<=1024字节、重建正文完全一致，terminal后无重复事件。by-key恢复不重发模型。跨response/generation/超前/前导零cursor均409。这里只是API实例重启，不冒称本轮PG进程重启验证。

HTTP超时/取消：客户端超时后供应商Mock仍等待，按原key读running并显式cancel；合法usage迟到仍settled78/reserved0，response保持cancelled，再POST同key只恢复结果，calls始终1。

CLI：实际python -m vka_core.billing_cli / chat_cli子进程。未指定模型policy-put失败且无默认grant；明确flash后成功；已有输出拒绝且owner版本不变；输出0600，无stdout/DSN泄漏。unknown人工核账input=2**53+1准确保存在JSON，冻结价ceil计算使用Python整数、超界冻结，不受浏览器安全整数限制；history回执同样0600。实际参数/exit code/静态stderr见cli-commands.json。未在本轮模拟CLI已提交后回执写失败的code3，不能将原仓库mock用例当此项真实PG证据。

## Hash、归属及未跑

本轮开始和结束hash无漂移。核心除grounded_chat外与前轮一致；API/schema/config/CLI边界hash和快照分别保存core-start.json、boundary-start.json、billing-cli-start.json、source/，结束核对在execution-receipt.json。R4对应chat_routes.py hash **b60f822c8c75c741627d23abc50d44a83bec748a4cc45eb6dbc3072f3bcb69eb**。

主报告的65相关回归、2253离线（首轮sandbox monitor19失败另存）、281PG/4专用Redis skip是主证据，本复核者没有重跑或代签。Hegel/Peirce前轮证据归属保持。本轮不重复主API11/事件7/HTTP25集合，使用独立真实socket组合探针。

未跑UI/浏览器/前端、整仓全量、真实供应商、完整包/发布或完整MVP；scripts/chat_fixture.py仅读取并记hash，未启动其浏览器fixture。未重跑R1全集，依冻结hash沿用上轮关闭证据。当前需要主修复R4并提供短冻结；用户未要求且本轮不做DEV013最终整票签收。
