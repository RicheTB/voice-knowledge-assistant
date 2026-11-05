# DEV012 验证证据

版本v1.2.0；2026-11-05；Codex整理。主最终集成/包验证及独立冻结签收已通过；GitHub发布因ref更新拒绝待恢复，状态只读任务票。源码/任务真源：docs/tasks/DEV-012.md。

|归属|原件|结果与边界|
|---|---|---|
|主Codex|offline-initial.txt|2048通过；早期工作树，不覆盖最后SDK增量|
|主Codex|pg-initial.txt → pg-store-integrated.txt|初轮169通过/35跳过；修正fixture后205通过/4专用Redis跳过；不可相加|
|主Codex|pg-chat-restart.txt|自建PG真实重启1通过，35未选择；专项与上述集合重叠|
|主Codex|package-run.txt → package-run-locked.txt；package-verification.json|初轮离线安装失败；按锁定依赖安装通过，41资源/9CLI/API启动停机；产物早于最终变更，必须重建|
|Euler独立复核|independent/REVIEW.md、原offline/pg日志与receipt|首轮离线274通过/3失败；PG41通过/4失败；R1/R2/R3确认|
|Euler独立复验|independent/REVIEW-FIX-R123.md、fix-r123日志与receipt|离线277通过、PG45通过、追加取消语义2通过；原失败原件保留，未覆盖随后SDK增量|

本次归档只逐字复制独立报告/日志/回执；不是主Codex重新执行这些测试。完整复现命令及源码hash见对应receipt；原13离线与4PG探针已纳入仓库并适配标准fixture，仅导入/格式调整，断言未弱化。所有模型传输为明确的MockTransport；真实PG只使用自建合成数据。没有真实DeepSeek在线兼容性、付费推理或问答质量证据。

最终主证据：offline-final.txt为2067通过/22.76秒；pg-final.txt为209通过/4专用Redis跳过/57.32秒并完成队列重启。主PG集成已使用canonical端点并断言thinking disabled。targeted-final.txt为268通过，是上述集合子集，不相加。

build-final.txt、package-final.txt及package-verification-final.json验证0.13.0：41包内Python/SQL资源与当前源码逐字hash相同，9CLI help、离线Worker、API启停通过；wheel SHA256 bafdebb15ea2ce323c7c88a474412084d863e5bdfd41e3c85a28e51b49033d0c。旧package-verification.json保留。独立发现验证脚本可继承PYTHONPATH后，主清理环境、使用-I并强制模块来源在隔离venv；有意污染PYTHONPATH复验的最终证据为package-isolated.txt和package-verification-isolated.json。前两份report不作为最终隔离证明。可复现命令见docs/chat-core.md，脚本scripts/verify_chat_package.py；final-source-sha256.json冻结产品、测试、脚本和依赖126项。

构建首次自动审批超时且未执行，按允许重试一次后离线构建成功；并非代码失败或安全否决。独立探针初次导入的格式检查报错，Ruff格式化和导入排序后通过，测试断言不变。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|索引阶段证据、逐字归档独立失败与复验回执，明确最终增量未签收|
|v1.1.0|2026-11-05|Codex|补最终主2067离线/209PG、正式探针与独立包证据，保留旧失败/旧产物|
|v1.2.0|2026-11-05|Codex|保存Euler最终126项/41包资源签收及R4关闭；记录远端发布未完成|

独立最终入口：independent/FINAL-SIGNOFF.md、final-freeze-receipt.json。原核验脚本逐字保存为verify_final_freeze.py.txt，作为原始证据而非自动收集测试；回执明确其临时路径前提。独立无未关闭P1/P2，签收范围仅DEV012。
