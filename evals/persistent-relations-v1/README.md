# DEV041 持久化显式关系验收

本目录记录DEV041定向验证。输入均为仓库合成声明与填充资料；不下载模型、不访问外站、不调用供应商。

## 结果

|范围|结果|
|---|---|
|Python关系解析、路由、搜索服务、生命周期与向量存储|546 passed|
|隔离PostgreSQL 17：代次物化/回填、跨64片段、来源更新/删除、逻辑删除及清除级联|2 passed|
|Web实体关系组件|27 passed|
|Ruff目标文件检查|All checks passed|
|0.38.0发行包|`uv lock --check --offline`及`uv build --offline`通过；wheel和sdist均包含migration 006，sdist不打包evals/评审缓存|
|独立复核|发现旧本机根缺少跨schema升级/代码回退路径；已在DEV041、LOCAL-RUNBOOK和M1/M9状态中明确限定0.38.0只支持新数据根。该更广的迁移仍未完成。|

## 复现定向检查

从仓库根执行。PostgreSQL runner只创建带标记的私有临时PG17目录，监听Unix socket、不启TCP，结束时停止并删除自己的集群；它只接受显式传入的集成测试node ID。

```sh
.venv/bin/python -m pytest \
  tests/test_evidence_relations.py \
  tests/test_search_routes.py \
  tests/test_local_search.py \
  tests/test_index_lifecycle.py \
  tests/test_vector_store.py -q

python evals/persistent-relations-v1/run_pg_targets.py \
  tests/integration/test_index_lifecycle_pg.py::test_persistent_relations_are_indexed_versioned_and_not_limited_to_64_chunks \
  tests/integration/test_topic_privacy_pg.py::test_topic_purge_clears_text_and_seals_topic

(cd apps/client && npm test -- --run src/entity-relations.test.tsx)

.venv/bin/ruff check \
  packages/core/vka_core/evidence_relations.py \
  packages/core/vka_core/index_lifecycle.py \
  packages/core/vka_core/local_search.py \
  packages/core/vka_core/vector_store.py \
  apps/api/vka_api/search_routes.py \
  tests/test_evidence_relations.py \
  tests/integration/test_index_lifecycle_pg.py \
  tests/integration/test_topic_privacy_pg.py
```

The UI and source/version/lease regression evidence is intentionally scoped to DEV041. This is not a full M1–M9 acceptance run, provider-quality evaluation, or sign-off for migrating an existing local data root. The migration limitation is tracked in [DEV041](../../docs/tasks/DEV-041.md) and [the continuous delivery plan](../../docs/OVERNIGHT-MVP.md).

During packaging, the first sdist attempt encountered an absolute symlink in a pre-existing untracked reviewer cache. The cache was kept intact. The sdist target was narrowed to the installable source, project metadata, and lock file, after which the final 0.38.0 sdist and wheel both built and included migration 006.

The first isolated-PG runner attempt resolved `.venv/bin/python` to the base interpreter and could not import pytest. The runner now preserves the virtual-environment executable path; the same two explicitly selected integration cases then passed. No reviewer cache or unrelated temporary directory was changed.
