# DEV020 有界对话摘录证据

本目录仅合成资料/测试身份。功能和实际贡献真源：[DEV020](../../docs/tasks/DEV-020.md)。最终独立结论：[Newton final2](reviewer/review-final2-newton.md)，早期暂不通过和失败日志保留，不覆盖成通过。

|证据|含义|
|---|---|
|main-offline-recheck.log + main-evidence.log|389相关离线+23证据用例通过（不同用例），真实SDK只MockTransport|
|author-pg.log|Fermat36新PG+45旧回归；初预算6089失败、主修复后81通过|
|main-pg-final.log|迁移source查询修复前155PG通过，273未选；非最新全套证明|
|main-pg-migration-recheck.log / main-pg-migration-final.log|最新source查询73通过，2新测试漏import失败；补import后仅2例重跑通过|
|main-null-unit.log|最终store80离线通过|
|reviewer/pg-newton-final2-rerun.log|最终4独立PG通过、真实重启；包含旧库有/已删除source的revision0边界|
|reviewer/hashes-newton-final2-rerun.json|14输入运行前后hash一致，主封版已复核|
|main-package-final.json / .log|最新0.18.0离线wheel、6源文件字节相等，非完整安装部署|
|main-handoff.md|模型容量错误后的真实成员接管；不冒充退出成员正式签收|

主执行命令（仓库根，现有.venv，无安装）：

```sh
.venv/bin/pytest -q tests/test_conversation_digest.py tests/test_chat_store.py tests/test_grounded_chat.py tests/test_agent_runtime.py tests/test_authorized_chat.py tests/test_chat_independent_core.py tests/test_chat_cancel_settle.py tests/test_chat_routes.py
.venv/bin/pytest -q tests/test_evidence_guidance.py
PYTEST_ADDOPTS='-q -k "conversation_digest or chat_store_pg or grounded_chat_pg or chat_independent_pg or billing or chat_stream_pg or chat_http_pg"' .venv/bin/python -u scripts/test_pg_queue.py
PYTEST_ADDOPTS='-q -k "conversation_digest or chat_store_pg"' .venv/bin/python -u scripts/test_pg_queue.py
PYTEST_ADDOPTS='-q -k migrated_revision_zero' .venv/bin/python -u scripts/test_pg_queue.py
.venv/bin/pytest -q tests/test_chat_store.py
UV_CACHE_DIR=/private/tmp/vka-uv-cache /Users/zyb/.local/bin/uv build --offline --out-dir /private/tmp/vka-dev020-final-dist
```

PG脚本创建自己的私有Unix socket PG17.11库，测试后正常停止清理，不使用用户数据库。没有真实模型/搜索外呼、模型下载、新供应商或DEV015已被拒的信号探针。初不存在测试文件导致零测试、ruff长行、沙盒initdb失败、测试漏import等均在任务/交接及原日志解释。集合重叠不累加；没有声称3000项全量已重跑。

最终摘要是本地有界原文前缀，非LLM语义总结或全面记忆质量验收。没有UI变更或浏览器复测。ARTIFACTS.json列冻结文件SHA256，日志作为原件保留空白，不重写旧评测。
