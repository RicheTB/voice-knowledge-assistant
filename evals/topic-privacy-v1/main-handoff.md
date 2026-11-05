# DEV022主集成交付回执

2026-11-06 Asia/Shanghai，主Codex gpt-6-astra/session01a0c21b-9bf6-70d3-9896-385321ddb39e。任务真源docs/tasks/DEV-022.md；base e44b73a4888e63ccfe4fbf5ec46e10755d1f2673，分支task/DEV-022-topic-privacy；0.20.0。只用合成资料、独立私有PG和既有依赖，没有真实供应商/搜索/模型下载。

## 参与与实现

主负责privacy领域、vector005、scope永久封存、API/CLI、费用标签脱敏与可关联回执摘要、目录分页、App全局恢复、docs/发布。Hooke 01a1ac61-c174-70e2-8372-4c0cd3a10fd1 / gpt-6.1-sol high负责限定5前端文件及30行为测试；Popper 01a1ac67-55b6-7582-a4bc-4ddb23ac925c / gpt-6.1-terra high扩展PG作者；Raman 01a1ac78-d6e2-7800-9028-9da8940ef3e7 / gpt-6.1-terra high独立复核。三成员正常完成关闭，不同角色不混算独立验收。

## 检查与失败

- 主初始83 HTTP通过（23新+60既有），main-http-initial.log。CLI/search/billing边界406通过，main-cli-http-search.log；此时后续文件路径修复尚未发生，不冒充最终CLI。
- 最终main-final-cli-http.log为16CLI+23HTTP共39通过。主原CLI13、补三个永久链接/目录交换回归来自独立反例；独立最终实跑当时13，不能改称16。
- PG正常脚本：PYTEST_ADDOPTS='-q -k "topic_purge or migration_repeat_and_queue_resources"' .venv/bin/python -u scripts/test_pg_queue.py。早期main-pg-replay为4通过；最终main-pg-final为5通过/444未选，真实pg_dump/pg_restore同实例删除重放、错误摘要/实例、永久封存及55历史封存主题后仍正确分页、迁移与正常队列重启。每次自建标记临时PG17.11/pgvector、Unix socket、正常停止清理，无用户库。
- 主billing/workspace选择曾62通过1失败（main-billing-catalogue-pg），失败来自作者测试要求脱敏后的spec与原对象完全相同；由Popper限定修为仅允许两标签变化，最终5扩展通过。主未为了刷数量重跑其已复验的整组。
- Popper原人工核账明文反例4通过1失败，修numeric-only-v1；Raman原金融标签/key与CLI链接探针确认漏洞。主Fix1清标签/原键摘要与完整路径遍历；独立发现预检到DB间目录可被普通目录替换。Fix2跨DB保留同一目录FD，独立5探针/13CLI通过。原失败、规范变化、rawlog缺失边界见author与reviewer各原回执。
- 早期作者PG initdb受限/记忆列表断言错误，前端首次类型检查错误，独立错误选项意外开始额外suite后立即中断均保留报告；不冒充首次全绿。不运行DEV015被平台拒绝的异常信号探针。
- Hooke30新前端通过；主Node24.22.2下npm test -- src/privacy.test.tsx src/session.test.tsx 为39通过，npm run build含typecheck通过，main-ui-integration.log。合成fetch验证与下面真实API浏览器分开。

## 实际浏览器

使用scripts/chat_fixture.py --web-dist <repo>/apps/client/dist --removals，fixture自有根/private/tmp/vka-pg-a3ai93jf。Ego TaskSpace15/p1：登录真实API→两个合成来源→预览来源数2→输入synthetic-chat/勾选备份→单次POST清除→目录空、旧业务tab禁止→输入fixture owner下载真实JSON→刷新重新登录→隐藏主题仍可全局原ID/key GET恢复，原时间/key一致。browser-receipt.json、browser-manifest.json及browser-recovery.png为合成产物；截图已实际查看，主要文字可读、无重叠。没有拦截产品fetch/伪造后端响应。向量编码及SDK传输仅fixture替身，没有真实模型质量承诺。

fixture status确认SDK calls0，spent/reserved/topic_spent/topic_reserved0、grant null。Space15 finish({keep:[]})成功一次，fixture stdin stop正常exit0，已核自有根不存在。Ego提示更新但未升级，不改用户配置。独立报告所谓user reports browser实际来源是主Codex实跑回执，并非用户亲自验证。

## 包与证据

UV_CACHE_DIR=/private/tmp/vka-uv-cache uv build --offline --wheel --out-dir /private/tmp/vka-dev022-dist；成功。锁文件只更新自项目版本，无依赖解析/下载；main-package.json记录wheel SHA、14字节一致源码/SQL及entrypoint，非全新安装验收。最终ARTIFACTS.json逐项hash，不收临时库、令牌/control、模型、node_modules、pycache。旧失败不覆盖。

复核最终privacy.py/billing.py/privacy_cli.py哈希与报告一致。复核后文档“匿名标识化”改“假名化”、DATABASE_URL改VKA_DATABASE_URL，并补共享版本/任务签收；没有修改三核心。发布前源码/文档git diff --check（排除冻结.log）及改动Python lint通过；完整cached检查发现三个原始失败日志的尾空白，按证据原样保留，未修写日志。

## 保留边界

docs/topic-privacy.md是行为/CLI/升级与恢复真源。回执SHA可猜测且可关联、manifest不是签名、仅同实例且受信操作者重放、缺少完备性证明不能自动开业务。Redis候选按TTL，外部备份/WAL/磁盘不安全覆写；费用unknown不退款。MVP整体仍active，下一项DEV023有界问题采集。
