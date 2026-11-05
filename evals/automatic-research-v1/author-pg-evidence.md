# DEV-023 扩展 PG 测试作者回执

- 角色：Codex 测试作者；本会话运行模型标识为 GPT-6，平台未向本作者提供独立调用 ID 或更细模型参数，不假定主会话 ID 是作者 ID。
- 基线：`6bbe36bfb14717f48482de4e855fb8bd0b696b42`；测试同时读取工作树中主作者尚未提交的实现。最终运行后文件 SHA-256：测试 `a508cbd9bbd3a9da48063f1c1bbe4e193464dde1962f2ff5f6b5697fe6ebadb8`，research.py `851b8032bd141ecbb31d8478df32a7b882adacb6f796f1e15bdca4105576bab7`，SQL006 `7e3e20235b1ffcbefa96e9a5294f1f1d88057320313b5ee80ecf13f2b68200e7`。
- 执行：`PYTEST_ADDOPTS='-k automatic_research_extended' PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py`。macOS arm64、Python 3.11.16、PostgreSQL 17.11，脚本创建自有临时集群、私有 Unix socket、每测试隔离数据库。最终 6 passed、449 deselected；脚本的普通重启持久性检查通过。见 `author-pg-final.log`。
- 首次沙箱内 initdb 退出，测试未执行，完整输出见 `author-pg-initial.log`。随后在允许临时 PG 的环境运行，首次实际 PG 5 项失败源于测试未使用标准 no_candidates 答案，见 `author-pg-run.log`；修正后 4 passed、1 failed，失败源于作者误认为已完成响应清除后状态变成 cancelled，见 `author-pg-second.log`；按照既有清除语义修正断言后通过。上述原始失败日志均保留。
- 同一响应重复 finish、相同问题串行与双并发去重；四并发不同/相同问题下两轮、四请求预算；自动父任务准备子索引后重配、拒绝旧索引发布并保留人工排队任务；授权到期限制队列 deadline、过期后停止新决策；跨 owner/topic 的响应隔离与独立任务；purge 删除政策/决策/问题 hash、删除旧任务、清空响应问题并阻止迟到 finish/重配。
- 调用 `AuthorizedChatRepository.finish` 实际事务钩子；来源提取、向量均合成，没有外部网络、模型/供应商调用。并发验证有限次数，非穷举调度证明；人工任务保持排队的场景不等于验证所有手动任务状态。并未执行全套测试、DEV015 异常信号探针、独立复核或产品验收。
- 静态检查：`.venv/bin/ruff check tests/integration/test_automatic_research_extended_pg.py` 和 `.venv/bin/ruff format --check tests/integration/test_automatic_research_extended_pg.py` 均通过。未修改实现、已有测试或共享任务文档；未提交、未切分支。
