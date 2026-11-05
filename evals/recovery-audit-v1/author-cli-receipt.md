# DEV-027 CLI 接线作者回执

范围：`scripts/local_mvp.py`、`tests/test_local_recovery_audit.py`、本回执。未改 core、旧测试、文档、Git 或 Basic Memory。调用 ID 与模型由主协调者记录。

接线：导出锁内校验配置和 artifact，进入输出上下文后才启动自有 PG；捕获连接第一条 SQL 设置 REPEATABLE READ、READ ONLY，随后核对迁移并以 local 捕获。比较只用冻结的文件接口，stdout 不包含快照或报告内容。测试以模块替身验证调用顺序，无真实数据库或实际 core 验证。

命令回执（仓库根目录；输出截断和失败均保留）：

1. `pwd && git status --short --branch && cat AGENTS.md CONTRIBUTING.md README.md ARCHITECTURE.md docs/tasks/DEV-027.md`：退出 0，工具输出截断；任务票随后单独完整读取。
2. `cat docs/tasks/DEV-027.md && rg -n 'def |add_parser|verify_migrations|artifact_state|locked|connect\(' scripts/local_mvp.py`：退出 0。
3. `cat scripts/local_mvp.py`：退出 0，工具输出截断；相关位置随后单独读取。
4. `rg -n 'local_mvp|artifact_state|verify_migrations' tests | head -100 && ls -la evals/recovery-audit-v1 .venv/bin/pytest .venv/bin/ruff`：退出 1，因当时 eval 目录不存在；两工具文件存在。
5. `sed -n '372,457p' scripts/local_mvp.py && sed -n '1,130p' tests/test_local_mvp.py`：退出 0，仅查看既有代码，没有运行信号测试。
6. 编写新测试后 `.venv/bin/ruff format scripts/local_mvp.py tests/test_local_recovery_audit.py`：退出 0，测试文件格式化，CLI 文件无变化。
7. `PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -p no:cacheprovider -q tests/test_local_recovery_audit.py tests/test_local_mvp.py::test_restore_validation_establishes_snapshot_before_reading`：退出 0，3 passed，均为离线替身测试；不是全套，也不包含主 core 测试。
8. `.venv/bin/ruff check scripts/local_mvp.py tests/test_local_recovery_audit.py && .venv/bin/ruff format --check scripts/local_mvp.py tests/test_local_recovery_audit.py`：退出 0，检查通过、2 文件格式符合要求。
9. `git diff -- scripts/local_mvp.py && git status --short`：退出 0；除本作者文件外，任务票及既有 reviewer-offline 临时目录已存在，未修改。
10. `shasum -a 256 scripts/local_mvp.py tests/test_local_recovery_audit.py && test -f packages/core/vka_core/recovery_audit.py; printf 'core_file_check_exit=%s\n' "$?"`：整体退出 0；core 文件存在性检查退出 1，尚未出现。
11. 创建此回执的 `mkdir -p evals/recovery-audit-v1 && cat > evals/recovery-audit-v1/author-cli-receipt.md`：成功后退出 0。
12. `python3` 修正回执中的测试文件哈希笔误并记录该修正：退出 0。

SHA-256：

- `scripts/local_mvp.py`: `be89bef925f53dd94ba13cca06486af6fb054837212db7d0748d52b929c4b5f1`
- `tests/test_local_recovery_audit.py`: `88bb16685ea4a3989c65de2e9b8420a9a8de3b550a2f7bba8826edca7c8cf9c4`

限制：实际 core 尚不可导入，需主通知后集成核验；本作者未运行 PG、Redis、网络、供应商、模型、浏览器或任何信号/异常探针，未安装依赖，也未重跑 DEV015 探针。独立复核与主测试未在本回执中声称通过。
