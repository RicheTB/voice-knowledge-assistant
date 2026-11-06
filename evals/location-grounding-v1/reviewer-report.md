# DEV038 独立复核回执

结论：暂不签收。冻结后仅新增运行三个合成离线反例，2 通过、1 失败；未运行任何旧套件。失败已在当前对话即时回执，未向其他聊天或外部系统发送消息。

## 实质缺陷 R1：跨句引号丢失归属（P1，待修复）

位置：`packages/core/vka_core/location_grounding.py:17–28`。按句号切分后，每句独立入 supported，未检查该位置仍处于由更早句子打开的引号内。外层“待核实传言”与归属范围因此丢失。

精确合成原文：

> 核查公告：以下是待核实传言：“前一段待核实。青禾馆位于北城。”公告未确认上述传言。

模型答案：`青禾馆位于北城。`；仅引用相同位置句（字符 22–30，左闭右开），ID/版本/位置校验均通过。

预期：`insufficient_evidence/location_unverified`、空引用、固定说明。

实际：`answered/citations_validated`、保留一条引用。这与任务票“保留归属；疑义保守拒答；独立原句”的要求冲突。无须伪造引用或修改证据 ID 即可复现。建议在原始片段中保留跨句引号的范围，范围/归属无法证明时保守拒答；复核者没有修改产品代码。

## 精确动态范围

入口仅为生产 `build_prompt → validate_answer → assess_evidence(evidence=bundle.evidence)`，未调用服务、SDK、PG、HTTP、浏览器或真实模型。

|新探针|结果|
|---|---|
|跨片段引用挪用：句子存在于未引用片段，仅引用无关片段|通过，location_unverified / count=2|
|两条位置断言，只引用覆盖第一句，第二句仅存在于未引用片段|通过，location_unverified / count=2|
|跨句引号中的待核实传言，去掉归属当作确定地点|失败，错误地 citations_validated / count=1|

没有重复主的火星 fixture、逐字正例、否定/不完整截短/普通概括，也没有运行前端作者用例。预备的历史恢复动态用例没有运行：本轮发现实质缺陷后保持三反例的小范围，历史影响仅静态核对，不冒充动态通过。

唯一测试命令（仓库根目录）：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=packages/core:apps/api .venv/bin/python -B evals/location-grounding-v1/reviewer-boundaries.py > evals/location-grounding-v1/reviewer-boundaries.log 2>&1
```

退出码 1，来自第三个反例断言不符；前两个通过。使用既有 `.venv/bin/python`，未通过 uv 同步或安装。输入、实际结果及 13 个生产接点的运行前/后 SHA-256 保存在 `reviewer-boundaries.json`；本次运行前后全部一致，`stable=true`。

关键产品 SHA-256：

- location_grounding.py：`5449cdd5ce3859e45cf20fb2bf288566b8897e25deabb73cf7d6a424d91995d0`
- chat_contracts.py：`92cf9b6d68c1e87e7e770b7acce6f744eee475db41a0bbc1ad451e60f889c760`
- grounded_chat.py：`285a2c754d532edaee482c67f6333413bd1bf58421f2eb013aeebfb4d9eeca76`
- API chat_models.py：`1546a0c20d7ed6e2b8839628b4ffcddde799202d44fa4c9b992eca822276929d`
- client chat-contracts.ts：`d63f27b57a4871a8955c8715697fa6410a21924418464f5f866a5e4e8b32ba0f`

## 冻结后的静态影响结论

- 历史：新规则在 assess_evidence，仅新生成路径调用；旧 key 的 _validated_response 与 ChatStreamRepository 仅校验元数据和原有失效条件。缺省/null assessment 不回填，旧 citations_validated 不重新语义分类。未动态测试历史恢复。
- 用量/模型/计费：新转换只改 status/answer/citations/assessment；服务随后沿既有路径填充 usage/model_id。AuthorizedChatService._generate 在内容校验之前结算已知用量；finish guard 沿用。未动态验证真实费用或 billing operation。
- SSE：新 outcome 已加入 core reader 与 API Literal；客户端 decoder 认固定说明、正 count、拒答、空引用。SQL chat002 的触发器从最终 result.answer 生成文本事件，文本/状态协议未扩展。原 context/snapshot/授权重验仍在。未动态测试 SSE HTTP 或 PG 事务，不声称事件端到端验证通过。
- 自动补采：ResearchRepository.trigger_connected 仍精确要求 `{outcome: no_candidates, provided_count: 0}`，新 outcome 正 count 不满足；无新增重试、换商入口。仅静态确认，未执行队列/研究/外呼。
- 回滚：应保留 core validate_evidence_assessment、API Literal、客户端 decoder 的 location_unverified 读取兼容，再撤 assess_evidence 中的新生成分支与服务 evidence 接线；不回填/删除历史、账本或事件。未执行回滚。读取时 docs/chat-core.md 等尚未出现 DEV038 更新，由主完成文档；任务票已明确兼容回滚原则。

## 写入与明确限制

仅写 `evals/location-grounding-v1/reviewer-*`。已读规范与冻结前接点详见 reviewer-static.md；该文件保留冻结前事实，本文为冻结后结论。测试脚本运行后仅删除一个未使用 import，未改变探针逻辑；未因此重跑已得结果。最终脚本与日志摘要见 reviewer-artifact-hashes.json。

未运行：已通过旧套件、关系查询、PG、browser、真实 HTTP/SSE、外呼、SDK模型、安装、Git/BM、DEV015、前端测试、类型/包检查、真实账本、回滚执行。没有修改任务票、共享文档或产品文件。任务票中的基线提交仅引述，未通过 Git 核实。本报告只适用于记录的输入文件 hash；产品修复后须以新 hash 对 R1 定点复核，不应为此重跑旧套件。
