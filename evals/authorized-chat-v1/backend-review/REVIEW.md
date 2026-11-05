# DEV013 阶段独立复核报告

最新：[recheck-r4-final/BACKEND-SIGNOFF.md](recheck-r4-final/BACKEND-SIGNOFF.md)。本冻结后端范围独立签收通过；R1～R4均关闭。本轮8项原样真实HTTP/PG/CLI探针全过，旧失败证据仍保留。不是UI、整票或发布签收。

最新边界复验见 [recheck-boundaries/REVIEW.md](recheck-boundaries/REVIEW.md)：R3/R3b已独立关闭；真实HTTP持久SSE在已开流内撤权/到期/忘记后仍发送缓存正文，新增R4/P1未关闭。下方保留各历史阶段。

后续冻结复验见 [recheck-r13/REVIEW-R13.md](recheck-r13/REVIEW-R13.md)：R1已关闭、R2保持关闭，原R3结算窗口已关闭；普通异常分支fail持久化仍有R3b/P2，尚非整票签收。下文保留初轮历史证据。

2026-11-05 11:55 Asia/Shanghai。复核者 Meitner / gpt-6-astra high，调用 01a1a9ce-8048-7743-be11-489a8dda4642。**非最终签收；仍有 R1/P1 与 R3/P2 未关闭。** 仓库只读，产物仅写本目录，未写任务票或 BM。主继续 API/事件开发不受本报告阻断；对外开启聊天前必须修复并复验。

## 当前结论与最小修复

### R1/P1：已经收到合法 usage，SDK 拒绝内容时却丢失费用回执（未关闭）

定位 `packages/core/vka_core/agent_runtime.py:176–206`、`_BoundedTransport` request-id 检查、`generate()` 静态异常转换；网关调用处 `authorized_chat.py`。

真实 Agents SDK + httpx.MockTransport 返回 HTTP200、严格整数 usage，随后触发 finish_reason=length、completion_tokens 超输出上限、refusal 或非法 request-id。SDK 静态错误没有携带已验证 usage，网关只执行 mark_unknown。内容拒绝本身正确，费用处理错误。

独立真实 PG 重现：预留 315802 microUSD；usage=(12,7) 和 (12,1025) 两种情况都保存 unknown、input/output/actual=null，账户未冻结。按冻结单价应分别记上界估算 13、1234 microUSD；第二种输出 token 超过冻结边界，应保留真实计数并冻结 owner。现状不是退款或计零，而是已知费用无法入账、超界冻结未执行。

最小修复：先提取并严格校验 usage，再独立校验输出内容；通过只含非秘密计数的结构化回执/静态异常属性跨 SDK 错误传给网关。网关无论正常内容或内容拒绝，都先 shield 结算已知计数，再返回安全错误；usage 缺失/不合法继续 unknown。不能靠放宽内容限制解决。还应覆盖收齐 usage 后 response.aclose/取消的窗口。

复现：`test_gateway_review.py::test_known_wire_usage_survives_output_rejection`（4种）；`test_ledger_pg_review.py::test_gateway_known_usage_rejection_is_settled_real_pg`（2种、真实 PG）。原始失败断言没有降格。

### R3/P2：重复取消使 answer 提前完成并释放本地槽（未关闭）

定位 `grounded_chat.py:133–135` 的 wait_for 子任务生命周期，及 168–193 的取消清理/释放。已知 usage 的 settle 被线程 Event 阻塞，连续三次 cancel 外层 answer：外层已完成，本地槽可以重新获取，而账本仍 dispatching、settlement 尚未完成。解除 Event 后后台生成子任务才结算成功。直接取消 `_generate` 的对照保持等待，定位在外层 wait_for/单次 shield 清理，而非 `_generate._settle` 本身。

最小修复：外层保存生成 task；取消后明确取消子任务并通过循环 shield 的 `_settle` 收束；保存 fail 清理 task 并同样收束，最后再释放槽。不能只在内层 shield 结算而外层不再拥有子任务。

