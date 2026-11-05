# DEV013 网关初审（非最终签收）

独立复核者：当前调用 01a1a9ce-8048-7743-be11-489a8dda4642（任务派发记录中的 gpt-6-astra high）。仓库只读，所有产物在本目录；基线 HEAD 2d05ad875ea5b7bd3c16c548cb35a0f2e43c8995，审查工作树增量。2026-11-05。

已读 AGENTS v0.3.0、CONTRIBUTING v0.4.0、README、ARCHITECTURE、DEV013 任务与 DEV012 FINAL-SIGNOFF。遵从只读写集，不修改仓库/任务票/BM，由主汇总参与记录。

## 已确认问题

1. **R1/P1：SDK 内容拒绝丢失已知 usage，绕过自动结算及超界冻结。** `agent_runtime.py:176` 已严格解析计数和 total，却在 184–206 行对 overrun/length/refusal 等抛不带 usage 的静态错误；request-id 格式检查也有相同结果。真实 SDK + MockTransport 接入实际 AuthorizedChatService 后，合法 usage=(12,7) 或 (12,1025) 均变成 unknown，settle 调用为零。不是按 0 退款：全额占用仍保留，但已知费用未入账，尤其超界时无法执行账本冻结。最小修复：严格 usage 与答案/输出合规分别处理，将非秘密计数回执跨静态异常传到网关，在拒绝内容前完成 shield 结算；不得放宽拒绝无效内容。需要覆盖取消发生于收齐/解析 usage 后的窗口。

2. **R2/P2：receipt_key 未绑定 operation，不同合法调用发生账务键碰撞。** `authorized_chat.py:90–103` 仅 hash input/output/request_id；缺省 request_id=None 是 SDK 正式支持的成功路径。两次不同 operation 同 usage 产生相同 owner-wide key，真实 `BillingRepository._receipt` 抛 idempotency_conflict。第二笔已调用模型却不能自动结算、变 unknown；前一笔不重复计费。最小修复：幂等键加入 operation_id 或直接以 operation_id 为稳定键，usage 留作冲突校验内容。

3. **R3/P2：answer 层重复取消提前释放本地并发槽。** `grounded_chat.py:133–135` 的 wait_for 子任务未被保存/最终收束，外层重复 cancel 可打断等待，走 168–179 的单次 shield 后从 finally 释放槽。同步阻塞 settle，连发三次 cancel：outer_done=true，slot_free=true，账本仍 dispatching、settlements=[]。解除阻塞后后台子任务才 settled。直接调用 _generate 的同样重复取消保持等待，定位是 answer/wait_for 生命周期。最小修复：保留生成 task，取消时发出取消请求后用反复 shield 的 _settle 收束；fail 清理也使用保存 task + _settle，最后释放槽。**不是预算退款，也没有复现双计费或真实收费重发。** 观测见 cancellation-observation.json。

## 通过与待接线

- 实际 SDK + MockTransport：无授权/不匹配模型、端点、价格、版本或缺 profile memory scope 均零外发；合法 usage + 非 JSON 答案先结算再失败；usage 缺失保留 unknown，同 key 不重发；单次在途取消保留 unknown。
- 实际 ChatRepository.finish + BillingRepository.guard_result，合成 SQL 行（非 PG）：hook 在 owner/scope/response/deadline 之后、成功写入/assistant message 之前；settled 当前有效 grant 允许，unknown/dispatching/released/revoked/版本改变/过期禁止。
- 当前基础 BillingRepository 未 override _finish_guard，主明确将通过 AuthorizedRepository 接 result 并拒绝 model_id 非空而无 operation。API 未开放，此项为待接线检查点，**不将基础类默认 hook 当已交付漏洞**。
- 两种 profile 与 2**20 上界使用本轮已批准的冻结值；本复核没有重新外呼查价。费用只能称冻结峰值 cache-miss 单价乘真实 usage 的上界估算，不是供应商实际账单。

## 实际命令与结果

完整命令、隔离环境、前后 SHA256 在 execution-receipt.json 和 edges-receipt.json；首次两轮测试的九项输入文件 hash 全部前后一致。执行包装命令为：

```sh
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B /private/tmp/vka-dev013-review/run_review.py
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B /private/tmp/vka-dev013-review/run_edges.py
```

- independent-initial.txt：15项，9 passed / 6 failed；4失败属R1，1属R2，1属R3。断言未降格 xfail。
- repository-targeted.txt：仓库授权网关/SDK/独立核心/取消测试 161 passed。
- edges.txt：9 passed；其中1项诊断断言确认R3故障存在，**不表示修复通过**；1项直接 _generate 取消对照、7项 finish hook 合成行检查。
- 无网络（socket/default transport 被禁止）、无真实 key、无现有 DB。未跑整套旧 PG、全量回归、浏览器/真实供应商/打包发布。账本真实 PG 独立增量按后续指令继续。

通知主尝试：send_message_to_thread 返回工具限制“cannot send to your native ancestor”，未发送成功；当前没有可用 native collaboration messaging 工具。通过最终回执向主返回报告，不声称消息已送达。
