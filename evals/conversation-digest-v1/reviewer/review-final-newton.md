# DEV-020 独立审核：Newton

结论：**暂不无条件通过**。最新修复关闭了活跃索引后的无快照旧轮次回流；但“仅空主题保留”的冻结契约仍存在迁移边界，见下。无活跃索引时搜索拒绝，未发现该边界导致供应商外发；不得将其描述成已验证外发漏洞。请主修复或明确修订契约后复核，再合并。

## 发现：迁移后的非空 scope 可能被误认成空 scope

`chat_store.py:_context_matches` 对 null snapshot 仅检查 active_generation_id=None、index_revision=0、data_revision=0。`vector_sql/002_index_lifecycle.sql` 先从已有 `sources` 插入 scope（revision 默认均为 0），之后才创建 bump trigger；因此升级前已存在 source 的 scope 可以满足全部判断而并非空主题。此时旧 null 轮次仍可出现在 context，包括摘要，违背任务票“旧 snapshot=null 仅在……空 scope 保留”及文档“资料一旦变动……退出”的字面保证。该结论来自 SQL 与源码静态推导，未运行旧版迁移 PG 反证。`local_search.py` 对无活跃索引拒绝检索；激活会递增 index_revision，新判断随之排除旧轮次，所以目前未证实任何外发。建议用锁内实际数据状态判定或调整可证明的契约及回归；不要修改旧迁移以掩盖已部署库。

## 审核范围与本次执行

- 阅读任务票、规范、diff、新摘要实现和两组测试；审核 revision/owner/topic/conversation 限定、成功成对选取、较早快照屏障、history 授权、context→search 检查、完整摘要及 payload 预算、严格 schema、引用只来自当次证据。最新实现新增 `_context_matches`，旧 `_matches` 仍供 finish；活跃索引后 null 不会进入近期窗口或越过较早屏障。
- Newton 实际执行：`PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest -p no:cacheprovider -q tests/test_conversation_digest.py tests/test_chat_store.py`，110 passed。另先单独运行摘要模块 30 passed；含实际 Agents SDK + httpx MockTransport，无供应商网络。
- Newton 实际执行本地合成断言：对 null snapshot 分别检查空 scope、仅 data revision 变化、仅 index revision 变化、活跃 generation；结果依次 true/false/false/false；确认 finish 的旧 `_matches(None)` 仍为 true，绑定快照全字段匹配及不匹配符合预期。此为函数级断言，非 PG 测试。
- Newton 实际执行 `git diff --check` 与所审六个核心 Python 文件和新测试的 `ruff check`，均通过。
- 主的 `main-pg-final.log` 记载隔离 PG17：155 passed、273 deselected，queue 重启检查通过；该日志未提供逐文件 hashes 或完整命令，本报告不将它冒认为 Newton 自己执行，也不凭日志单独证明运行时源码与本报告完全一致。日志文件哈希见配套清单。
- Fermat 的 `author-pg.log` 记载修复完整摘要 6000 字节后 81 passed、346 deselected，queue 重启通过；该次在 null 修复前执行，不能代替修复后 PG。其 36 个摘要 PG 测例为作者贡献，后续第 37 项 `test_unbound_legacy_rounds_do_not_reenter_after_first_source_activation` 由主追加。
- Kierkegaard 的独立 PG 探针与原始 JSON/log 保留未覆盖。第二次记录 132 passed、1 failed，失败是修复前摘要含元数据 6089 字节；两份记录的 chat_store hash 均为修复前版本，不能当作最新修复已过独立 PG 的证据。其首次运行也失败，详见原日志。

## 限制与交付

未独立执行 PG、旧库迁移、完整 3000 项 suite、真实供应商调用、用户数据库或 DEV015 被拒信号探针；未安装、下载、外呼或改实现。主的 PG 结果是独立之外的补充证据。`hashes-newton.json` 是本次读取/报告时文件内容的 SHA-256 快照，并非对其他人历史运行的时点证明；后续任何代码变更均需重新审核受影响部分。无分支切换或提交。
