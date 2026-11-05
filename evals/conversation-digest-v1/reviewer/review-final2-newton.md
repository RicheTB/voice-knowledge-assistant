# DEV-020 独立审核 final2 — Newton

**代码审核通过，可作为独立复核签收。** 本次签收仅适用于 `hashes-newton-final2-rerun.json` 中的实现和测试哈希；合并/发布前，主仍需按当前源码重建 wheel 并核验资源。原 `review-final-newton.md` 的暂不通过结论对应修复前源码，本文件是后续复核结论，不覆盖原件。

## 发现与修复

原先 `snapshot=None` 的兼容判断仅依赖空 active generation 和零 revision。Newton 用原始 001→002 SQL 在隔离 PG 实证：升级前已有 source 时，迁移后仍可能出现零 revision scope；旧实现接受无版本历史。该反证此前在本机以隔离 PG 执行，1 passed；先前沙盒 initdb 失败未执行测试，随后使用获准的自有临时集群完成。没有证据表明这一状态造成模型外发：无活跃索引时检索拒绝。

主修复后，在 context 的 owner→scope→conversation 锁内，仅在有当前 revision 的 null snapshot 轮次时，查询当前 owner/scope 是否存在任意 source 行（包括 deleted），将 `source_free` 显式传入 `_context_matches`。只有无 source、无活跃 generation、两个 revision 都为零才保留 null 轮次；旧 finish `_matches` 语义未变。主新增的真实 001→后续迁移 PG 测试覆盖正常及已删除的旧 source，并验证近期历史和摘要均清空、审计不变。

## 独立执行和证据

- Newton 通过 `run_newton_final2.py` 调用现有 owned PG17 Unix-socket 隔离脚本，只选主的迁移回归两个参数和 Kierkegaard 的两个独立 PG 探针。**4 passed**：正常/已删除 source 迁移、完整摘要 6000 字节、成功/失败/取消及 revision 屏障和重启后审计。脚本还报告 queue 正常重启及事件 ID 保留。完整命令及结果见 `pg-newton-final2-rerun.log`，运行前后关键文件哈希相同，见 `hashes-newton-final2-rerun.json`。
- 首轮同样四项是 **2 passed / 2 failed**：前任两探针通过，两个新迁移用例因缺少 `IndexRepository` 导入而 NameError。主补导入后上面的四项重跑通过；首轮 `pg-newton-final2.log`、`hashes-newton-final2.json` 均保留。不存在跳过失败的情况。
- 上一轮 Newton 实际离线执行 `tests/test_conversation_digest.py tests/test_chat_store.py`：110 passed，含真实 Agents SDK / HTTPX MockTransport 的本地验证；该轮在最后 source 查询修复前。主的 `main-null-unit.log` 记载后续 store 定向 80 passed，归属主的测试而非独立执行。最后源码及新 PG 测试 ruff、`git diff --check` 通过。
- 主的旧版最终 PG 日志为 155 passed、273 deselected 和 queue restart 通过；它先于最后 source 查询修复，不能当作最新源码完整 PG 结果。Fermat 的 81 passed 为更早作者证据；Kierkegaard 先前 132 passed、1 failed 为旧摘要字节问题，原始记录保留。这些结果均不计作 Newton 对最新源码的完整独立 PG 运行。
- 审核摘要及预算、scope/revision/snapshot 隔离、成功成对轮次、失败/取消排除、历史授权、context→search 竞态、wire schema 和本次证据引用。未发现其他阻塞问题。

## 交接限制

最后一次源变更后未重跑全 155 PG 或全套 3000；未真实调用供应商、用户数据库、联网下载或运行 DEV015 被拒信号探针。旧 wheel `main-package.json` 记录的 chat_store SHA-256 为 `9db95218…`，本次复核源码为 `aeabcf49…`，旧 wheel 不证明最终源码；主需重建并核验后交付。源码或相关测试再变化时应针对变化重新复核。无分支切换或提交。

## 最终对照

随后核对主的 `main-pg-migration-final.log`：真实旧库迁移两参数 2 passed、428 deselected，queue 重启通过；该日志为主的结果。当前 `chat_store.py` 与迁移测试 SHA-256 分别仍为 `aeabcf49e1454458bb3f505408cd63e4b9a59f472a11f20008c756a914ab2ca3` 和 `1b2612e06dee6c3a68c65fb6373acf6aa40c0872c55d05aa8870ddbb2d74c72c`，与 Newton 独立 PG 重跑记录一致。`docs/chat-core.md` 和任务票已写明 source-free 必须无任何 source 行、含 deleted；与锁内查询一致。`git diff --check` 通过。本次仅核对现有证据和文档，未额外重复测试。