证据：`cancellation-observation.json`；`test_gateway_review.py::test_repeated_cancel_waits_for_known_usage_settlement` 失败；`test_gateway_edges.py` 的诊断与直接调用对照通过。**只证明本地并发槽过早释放，没有证明预算退款、双调用或双计费；最终预算在本探针中仍正确结算。**

### R2/P2：不同 operation 同 usage 的 receipt_key 碰撞（本轮增量已关闭）

初始 `authorized_chat.py` 仅 hash usage/request_id，缺省 request_id=None 时两个 operation 得到同 key，真实 `_receipt(owner,key)` 拒绝第二笔。初始合成账本探针已确认，原件见 REVIEW-INITIAL.md 与 independent-initial.txt。

主随后在 key 中加入 operation_id。当前增量真实 PG + 真实 SDK + MockTransport 两次请求、相同 usage、均无 request-id：两个 operation 各 settled 13 microUSD，owner/topic 总计26、reserved=0。对应 `test_gateway_two_equal_usages_are_two_settlements_real_pg` 实际通过；不是仅静态认定关闭。

## 账本 A 与 finish 接线独立结果

独立真实 PG 当前 15 项：**13 passed / 2 failed / 0 skipped**。2失败全部为 R1 的两种返回；本轮未发现新增账本原子性缺陷。13通过覆盖：

- R2 修复后两次真实 SDK 调用分别记账；owner 跨 topic 的并发 admit 与 settle 交错，spent=8/reserved=20，另一次准入预算拒绝，没有超分配。
- 原月 unknown → 撤权 → 更新价格 → 人工核账：原月记旧价8，当前月月度为0，topic跨月累计8，旧授权结果不可发布，准确重放不重复计费。
- unknown 上“按已知 usage 结算”与“证明未计费释放”并发竞争：只有一项完成，另一项冲突，恰好一条审计回执，预留只释放一次。
- recover 只处理本 owner、保留完整预留；跨 owner 核账被拒绝、跨 topic 查询不可见；重复 admit 不返回 dispatch token、不重新创建操作。
- Peirce 经主授权返工的 unknown late settle：错误 token 拒绝且余额不变，原 dispatch token 的真实 usage 可结算，准确重放幂等。
- release_proven_unbilled 的审计 INSERT 故障：状态及全部余额一起回滚，unknown/原预留保持。
- 主新接线 `AuthorizedChatRepository.finish` 真正走 PG：无 operation 的 model_id 非空或非零 usage 均拒绝；只有 model_id=null、零usage、无引用的本地 insufficient_evidence 可以成功。有 operation 时有效 settled 可发布；unknown/过期/撤权不能发布，记账不因拒绝发布而回退。

scope/价格审核另有初轮真实 SDK 离线探针：缺 grant、数据 scope 缺失、不同模型、端点、价格、price_version 均零请求/零准入。仅 deepseek-flash/deepseek-v4-pro 有审核 profile，无隐式授权/预算/模型。使用本轮批准的 2**20 context 上界及冻结峰值 cache-miss 单价；本复核不外呼查价，不声称供应商实际账单。

## 作者证据与源码版本分开

已读作者 `/private/tmp/vka-dev013-billing/RECEIPT.md`：88离线、51自建PG、0skip，**这些是作者结果，不冒称本人执行**。我没有再跑整套旧PG、作者51项或仓库全量，采用独立组合序列补交互边界。

作者冻结 billing.py 为 c67d0b994acf035edc0c3261c59e37d3540aec201945a99d22e2b279f9ccd5b6；本次 PG 开始前主增量已成为 3049a7e63d71f0409ca6fc2c3d78b6ce279add021a15640f8041900aa27ae99e，允许 unknown 接收带原 token 的 late settle。作者回执“普通settle拒绝unknown”的描述已经过时，须在主集成票补充契约与新证据。旧51通过不能自动算新hash的全量签收。本轮独立验证了新的 late-settle 行为；其与人工release并发的更细竞态建议纳入冻结验收。

