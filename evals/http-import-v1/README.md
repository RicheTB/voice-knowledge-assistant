# DEV008 本机HTTP导入验证

版本v1.0.0（2026-11-04，Codex）；主与独立工程验收通过，最终发布状态以docs/tasks/DEV-008.md和PR6为准。

基线DEV007沿用固定BGE-M3 FP32本地模型，不重新选型、不下载或外发资料。语料为scripts/import_smoke.py中的三段自创文本；先以实际API进程上传base64内容，关闭API并重启PG，再启动API/Worker，编码后再次重启PG/API，查询持久回执并以真实查询向量检索；验证HTTP取消拒绝迟到发布。测试结束清理自己的API/PG，不能指向个人业务库。

```sh
PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH \
UV_CACHE_DIR=/private/tmp/vka-uv-cache uv run --locked --group embedding python scripts/test_pg_queue.py \
  --http-import-report /absolute/new-report.json \
  --model-root /absolute/local-bge-m3 --assets evals/bge-m3-cpu-v1/assets.json
```

默认先运行全部真实PG集成测试；`--import-smoke-only`只在明确做针对性复验时使用，不能将跳过的PG计为通过。需要本机loopback/socket/ps权限，无付费调用。输出必须新文件，不覆盖历史失败。

| 证据 | 类型/边界 |
|---|---|
| pg-initial-failure.txt | 主首次实际PG：121通过/1失败，终态receipt枚举缺cancelled；此后未进入模型阶段 |
| pg-final.txt / offline-final.txt | 主122真实PG/937离线通过；分母不与旧记录或独立用例相加 |
| result.json | 实际HTTP/本地模型/两次PG重启通过，Worker15.547秒/RSS1221279744 bytes，top postgres/.729134 |
| package-verification.json / package-verification-accepted.json | 初次/最后0.9.0包；最后三包源码/SQL hash、无embedding/dev、8CLI/API启动关闭通过 |
| independent-first.json/.txt / independent-release-recheck.json | 独立3项P2与4失败用例，第二次有界复查2FAIL/2未重跑；原始保留 |
| independent-pg.txt | 独立125真实PG通过（含3新增SQL案例），在最后HTTP错误/报告修复前；无虚构重跑 |
| independent-final-signoff.json / .sha256 | 最后6返修/容量回归通过，75文件hash签收；整合测试AST核对一致 |
| offline-accepted.txt / main-verification-accepted.json | 最后948离线、58针对性、97文件lint及源码hash；模型/PG不无故重复 |

合成向量PG用例用于验证事务/恢复；真实固定模型链路另报资源与查询结果，两者不混算。既有无答案门禁0/2失败和model_approval=false仍保留；本票不包含Web、研究采集、RAG回答或用户验收。

| 版本 | 日期 | 修改者 | 内容 |
|---|---|---|---|
| v0.1.0 | 2026-11-04 | Codex | 定义HTTP真实验证入口并保存首次失败，尚未签收 |
| v0.2.0 | 2026-11-04 | Codex | 保存主全离线/真实PG、HTTP模型及隔离包证据；独立签收待完成 |
| v1.0.0 | 2026-11-04 | Codex | 记录三P2修复/最终独立签收、948离线和最终包，保留125PG时点与初始失败 |
