# DEV010 验证证据

v1.0.0，2026-11-04，Codex。精确结果、实际开发者和命令见docs/tasks/DEV-010.md与main-verification.json。只用合成数据、自有临时PG/Redis和固定本地模型。

|文件|用途|
|---|---|
|offline-final.txt|主1732完整离线通过，包含独立新增149|
|pg-initial.txt / vector-check.json|158真实PG及固定向量、重启和删除|
|quality.json|原18段/17题dense/FTS/hybrid逐题对比|
|redis-run.txt / redis-final.txt|初始4skip环境误配保留；修正后4真实Redis通过|
|http-result.json / http-run.txt|38步实际HTTP/模型/Redis与重启/删除；每步耗时|
|package-verification.json|0.11.0独立包31资源/8CLI/API，未装dev/embedding|
|independent-final-signoff.*|560独立冻结测试/65文件hash，无阻断，真实服务由主执行|

默认dense/cache off。混合Recall@5/10=.933333（dense1.0），q10漏召回；MRR=.933333（dense.922222），两无答案空返0/2FAIL，model_approval=false。未调题/融合参数掩盖退化。冷3.61927s/热.017136s为单次本机观察；quality.query_seconds复用向量，不含模型编码。

```sh
.venv/bin/pytest tests --ignore=tests/integration -q
PATH=/opt/homebrew/opt/postgresql@17/bin:/opt/homebrew/bin:$PATH .venv/bin/python scripts/test_pg_queue.py \
  --vector-batch evals/pgvector-smoke-v1/encoded-corpus.json \
  --vector-report /private/tmp/new-vector.json --hybrid-quality-report /private/tmp/new-quality.json
PATH=/opt/homebrew/bin:$PATH .venv/bin/python scripts/test_redis_cache.py
PATH=/opt/homebrew/opt/postgresql@17/bin:/opt/homebrew/bin:$PATH .venv/bin/python scripts/test_pg_queue.py \
  --hybrid-report /private/tmp/new-http.json --import-smoke-only \
  --model-root models/bge-m3-5617a9f --assets evals/bge-m3-cpu-v1/assets.json
```

报告必须新路径；需已有PG17/pgvector/Redis和模型。--import-smoke-only明确跳过单独已跑的PG回归，不算通过。单独pytest未配置自建服务会skip；监督测试需读取自身子进程RSS。不读个人.env，不操作既有服务。

|版本|日期|修改者|内容|
|---|---|---|---|
|v1.0.0|2026-11-04|Codex|真实验证、独立签收、质量限制与初始skip|
