# DEV034 验证报告

版本v1.0.0，2026-11-06。限定工程通过：非法会话回执可显式恢复、首屏失败无旧分页旁路、不自动重放写入。任务和实际成员见[DEV034](../../docs/tasks/DEV-034.md)。

|验证|结果|原件|
|---|---|---|
|原目录null反例|1失败（0.30）|../traceability-v1/main-chat-list-before-02.log与源码快照|
|Fix1单项/相关|单项1通过；相关58通过1失败（旧fixture）|main-fix1.log、main-related-01.log|
|首全量/fixture修正|495通过3失败→498通过|main-client-final.log、main-client-fixed.log|
|独立首轮|5项4通过1失败；P2旧分页cursor旁路|reviewer-report.md、reviewer-run-01/02/03.log|
|Fix2官方全前端|24文件499通过，含新增15项|main-client-fix2.log|
|Fix2独立|5/5，原门禁测试未改，另保存旧诊断原件|reviewer-fix2-report.md、reviewer-fix2-run.log、reviewer-original.test.tsx|
|最终类型/构建|首次类型失败，String(path)修正后通过|main-build-final.log、main-build-final-02.log|
|最终仅测试类型修正定向|15/15（未再重复全套）|main-targeted-final.log|
|本项目离线editable/wheel|0.31；70外部记录不变，wheel API字节一致|main-editable-final.log、main-wheel.log、main-package-check.json|

前端命令工作目录apps/client，PATH首位为已有Node24.22.2；全量`node_modules/.bin/vitest run --maxWorkers=1 --no-file-parallelism`，定向加`src/chat-read-recovery.test.tsx`；构建`npm run build`。最终JS374.79kB/gzip117.46kB。独立命令见其报告；结果不相加。首main-build-01为Fix2前，仅历史。uv先因沙箱无法打开既有缓存失败（main-editable.log），获工具升级权限后`uv pip install --python .venv/bin/python --no-deps --offline --reinstall -e .`及`uv build --offline --wheel --out-dir /private/tmp/vka-dev034-wheel`成功；无网络/新依赖。提交只含脱敏合成原件，不含wheel、dist、依赖、缓存或测试数据库。

产品冻结哈希、日志/复核文件字节见ARTIFACTS.json。独立签收产品ChatPanel=1e382175e579712626205480165cc8170b435296d3bf562f92a6b9bad6b6480e，conversation-contracts=6d67399701759b02a24e5fa3945dea6c7f307497beaeb35c5bddd97fba0368e9，测试类型修正不改这两个文件。本票未运行PG/浏览器/真实模型/旧异常信号探针；没有虚构这些通过，也不声称GitHub CI已强制。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|保留首失败与Fix2独立复核、精确产品hash和最终构建/打包边界|