各测试阶段输入 hash 在 receipt 中，阶段内均无漂移；初轮与增量之间的源变化明确分开。`source-initial/`、`source-pg-reviewed/` 保存相应审查源码，`review-close-receipt.json` 核对最终读取与最近PG输入及自建集群已停止。未审查用户/主随后新增的 UI/API/事件实现。

最终读取的 `tests/integration/test_billing_pg.py` 也已由作者回执中的 48a7bd72a91009e9fd9360685543a4af8e612981d178c3060d51525a55ad5cf7 变为 10033b5e3892a454449c6db9cd206d2e9baa8a2d839a898c5815bfec089d0d8a；本轮未重跑该作者测试文件。billing SQL 与 test_billing.py 的最终hash仍与作者回执一致。主应补录这两文件增量的负责人/契约和实跑证据。

## 实际命令、失败过程与结果

初轮命令与环境详见 `execution-receipt.json`、`edges-receipt.json`；均 .venv Python3.11、-B、PYTHONDONTWRITEBYTECODE=1、no:cacheprovider、禁第三方pytest自动加载，临时文件仅本目录。shell环境清空，SDK仅 MockTransport；无真实密钥/供应商网络。

|日志|实际结果|归属|
|---|---|---|
|independent-initial.txt|9 passed / 6 failed|本人；4个R1、1个R2、1个R3|
|repository-targeted.txt|161 passed|本人；初始网关/SDK/独立核心/取消定向集|
|edges.txt|9 passed|本人；1项确认R3故障的诊断，不算修复通过；1项内层取消对照、7项合成SQL finish检查|
|pg-initial.txt|initdb失败、未收集测试|沙箱 shmget 不允许；不是skip/pass|
|pg-authorized.txt|PG启动失败、未收集测试|通过执行权限审查后 initdb 成功，启动因缺LC_ALL失败；临时runner修正为LC_ALL=C|
|pg-locale-fixed.txt|4 passed / 4 failed|本人首轮真实PG；2个R1、1个探针上月构造错误、1个旧unknown状态机预期，后二者不计产品缺陷|
|pg-incremental.txt|13 passed / 2 failed / 0 skipped|本人增量真实PG；修正上述两个探针条件，新增7个真实finish检查；余2失败均R1|

PG实际入口（末轮日志为 pg-incremental.txt）：

```sh
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev013-review/run_pg_review.py
```

runner只在本目录创建独占0700目录、Unix socket、空 listen_addresses 的 PG17，fixture同时核验 data_directory 与 socket 路径，每例创建独立合成DB并删除，finally实际 pg_ctl fast stop。使用已有PG17/pgvector，不安装依赖、不访问现有DB。准确内部命令、时间、退出码、环境及SHA256见 `pg-e336396p/receipt.json`。首次两轮失败日志全部保留，未用后续通过覆盖。

## 返工归属与复验等待

主后续明确：late-settle 增量是 Peirce 经主授权返工，并非主直接修改账本；上文“主增量”指主协调集成。任务票及 BM 参与记录由主统一维护。R1/R3 仍未关闭，R2 已独立 PG 验证。SDK 作者仅修改 agent_runtime.py 与 tests/test_agent_runtime.py；主负责 grounded_chat 外层生成任务收束及网关消费异常 usage。本复核者保持仓库只读，等待明确冻结通知，不重跑漂移源码；旧探针、原断言及失败原件保持，不降格。

## 未跑与下一轮

未跑整套旧PG/全量仓库、真实DeepSeek质量或端点、浏览器、打包发布、API/事件/UI；没有真实账单。尚未复验任何R1/R3修复。最终冻结后再按hash复核这些修复及其新增SDK/PG证据，不提前签收DEV013。

通知主：尝试 send_message_to_thread 被工具以“不能向 native ancestor 发送”拒绝；当前未暴露 native collaboration messaging。该限制不是自动审批拒绝。本报告通过本次最终回执返回主，不虚称另发消息成功。
