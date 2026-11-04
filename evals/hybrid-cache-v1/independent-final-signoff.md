# DEV-010 独立最终签收

结论：当前冻结工程实现独立复核通过，无阻断源码缺陷。质量未放行，任务整体关闭仍以主集成后全套结果及文档回执为准。

- 签收时间（UTC）：2026-11-04T14:33:00.059094+00:00。
- 实际独立执行 **560 passed / 4.55s** = DEV009回归411 + 前批词法/cache50 + 新service/runtime/worker99；不是各轮数字叠加。源码执行前后hash一致，当前冻结版仍一致。
- 三个新测试已与主纳仓文件byte-exact复核，详见final-signoff.json；测试写集已冻结。
- 真实jieba、真实ASGI/小型子进程、redis-py8.1.0真实对象/RESP2解析与命令接口有独立证据。数据库、Redis transport和模型在独立故障测试中为假件；独立复核者未运行PG、Redis服务或真实大模型。
- 主证据静态审阅：158真实PG/57.64s；38步真实HTTP/模型/Redis缓存；4真实Redis/0.08s；0.11.0无dev/embedding安装包通过。原Redis 4 skipped保留，不计通过。环境变量差异替换后byte-exact已核。
- wheel SHA256：`89e98cb381cb88a836fef0ac5d87434f7034e815d0abe6aece4ee6648851e3ad`；实际解包读取校验31份产品Python/SQL与源码、主安装回执三方一致，没有另行安装或启动服务。
- hash封存覆盖65份产品/SQL/构建与锁文件/全部脚本（包括redis_scratch、hybrid_smoke、http_import_smoke、hybrid_quality）/当前主证据/wheel/sdist/集成测试。详见final-signoff.sha256及JSON。

质量审阅：冻结题集与既有真实向量hash相符；独立复算三模式全部指标，并由冻结向量重算17题dense排名，与报告和历史基线完全一致。dense Recall@5/10=1、MRR=.922222；FTS/hybrid Recall=.933333、MRR=.933333，q10漏召回；无答案0/2全部FAIL。FTS/RRF真实SQL运行是主证据，不冒充独立重跑。`quality.query_seconds`仅复用向量后的PG/融合/租约总耗时，不能等同HTTP/模型冷/热延迟或SLO。

默认边界：Settings和.env.example保持dense/cache off，ARCHITECTURE已明确混合仅实验、model_approval=false、q10退化与后续精排/拒答门禁。非阻断文档补充：本次读取的API开启段尚未重复“仅实验/质量未放行”，建议在允许的文档增量中同步该警示。

已排除疑点：LexicalError在ingest边界已转换VectorError，真实Worker分发方法故障测试通过；无已复现未处理异常。独立探针曾误把RESP2数组交给默认RESP3解析器，出现AttributeError；产品显式RESP2的实际回调通过，不能记作产品缺陷。初次测试样式lint记录保留，最终通过。

允许主继续写任务票、CHANGELOG、basic-book、实际全套回执和等义文档说明。产品源码/SQL/build/lock/脚本/既有主证据/wheel变化须重新核对。用户指定复核模型gpt-6-astra/high；本上下文不提供可独立核实的运行时模型调用回执，由主补派发证据。
