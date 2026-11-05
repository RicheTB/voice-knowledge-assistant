# DEV019 合成补采工程证据

版本v1.0.0，2026-11-05，Codex。任务真源[DEV019](../../docs/tasks/DEV-019.md)，独立签收[报告](reviewer/report.md)。只验证指定URL补采工程，不代表自动搜索/Planner/语义质量或完整MVP。

作者：主核心/API/集成；Kepler前端241通过；Einstein65新PG/90相关通过；Darwin独立574不同用例通过。主485相关HTTP、全离线3389通过/106沙箱ps失败后4模块196通过，PG385通过/4Redisskip/旧枚举1失败后定向92通过。集合重叠，不相加。原始失败日志、作者回执与独立补测均保留。

浏览器Ego Lite12使用scripts/chat_fixture.py --supplements，真实自有PG/API、合成fetch和向量、实际解析/发布。首次完成索引，再次相同内容停止且无新索引；请求各1/2，时限120秒，模型calls0/费用0。browser-first与browser-unchanged JSON/PNG为页面证据，主已目视，横溢出false。临时令牌/DSN/control文件未纳仓；夹具正常stop清理两个自有root，TaskSpace finish完成。浏览器初次pipe EOF、收起控件拦截及exact文本等待问题见任务票，不重复业务提交。

F1子索引重试已由主修复、独立验证；新queue004保留历史迁移，旧版不能理解新schema/phase。详细启动/回滚见API README，必须停旧进程后显式迁移。wheel仅构建及4资源字节核对，非完整安装部署。

原始日志含pytest尾空格/末尾空行，完整staged diff检查返回2；非日志文件检查通过，原件不重写。ARTIFACTS.json固定此目录原件SHA；reviewer/reviewed-hashes-final.json冻结复核输入，后续主只更新任务状态/版本入口及本证据索引，不改运行时源码。重跑另建输出，不覆盖本批证据。文件中的本机临时路径只说明当时环境，不是持久入口。

|版本|日期|执行者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|记录各层结果、F1修复、浏览器清理、原失败和边界|
