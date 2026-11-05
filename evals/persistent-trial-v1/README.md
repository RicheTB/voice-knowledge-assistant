# DEV030 保留模拟工作区证据

版本v1.0.0；2026-11-06；任务真源../../docs/tasks/DEV-030.md。验证显式合成资料正常stop/reopen，不代表异常恢复、真实模型质量或用户最终验收。

|入口|内容与证据边界|
|---|---|
|main-final-receipt.json|三成员、源码/包、主验证、范围及最终准备条件|
|reviewer-fix1-signoff.md|独立R1 libpq环境、R2 API线程失败已关闭；原2反例+7新边界通过|
|main-normal-reopen-fix1.json / main-normal-reopen.py|主Fix1实际两次正常PG/API/SDK替身启动，九组状态相同、未知费用保留、令牌轮换、正常停止|
|reviewer-fix1-evidence.json|仅只读主实际现场/报告/包，不是独立执行PG或HTTP|
|main-normal-reopen-initial.*|首合成费用probe错误传snapshot=None被拒；原正常停机和错误保留|
|main-normal-reopen-fixed.json / main-normal-reopen-probe-fixed.py|probe已修、产品Fix1之前的成功正常路径；不是当前最终源码证明|
|main-package-failure.json / main-package.json|默认sdist收测试链接失败、未交付；明确--wheel离线构建成功，SDK/外部依赖未改|
|reviewer-report.md / reviewer-*-initial* / author-receipt.md / main-initial.json|原始作者回执、初始失败和待返工结论，按时点保留|
|main-cleanup.json|只清理三个本票标记测试根；签收后pid/socket缺席、状态已停，用户默认根未动|
|ARTIFACTS.json|白名单源码/合成报告哈希；不含pytest临时目录、私有配置/令牌、数据库或dump|

主70+原独立6=76；独立Fix1执行原2+新7=9，两个原反例重叠，不能把76+9当distinct测试数。实际模拟账本spent78/reserved9，第二次模型替身调用0，真实业务调用0。当前版本0.28editable；仓库启动脚本不属于wheel载荷。没有新clean-install或异常信号保证。

真实流程脚本会创建专有测试根，只供协调者在已准备PG17/pgvector的授权环境按票运行；它不是用户启动器。历史现场已清理，readonly复核程序不作为可重跑命令。用户入口为FIRST-TRIAL及根command；没有必要重复运行整套工程证据。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|冻结正常保留/重开、独立两项返工、原测试及打包失败和明确范围|
