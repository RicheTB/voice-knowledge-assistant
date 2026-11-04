# 本机TXT导入真实验证

v1.1.0，2026-11-04，主Codex。开发切片：本机合成资料，无联网、收费API、私人上传或自动模型下载。不是检索质量/完整MVP验收。

| 证据 | 含义 |
|---|---|
| result.json | 修复前首轮真实链路，保留原始结果；独立三项故障当时未修 |
| result-final.json | 中间版本成功：Worker4.834s/1.54GiB；后续边界修复仍继续，不能代替最后签收 |
| result-accepted.json / result-repeat.json | 最后版本两次真实PASS：Worker12.912s/8.989s，树峰值1543782400/1565917184字节；两次PG重启、真实检索与删除均通过 |
| runtime-initial-failure.json / runtime-recheck.json | 一次真实Worker非零未留静态码，原因unknown；同源码重跑PASS。诊断保存已补，未宣称根因解决 |
| main-verification-final.json | 完整679离线17.58s/117PG46.24s，最后2行监督调整后78针对性6.38s；测试时点明确 |
| independent-core-signoff.json / independent-final-signoff.json | Avicenna针对实际hash最终PASS，6边界1.97s+78离线6.57s；未独立跑模型/安装包 |
| main-verification.json | 主674离线15.99s、111PG45.78s，运行命令、代码hash及失败尝试 |
| independent-first.json / independent-first-output.txt | Avicenna真实复现的3项阻断原始证据，不用后续PASS覆盖 |
| independent-second.json | 原三项修复通过，新增三边界与监控错误码竞态的独立第二轮记录 |
| package-verification-accepted.json | 最后构建无可选依赖安装通过，20 core源码/SQL资源hash、8 CLI帮助及实际API启动关闭 |
| package-verification.json / package-verification-final.json | 0.8.0 sdist/wheel，无dev/embedding环境的源码/SQL逐一hash、8个CLI帮助及实际API loopback/关闭 |

真实链路先删掉输入临时TXT，再重启PG，确保Worker读取已持久化快照；执行真实BGE-M3 ONNX CPU导入后再次重启PG，确认结果与索引保留。用真实编码的中文问题租约检索；取消任务的迟到发布拒绝；删除后搜索/resolve均不再返回原证据，历史任务result_current=false。全部临时集群自动关闭清理。

```sh
uv sync --locked --group embedding
# PG17二进制已在PATH，固定模型资产已经就绪；输出文件必须不存在
uv run --locked --group embedding python scripts/test_pg_queue.py \
  --import-report /absolute/new-import-report.json \
  --model-root models/bge-m3-5617a9f --assets evals/bge-m3-cpu-v1/assets.json
```

只认固定模型revision 5617a9f61b028005a4858fdac845db406aefb181及原资产清单hash。4GiB为采样限额，120秒墙钟；没有证明所有工作量都达标。无答案2题仍0/2，model_approval=false。正式选型/reranker、HTTP上传/UI、中文FTS/Redis、RAG问答留后续票。当前主/独立进度与签收以[DEV007](../../docs/tasks/DEV-007.md)为准。

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v1.0.0 | 2026-11-04 | Codex | 记录首轮与返修后真实TXT/模型/PG证据、主回归和安装验证；原失败保留 |
| v1.1.0 | 2026-11-04 | Codex | 追加最终签收、两次真实复查和未知失败边界，保留原始报告 |

最后监督观测最多等待当前ps1秒，且被wall/lease剩余时间封顶；不是总停止/清理时延严格≤1秒的承诺。`--import-smoke-only`只在显式给出模型和新报告时跳过PG回归，用于故障后的有限真实复查；不算又跑了一遍完整测试。

