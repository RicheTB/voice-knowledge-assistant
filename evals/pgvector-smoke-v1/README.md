# 真实向量入库验证 v1

版本v0.2.0，2026-11-04，Codex。任务入口[DEV-005](../../docs/tasks/DEV-005.md)，此前模型结果在[DEV-004评测](../bge-m3-cpu-v1/README.md)。本目录仅保存自创合成文档的公开开发产物，不保存用户上传或正式业务数据库。

## 产物与复现

- `encoded-corpus.json`：固定BGE-M3官方字节在本机真实编码，18证据和17查询、1024维浮点向量；包含正文hash/profile/span，不是模型权重。
- `encoding-watch.json`、`provenance.json`：本次编码的资源/代码/输入hash证据。
- `pg-result-final.json`：修复外围验收工具后重跑的最终报告；`pg-result.json`保留首轮原始报告。
- `independent-evidence.json`、`independent-pg-result.json`、`independent-final-review.json`：独立PG/故障证据与四项返工签收；保存原始数据，详情按需加载。
- `pg-result.json`：真实PG17/pgvector0.8.6入库、精确余弦、内存对照、重启、删除与迟到写入验证。实际是否完成以票据和文件为准，不用文档名称当测试结果。

```sh
# 可选：本机重新编码；必须换成新输出文件，需embedding可选依赖组和已验证权重
uv run --locked --group embedding vka-vectors encode-eval \
  --dataset evals/chinese-smoke-v3/dataset.json \
  --assets evals/bge-m3-cpu-v1/assets.json --model-root models/bge-m3-5617a9f \
  --output /absolute/new-encoded-corpus.json
# 使用自带真实向量，不需要重启模型；创建、测试、重启、关闭自己的临时PG集群
uv run --locked python scripts/test_pg_queue.py \
  --vector-batch evals/pgvector-smoke-v1/encoded-corpus.json \
  --vector-report /absolute/new-pg-result.json
```

PG测试脚本只使用新建的0700 Unix socket集群，禁TCP；实际测试后清理，该命令不代表用户已有业务库已导入数据。`encode-eval`内置推理间隙预算检查，正式本轮编码另由外部监控器限制4GiB/600秒；默认API/Worker不运行该命令。模型或资料不匹配时拒绝，原结果不覆盖。

## 验收与限制

本轮主Agent实际结果：35条真实向量编码8.014秒，采样峰值1.55GiB；68项PG集成测试通过18.36秒。17题top10全部一致，最大cosine差1.395e-6，Recall@5/@10=1、MRR=.922222。18条向量首次入库25.1ms，17次查询最长7.83ms（含新连接）；第一代向量表及TOAST共147456bytes、PK索引16384bytes，总163840bytes，不含事实表和第二代。微型合成集不能外推真实容量/吞吐。

幂等、真实重启、两代删除过滤、resolve重验及迟到写入拒绝均通过。测试集群已清理，产物JSON可重现入库，并没有留下用户业务数据库。独立签收状态及后续结果以DEV-005票为准。

同一份真实向量在Python内存与PG精确cosine比较17题top10，余弦差容许1e-5（PG float32）；报告逐题指标、查询耗时及原始排名。存储不引入ANN近似损失，暂不建HNSW/IVFFlat；扩展依据[pgvector 0.8.6官方说明](https://github.com/pgvector/pgvector/tree/v0.8.6)。同输入幂等，生成第二代后删除来源，两代都须过滤；`resolve_hits`重验删除，迟到写入不可复活。数据库重启后保留同一generation/排名/score。

正式active指针、读者租约/旧代回收、全量事实库接入、FTS/Redis/问答未实现；当前ready代由显式ID选择。资料版本更新须expected_current_sha256匹配当前值；同正文不同来源不合并权限身份。无答案门禁仍0/2，不因PG排名一致而获得模型或产品批准。

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v0.1.0 | 2026-11-04 | Codex | 建立真实向量PG闭环产物说明、复现命令及验收范围 |
| v0.2.0 | 2026-11-04 | Codex | 保留首轮报告，新增最终报告/独立证据，说明冻结输入与通用评分字段边界 |

最终主438离线（7.36秒）、68PG（16.39秒），独立105仓储离线+68PG+3故障检查，返工后12定向（0.71秒）签收。原始batch/watch/PG报告保留；provenance分列编码时源码和最终修复后的源码，不将未提交源码冒充基线提交内容。通用评分字段not_measured.embedding_quality表示本票未独立重做模型质量评估，质量/资源以DEV004实际结果为准。

smoke是冻结回归验收器，只接收本次已评审batch的精确字节（包括副本）并核对profile/watch/provenance；新编码或新数据须新建基线并评审，不能自行替换冒充本次真实产物。Python优化模式不会移除副作用或验收检查。

