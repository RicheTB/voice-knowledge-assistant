# 版本记录

## v0.2.1 — 2026-11-04 — DEV-001验收收口

- Codex依据独立复验PASS关闭DEV-001；修改 `docs/tasks/DEV-001.md` 与本文件，登记实现提交、进程清理、非阻塞风险和下一票。不改变v0.2.0软件包版本或代码。
- 本地交付已保存；GitHub SSH只读核验超时，尚未推送；后续先核验再同步，不强推。

## v0.2.0 — 2026-11-04 — DEV-001 后端离线基础模块

- Codex统筹与API/共享配置实现；Boole（gpt-6.1-sol）实现Worker；Carver（gpt-6-astra）独立复核。任务状态、回执与复验见 `docs/tasks/DEV-001.md`。
- 增加FastAPI live/ready、离线Worker单次运行与信号退出、共用VKA_/.env配置、Python版本与uv依赖锁；无真实业务外呼。
- 独立复核发现并修复畸形.env静默降级、极小间隔忙循环；测试41项通过，真实loopback HTTP/console启动与关闭验证通过，sdist/wheel构建通过。保留1条上游测试客户端弃用告警。
- 新文件：`pyproject.toml`、`uv.lock`、`.python-version`、`.env.example`、`packages/core/vka_core/{__init__,config}.py`、`apps/api/vka_api/{__init__,main}.py`、`apps/worker/vka_worker/{__init__,main}.py`、`tests/{conftest,test_api,test_config,test_worker}.py`、`scripts/smoke_backend.py`、`docs/tasks/DEV-001.md`。
- 修改：`AGENTS.md`、`ARCHITECTURE.md`、`CONTRIBUTING.md`、`README.md`、`CHANGELOG.md`、`apps/api/README.md`、`apps/worker/README.md`、`packages/README.md`、`tests/README.md`。明确统一Codex协作、操作说明与产品未实现边界；basic-book同步文件及版本见任务票。
- 未交付Web、PG持久队列、采集或RAG；API ready明确product_ready=false。开发首次基线为macOS arm64/Python3.11.16，其他平台未实测。
- 回滚：停止本票进程，保留任务分支后切回初始化main；合并后用revert此功能提交回退。无业务数据迁移，不清理用户数据或全局环境。

## v0.1.0 — 2026-09-23 — 仓库初始化

- 实际执行成员：Codex；依据用户授权创建GitHub项目，采用一个私有monorepo。
- 新增项目与架构入口、开发协作规范、小任务/交接模板、安全忽略规则与编辑格式。
- 实际文件：`README.md`、`ARCHITECTURE.md`、`AGENTS.md`、`CONTRIBUTING.md`、`TASK_TEMPLATE.md`、`CHANGELOG.md`、`.gitignore`、`.editorconfig`。
- 新增职责入口：`apps/client/README.md`、`apps/api/README.md`、`apps/worker/README.md`、`packages/README.md`、`infra/README.md`、`tests/README.md`。
- 模块目录已建立，但尚无业务代码、依赖锁或运行入口；未开展模型调用、产品测试、部署或成员派发。
- 验证范围：初始化文本、内部链接和敏感文件忽略规则；远端提交与可见性以实际核验结果为准，不把文档版本当发布标签。
- 回滚边界：后续通过新提交修正初始化文件；不删除用户仓库，不强推覆盖历史。
