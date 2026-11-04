# 索引生命周期真实向量验证

v1.0.0（2026-11-04，Codex）。复用DEV005冻结的18个BGE-M3证据向量、17个查询，不重新推理；验证原子切换、旧读者、同事实回滚、ABA保护、PG重启和删除后引用过滤。仍是自创合成语料，model_approval=false；不表示业务部署或无答案门禁已过。

```sh
uv run --locked python scripts/test_pg_queue.py \
  --vector-batch evals/pgvector-smoke-v1/encoded-corpus.json \
  --vector-report /absolute/new-vector-regression.json \
  --lifecycle-report /absolute/new-index-lifecycle.json
```

两个输出须为未存在文件，父目录须已存在。脚本使用自己的0700私有socket临时集群，结束后停库清理。来源绑定完整batch SHA256 `6e3547ccd5e4b73195367591cf3a7c702316caec4d2d0131beee0e43534bb2b1`及DEV005编码/资源证据。

本轮首跑83项PG通过、真实生命周期逻辑和重启/删除执行结束，但报告写入因目标父目录缺失失败；未产生生命周期结果文件，不能当已归档验收。创建本目录后使用新输出路径复验，最终结果另记任务票。旧DEV004/005报告不覆盖。

初轮完整主结果[result.json](result.json)：83项PG通过28.68s，17查询top10与冻结基线一致、两代分差0，重启保留active/双租约，删除过滤和过时回滚拒绝均通过，最终活租约0。最终主回归[result-final.json](result-final.json)为88PG/38.91s；[main-verification.json](main-verification.json)保存601离线、73文件格式、二修后独立安装包源码/SQLhash。独立原始review/expiry/lifecycle/audit保留，最终签收[independent-final-signoff.json](independent-final-signoff.json)与[independent-p2-final.json](independent-p2-final.json)关闭stdout误报及真实进程exit120边界。完整分工、文件映射和回滚边界见docs/tasks/DEV-006.md。无物理索引回收：旧代物理表保留，同scope最多8代；大小和耗时仅来自18条合成证据，不能外推真实容量。

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v0.1.0 | 2026-11-04 | Codex | 建立真实向量生命周期证据目录，保留首跑报告父目录缺失事实 |
| v0.2.0 | 2026-11-04 | Codex | 登记真实重启/切换/删除最终主报告，不覆盖首次失败历史 |
| v1.0.0 | 2026-11-04 | Codex | 汇总主最终88PG/601离线及包证据、独立签收和P2真实进程返工，原报告保留 |
