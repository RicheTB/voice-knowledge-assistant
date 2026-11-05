# DEV028 模拟试用启动证据

版本v1.0.0；2026-11-06；任务真源../../docs/tasks/DEV-028.md。当前签收看main-final-receipt.json、reviewer-final.md及ARTIFACTS.json；原失败/返工保留。

|证据|范围|
|---|---|
|author-receipt.md|Godel10离线CLI边界，含原9/1失败和系统语法检查缓存权限失败|
|main-receipt.json|主初次/app映射错误、作者格式集成、21离线与正常启动，属于Fix2前时点|
|reviewer-initial.md、reviewer-probes-initial.txt、reviewer-base-initial.txt|R1–R5原始反例与两轮失败，不改写|
|reviewer-final.md、reviewer-final-tests.txt|原反例保持，最终42项限定签收，源码hash冻结|
|main-build-identity.json/main-build-final.json|旧dist不等归档；标准Node24 typecheck/build后与DEV026最终完全一致|
|main-normal-launch.json|主真实入口正常启动、HTTP页面/资源/鉴权topics、0calls与正常stdin stop/根移除；Fix1前且未重复浏览器全流程|
|main-package.json|0.26wheel、70外部包与直接依赖不变；SDK仍0.24，非新安装，启动器随仓库而非wheel入口|

原独立脚本可纯stub重放，不需PG；reviewer-work目录是临时合成文件，不提交。不得执行DEV015被拒异常探针。--check ready只表示静态准备条件，不保证PG能启动或业务健康；完整MVP/真实语义质量仍未据此通过。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|冻结入口、原失败/独立两轮返工、真实正常启动与包边界|
