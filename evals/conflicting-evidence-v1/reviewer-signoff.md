# DEV039 独立复核回执

**限定签收。** 作者通知生产端冻结后执行，11 项新增离线检查全部通过。签收范围是两来源候选的保存契约、旧结果兼容及受版本保护的回放。检查时的生产文件、q08 输入和主要探针摘要见 reviewer-freeze.sha256，执行前后匹配。

|边界|方法和观察|
|---|---|
|两来源与语义|直接读 DEV016 run-03 中 q08 的三月、四月公告，两段关于生效月份的原文可以同时成立。模型替身指定新状态，结果只提示核对日期和适用范围，保留两条原引、各自来源/块/版本及精确位置。固定正文、结构化引用、快照、模型和用量经保存边界及 API Answer 往返一致。|
|身份与安全拒绝|将两个不同块改为同一来源，以及把两来源引文改为 NFC 与去空白后相同，均在模型输出校验处报 invalid_model_answer。分别清空 assessment、快照、模型、用量时，保存报 invalid_request，API Answer 拒绝解码。冻结前的模型/用量疑点已关闭。|
|历史兼容|旧 answered 与 insufficient_evidence 均省略 assessment，保存和 API 读取均通过，未补造分类。|
|提交窗口|内存连接记录生产 ChatRepository.finish 的 SQL 参数。当前快照下写入的 JSON 和 assistant 消息全文分别与预期结果、固定正文一致；将资料 revision 前推一版，finish 返回 False，失败码 snapshot_changed，没有消息 INSERT。|
|SSE|内存事件页驱动生产 snapshot、events 仓储和 SSE 路由。从 started 后的游标恢复，两条 text 与 terminal 顺序正确，拼接全文等于快照。在首段后推进资料 revision，只收到 resnapshot 提示，第二段未交付，以原游标重连返回 409 snapshot_changed。|
|静读|SQL 触发器从保存的 answer 分批，研究入口只接受 no_candidates 且 provided_count 为 0。前端对新状态专门检查模型、用量、快照、两条不同身份的引用和固定正文，显示核对提示与各自出处。|

在仓库根执行，使用已有 .venv，禁写字节码。两个命令退出码均为 0，逐项结果分别在 reviewer-run.log 和 reviewer-finish.log。

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B evals/conflicting-evidence-v1/reviewer-probes.py
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B evals/conflicting-evidence-v1/reviewer-finish.py
shasum -a 256 -c evals/conflicting-evidence-v1/reviewer-freeze.sha256
```

未验真实 PG 提交、触发器与并发锁、网络 SSE、浏览器渲染、SDK 或供应商行为、账本和真实语义质量。未重跑检索、q06 主测或旧套件。候选标签不能证明两份资料确实矛盾，也不能决定有效来源。没有执行回滚；如回退写入端，仍须保留已保存新枚举的读取能力。仅写 reviewer-*，未操作 Git、BM、DEV015 或安装依赖。
