# DEV014 有界来源工程证据

版本v1.1.0；2026-11-05。工程签收通过，GitHub发布待办；不表示完整MVP/真实供应商质量已验收。任务真源[DEV014](../../docs/tasks/DEV-014.md)。

|证据|内容|
|---|---|
|source-sha256.json|208项最终代码/SQL/构建输入SHA，不含原证据或私有数据|
|artifact-sha256.json|精确复制原件的相对路径、原临时路径、字节数与SHA；原失败保留|
|extract、fetch、ab-fixes、fetch-supervisor、http-author、ui-author、ui-fixes、package-author|各实际作者回执/冻结副本/命令结果|
|ab-review、process-review、pg-review、http-review、ui-review|独立原失败与修复后重验，角色和完整调用ID见任务票|
|main/vka-dev014-offline-final.txt|3393通过|
|main/vka-dev014-all-pg-second.txt、main/vka-dev014-redis.txt|306真实PG通过/4Redis分开运行全通过，稳定重启事件|
|main/vka-dev014-source-smoke-second.json|真实BGE、合成PDF/大HTML/Markdown上传→解析→索引→引用/溯源→重启/取消/删除|
|main/vka-dev014-package-final.json|0.15.0隔离wheel，60资源、真实解析、10CLI、chat factory和API启停|
|main/BROWSER-ACCEPTANCE.md、browser/|最终构建浏览器流程、原快照、390px截图与清理|
|main/github-publish-retry.json|GitHub引用写入实际422，发布未完成|

复现需要仓库锁定Python/Node、已有uv缓存、PG17/pgvector与固定本机BGE资产；不自动下载模型或访问供应商。主命令为pytest离线、scripts/test_pg_queue.py（PG全套/--source-report/--import-smoke-only）、scripts/verify_source_package.py及source_fixture.py。各报告保留实际argv/cwd，不能拿临时路径作为持续运行的交付服务。

原件可能包含合成正文、假令牌、测试自签名证书和临时目录名，不含真实凭据/私有上传/数据库/权重/浏览器控制文件或TLS私钥。TLS探针的私钥需要在自有临时夹具中重新生成，故复制原脚本不是连私钥打包。原日志尾随空白不改以保留证据字节；源码/正式文档单独diff check。多个测试集合重叠，不把数量相加。

安装包SHA256 fbedcd9cd8a3b1956214f4dfa447f0d265d966b144d1af5bda8ad86b40e95810。最初missing httpx导致的作者失败保留；主将已有锁定httpx0.28.1提升runtime后复跑最终PASS。逻辑删除不代表擦除原件/备份；DEV015须真实pg_dump→隔离restore，并保留unknown费用和外呼禁止重放边界。

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|最终来源工程证据索引与原件/源代码hash、失败及验证边界|
|v1.1.0|2026-11-05|Codex|409原件全量核对，99份被*.log忽略的已审合成日志按manifest补跟踪，不放宽全局规则|
