# DEV038 最终独立签收

结论：在用户指定的本次增量复核范围内签收通过，原 R1 关闭。主负责整票集成与其余验收。原 reviewer-report.md 的“暂不签收”是修复前历史结论，原文及失败证据全部保留；本文件给出修复后的最终结论。

## 本次仅运行两个检查

生产入口仍为 `build_prompt → validate_answer → assess_evidence(evidence=bundle.evidence)`。使用既有 CPython 3.11.16 和合成资料，无安装或外呼。

1. **原 R1 原样重跑：通过。** 从原 reviewer-boundaries.json 精确读取失败输入，原文为 `核查公告：以下是待核实传言：“前一段待核实。青禾馆位于北城。”公告未确认上述传言。`，答案仍仅 `青禾馆位于北城。`，引用仍仅该位置句，字符范围 22–30。修复后返回 `status=insufficient_evidence`、`outcome=location_unverified`、`provided_count=1`、`citations=[]`，答案为契约固定说明。
2. **完整保留归属的通过对照：通过。** 答案与引用均完整保留上述原文，包括“待核实传言”和“公告未确认上述传言”，一条引用覆盖字符 0–41。返回 `status=answered`、`outcome=citations_validated`、`provided_count=1`，原文及归属未丢失。

没有执行前两条无关已过用例，也没有重跑旧脚本的 main()。新脚本只导入其 classify / hashes 纯辅助函数，两个实际输入与输出完整记录在 reviewer-r1-recheck.json / reviewer-r1-recheck.log。

唯一测试命令（仓库根目录）：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=packages/core:apps/api .venv/bin/python -B evals/location-grounding-v1/reviewer-r1-recheck.py > evals/location-grounding-v1/reviewer-r1-recheck.log 2>&1
```

退出码 **0**；**2/2 通过**；运行前后 13 个生产接点 SHA-256 一致，`stable=true`。

## 代码与证据绑定

修复后的 `packages/core/vka_core/location_grounding.py` SHA-256：

`fadfbcdc2359a5b0af37e09ea64c67ee168bffbc2cffa22a9f22699c5bce95a1`

修复前对应 SHA-256：

`5449cdd5ce3859e45cf20fb2bf288566b8897e25deabb73cf7d6a424d91995d0`

13 个观察接点中仅此文件相较首次复核发生变化；其他 12 个接点（core contracts/service/accounting/store/stream/research、SQL event trigger、API models/routes、client contracts/stream/panel）hash 未变。完整运行前后 hash 见 reviewer-r1-recheck.json。

新实现静态读取确认：按精确 source_id/version_sha256 组合，只拼接自位置 0 起连续且重叠一致的已提供前缀；句子解析使用配对引号/括号栈，嵌套范围中的句末符不结束外层句子，未闭合或不匹配范围不作为完整独立原句。因此本次 R1 的内层位置句不再单独获得支持，完整保留归属的外层句仍能通过。此处是静态判断，不声称额外动态枚举所有引号、括号、缺口或截断变体。

原 reviewer-artifact-hashes.json 所列五项文件逐一核验，均与原 SHA-256 相同，`original_artifacts_unchanged=true`：reviewer-static.md、reviewer-boundaries.py、reviewer-boundaries.json、reviewer-boundaries.log、reviewer-report.md。原失败日志、原 2 通过 / 1 失败结果及原报告未覆盖。新产物摘要单独保存在 reviewer-r1-artifact-hashes.json。

## 签收边界与限制

- 动态结论仅限上述两个定点检查；前两条已过反例仅沿用历史结果，本次未复测，不声称已重新证明其修复后行为。
- 历史、用量、计费、SSE、自动补采与兼容回滚沿用原静态影响核对；观察接点的 hash 未变化。没有把它们改记为动态通过。
- 未运行旧套件、主的火星/正例/否定/截短/概括、前端作者用例、关系查询、PG、browser、HTTP/SSE、SDK模型、真实账本、外呼、安装、Git/BM、DEV015、类型/包检查或回滚执行。
- 本次仅新增 reviewer-r1-recheck.py / .json / .log、reviewer-final-signoff.md、reviewer-r1-artifact-hashes.json，均在 `evals/location-grounding-v1/reviewer-*`；未修改产品代码、任务票或共享文档。
- 签收绑定上述产品 hash 和本次明确范围；不扩大为通用语义正确性、全部跨句归属变体或整票端到端质量保证。本次未发现新的阻断问题。
