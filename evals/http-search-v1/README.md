# DEV009 本机HTTP检索验证

版本v1.0.0（2026-11-04，Codex）；授权仅合成文本、既有固定本地模型、自建PG和loopback，无付费或外发。当前任务状态/发布见docs/tasks/DEV-009.md。

|证据|说明|
|---|---|
|result.json、pg-and-http.txt|149真实PG，包括13项独立创作故障用例；实际HTTP上传/Worker/中文search/resolve/重启/删除409，model_approval=false|
|pg-initial-failure.json/.txt|首轮148PG/1旧返回字段兼容失败，后改仅新交付provenance启用；原始失败保留|
|offline-final.txt|纳入独立48用例前1317离线通过；在最后provenance兼容修复前，不能当最终全部源码验证|
|targeted-after-compatibility-fix.txt|兼容修复后510针对性通过|
|offline-accepted.txt|纳入独立48用例及兼容修复后的最终全离线结果|
|package-verification.json|0.10.0无dev/embedding独立wheel，28安装源码/SQL哈希、8CLI help、实际API启动/关闭、双开关工厂/OpenAPI|
|independent-final-signoff.json/.sha256|Wegener独立501冻结测试（含48新用例）、产品/构建/脚本33文件hash签收及独立wheel对照|
|independent-initial-review.md、independent-asgi-review.md、independent-pre-freeze.md|各阶段实跑、静态观察和限制；历史“待冻结/待PG”不代表最终状态|
|independent-sandbox-failure.txt、independent-baseline.txt、independent-final-tests.txt|独立84/17沙箱失败、允许ps后101通过、最终501通过；包含关系不可累加|
|independent-verifier-attempts.txt|独立签收检查器自身失败和更正，不冒充产品缺陷|
|main-verification.json|主验证命令、精确数值、历史环境失败和签收哈希核对|

模型profile/资产清单指向evals/bge-m3-cpu-v1，query仍固定本地BGE-M3 FP32。Worker墙钟4.036s、采样树RSS1660289024；HTTP query2.724s是一次合成冷进程请求，不是SLO或真实资料质量结论。无答案门禁仍FAIL；此证据只验证工程候选路径。独立Agent未亲跑真实PG/大模型，主执行并由其审阅结果；13项独立PG用例由主集成执行。

失败日志是合成测试异常，未含真实用户资料。临时路径是测试资源，不是可依赖的交接位置；复现命令见仓库tests/README.md与API说明。主首次全离线1298通过/19ps环境失败未保存完整原始文件，准确摘要见main-verification.json，不伪造日志。

|版本|日期|修改者|内容|
|---|---|---|---|
|v1.0.0|2026-11-04|Codex|建立主/独立/真实模型/包证据与失败索引，明确范围|
