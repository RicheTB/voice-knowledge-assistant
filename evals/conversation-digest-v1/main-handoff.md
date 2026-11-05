# DEV020 实际成员交接（主Codex整理）

2026-11-05。任务真源docs/tasks/DEV-020.md。本文件由主Codex写，不冒充退出成员的最终签收。

|成员 / 模型|实际工作|退出与接管|
|---|---|---|
|Fermat / gpt-6.1-sol high|01a1ac0d-48da-79d2-9080-22e4f189902c；新增36个PG用例，修改仅tests/integration/test_conversation_digest_pg.py及author-pg.log。首次80通过/1失败发现整体summary含scope为6089字节；主修复后81通过/346未选（36新+36store+5grounded+4independent），queue重启通过|随后工具返回Selected model is at capacity，主已close。没有收到正式作者最终报告，以落盘代码/日志为证据；主接管测试文件新增1项无snapshot历史边界，后又补2个旧库迁移参数case，故现39项|
|Kierkegaard / gpt-6-astra high|01a1ac11-b6d7-7120-87ee-1980a208bdbf；reviewer目录5个Python/JSON文件及日志；一次initdb沙盒失败，另一次132通过/1作者6000字节边界失败；写了完整summary大小和真实重启/失效两个独立探针|随后工具返回同样容量错误，主已close，未签收；保留原件，交给Newton独立复核，不能把该轮失败计为通过|
|Newton / gpt-6.1-terra high|01a1ac1d-96f6-7cc3-9e6e-c61fe8ec9445；接任独立复核，仅reviewer目录，新报告另命名|final2独立4PG通过并签收，报告reviewer/review-final2-newton.md；已正常关闭|

主Codex（gpt-6-astra，01a0c21b-9bf6-70d3-9896-385321ddb39e）实现与集成所有核心、30个离线用例、既有单测期望、文档/版本；补初始context→search竞态、独立history授权、完整摘要字节预算，以及null snapshot只在未初始化空scope可用。对话派生摘要不持久化、不额外外呼；历史全部保留。

主验证：初相关332通过、新29通过；加授权后8文件389通过，另证据引导23通过，共412个不同选定用例，重跑与作者/复核不累计。最终PG155通过/273未选、queue正常重启通过；覆盖37新摘要、旧store/grounded/independent、billing/HTTP/stream。wheel离线构建与6源文件字节核对，见main-package.json，不代表全新部署验收。

失败留存：一次不存在的test_evidence_assessment.py导致零测试，main-offline.log保留；改正确文件名后389+23通过。首次ruff报长行，格式化/换行修复；最终ruff通过。模板初读路径错误和BM搜索无结构结果见任务票。未重写旧DEV016/DEV019报告，未调用真实供应商/搜索、未下载模型或启用用户库。

最后F2修复增加实际source行检查；主最新73PG通过/2测试缺import失败，补导入后2PG通过；Newton独立最新4PG通过。最初main-package.json属于旧源码；最终main-package-final.json验证最新包6源码及14独立输入，不能混用。
