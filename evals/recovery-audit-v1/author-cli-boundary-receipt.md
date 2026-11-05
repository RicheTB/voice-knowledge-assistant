# DEV-027 CLI 边界补测回执

本轮只更改 `tests/test_local_recovery_audit.py` 和本回执；主线负责的 core、共享文档和 CLI 实现均未改。本回执的测试文件哈希取代初验回执中的旧测试哈希。调用 ID 和模型由主协调者登记。

已覆盖：真实 core 四接口可导入；真实 `output_file` 对已存在输出的预检阻止数据库入口且原文件不变；真实生命周期锁竞争阻止配置和 artifact 读取；artifact 漂移阻止输出和数据库；模拟 capture 异常时 connection、database、output、lock 依次退出且静态错误不泄露异常内容；比较路径禁止锁、config、artifact、database、connect、Settings 初始化和子进程入口。其余组件使用模块替身，不声明真实 PG 生命周期或主 core 测试通过。

本轮命令回执：

1. `cat tests/test_local_recovery_audit.py`：退出 0。
2. `rg -n '^(def |class |@contextmanager|from |import )' packages/core/vka_core/recovery_audit.py && sed -n '1,100p' packages/core/vka_core/recovery_audit.py`：退出 0。
3. `sed -n '346,410p' packages/core/vka_core/recovery_audit.py && rg -n 'def _parent|def _new_output' packages/core/vka_core/privacy_cli.py && rg -n 'class Settings|def get_settings' packages/core`：退出 0。
4. 追加边界测试后 `.venv/bin/ruff format tests/test_local_recovery_audit.py`：退出 0，文件已格式化。
5. `PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -p no:cacheprovider -q tests/test_local_recovery_audit.py`：退出 0，7 passed，未运行旧测试或信号测试。
6. `.venv/bin/ruff check tests/test_local_recovery_audit.py && .venv/bin/ruff format --check tests/test_local_recovery_audit.py`：退出 0，检查通过，格式符合要求。
7. `shasum -a 256 scripts/local_mvp.py tests/test_local_recovery_audit.py packages/core/vka_core/recovery_audit.py`：退出 0，值如下；core 由主线并发维护，此值仅表示检查时刻。
8. 创建本回执的 `cat > evals/recovery-audit-v1/author-cli-boundary-receipt.md`：退出 0。

SHA-256：

- `scripts/local_mvp.py`: `be89bef925f53dd94ba13cca06486af6fb054837212db7d0748d52b929c4b5f1`
- `tests/test_local_recovery_audit.py`: `97753b959626702a432a07bdf03332c398db657495bc649fcc84ae2d1d016f4a`
- `packages/core/vka_core/recovery_audit.py`: `88b3d7696aa32c75ff227f861c393f86cb9c867ac5008b09c5ff4902e9de79e5`

未启动 PG、Redis、浏览器或其他服务，未访问网络、供应商、模型或安装依赖；未运行或重新命名 DEV015 被拒绝的探针。异常覆盖仅为本轮明确要求的进程内替身异常，不发送信号。独立复核、主测试与真实 PG 集成不在本回执中声称通过。
