# DEV014-D HTTP 来源路由冻结回执

状态：编码及作者范围验证通过，已冻结，等待主集成与独立复核；不代表 DEV-014 整票验收。

仓库：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。

本上下文实际写集仅：

- `apps/api/vka_api/source_routes.py`
- `tests/test_source_routes.py`
- 本回执 `/private/tmp/vka-dev014-http/RECEIPT.md`

已读取 AGENTS.md、CONTRIBUTING.md、README.md、ARCHITECTURE.md、docs/tasks/DEV-014.md，以及 source_jobs.py、import_routes.py、workspace_routes.py、LocalHTTP 和主更新的 config/main。用户限定写集优先；未写 Git、BM、依赖、配置、main、middleware、DB、worker、共享文档或任务票；未访问真实外网、未安装依赖。

## 冻结文件 SHA-256

```text
1a16e486fc84cceb9b932edd522fe96475850f8734232b0ffe2f3b31650a99ee  apps/api/vka_api/source_routes.py
186e10dbb8722b7bd0e8c2f19f9e9aab2f7b5efe38827685fa2b3cb371177ee9  tests/test_source_routes.py
```

作者验证结束时只读依赖快照（这些文件由主负责，可继续变化）：

```text
61e2dca37d57d29f593a8a1ccab4ed6865cb25b12009c88bad871e709611d124  apps/api/vka_api/local_http.py
841f0da6da59b92dad54aa673f0bc2e94265f72b465365132e8d113b6ba85f1b  apps/api/vka_api/main.py
89ba0aac3dd7e299b2c8d0f306037d13f863856789d9f89a1628ce07b4bd3a14  packages/core/vka_core/config.py
f520cf47340210aea61c67abc64d279e3e2161d65a55c060ed1ba3bc382d4d38  packages/core/vka_core/source_jobs.py
```

## 实现

- `/v1/topics` 下冻结的八个操作：政策 GET/POST、URL 提交、原始字节上传、按 key/id 查询、取消及当前版本溯源。
- 复用 `_inline_schema`、`_parse_json`、`_query_pairs`、标识符/UUID 规则、ImportJobReceipt。请求未知字段、重复 JSON key、非法 Unicode、非有限数字拒绝；请求标识符额外 fullmatch。
- 政策 mode/allowed_hosts/ttl_seconds 全部显式必填，local_only 仅 []/0；progressive 精确 host、去重校验、1..20 个、1..86400 秒。调用 set_policy 时使用关键字参数。
- URL 批次 1..5 个且 source_id 唯一；仓储负责 URL 语义验证，HTTP 不联网。上传只传原始 bytes，MIME 四枚举且参数按 token/quoted-string 语法验证，不解释 base64、JSON 路径或文件路径。
- 所有仓储操作使用 `run_in_threadpool`，owner 仅来自 settings.api_owner_id；不改 middleware 的取消 shield。
- 回执递归 whitelist（含 index.inputs）；政策与溯源只投影各自公开字段。未知/损坏回执静态 500，fetched_at 通过 JSON mode 输出带时区字符串。
- SourceJobError 在 QueueError 之前分类，错误码只按冻结映射返回；QueueError 按读/变更区分 503storage_unavailable/storage_outcome_unknown；其他异常只返回 500operation_failed，不输出 exc。
- OpenAPI 包含严格 JSON 请求、条件政策约束、四种二进制 MIME、202 回执、唯一 provenance query、错误响应与 LocalBearer 安全要求。

## 实际验证命令与结果

工作目录均为仓库根目录，使用已存在的 `.venv`；禁写 bytecode/pytest cache/ruff cache。

最终通过命令：

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -q -p no:cacheprovider tests/test_source_routes.py tests/test_import_routes.py tests/test_local_http.py tests/test_workspace.py tests/test_workspace_paths_independent.py
# 726 passed in 10.52s，exit 0：其中本文件 430 项，既有回归 296 项。

PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff check --no-cache apps/api/vka_api/source_routes.py tests/test_source_routes.py
# All checks passed!，exit 0。

PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff format --check --no-cache apps/api/vka_api/source_routes.py tests/test_source_routes.py
# 2 files already formatted，exit 0。

shasum -a 256 apps/api/vka_api/source_routes.py tests/test_source_routes.py apps/api/vka_api/local_http.py apps/api/vka_api/main.py packages/core/vka_core/config.py packages/core/vka_core/source_jobs.py
# 输出如上。
```

格式化实际执行过：

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff format --no-cache apps/api/vka_api/source_routes.py tests/test_source_routes.py
```

首轮命令及修正记录：

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -q -p no:cacheprovider tests/test_source_routes.py
# 首轮 426 passed / 4 failed。非法 topic 的 upload 请求携带 PDF body，
# 不命中 middleware 严格 upload regex，所以先得到 415 而非测试预期 422。
# 修正测试为无 body 请求以验证 route 标识符；未放宽 middleware/route。

PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest -q -p no:cacheprovider tests/test_source_routes.py tests/test_import_routes.py tests/test_local_http.py tests/test_workspace_routes.py
# exit 4，无测试执行：不存在 test_workspace_routes.py；随后改用实际文件，最终 726 全绿。
```

首轮 Ruff 报两处长行（经 format 修复），测试首次 Ruff 报未使用 httpx import（已删除）；最终检查全绿。

## 证据覆盖与边界

真实执行的 HTTP/ASGI 部分：最小 FastAPI + 实际 LocalHTTP + SimpleNamespace 配置，以及真实 create_app 接线测试；完整路由/请求解析/序列化/线程池/middleware 均实际执行。仓储正常响应、异常与耗时由合成 Mock 替代；不是 PG 业务验收。

- 所有八个操作经 HTTP 断言 server owner 与参数；所有冻结域错误码跨八个操作矩阵，以及 QueueError/未知异常/无仓储/损坏输出静态拒绝。
- 四种 MIME 与合法参数经实际 middleware 传递 204800 字节原始二进制（含 NUL/非 UTF8）；无 base64 或文件路径解释。
- 原始 ASGI wire 验证 Content-Length 超 20MiB、stream 超限、无 token、重复敏感头、未知 MIME、编码、upload query 拒绝，以及拒绝前是否调用 receive。
- 不匹配 upload 路径或非 POST 保持 128KiB；直接挂 router 时仍拒绝 >20MiB。
- 取消传输后 SQL 模拟线程仍运行，source_uploads/in_flight 槽不提前释放，第二上传静态 503；政策读取仍可执行；线程结束后释放槽。
- 重复 JSON/转义同名 key、未知字段、owner 注入、非法 Unicode、严格标识符、UUID/digest、query 唯一性、禁止 GET/cancel body；政策显式边界与 exact host；SourceReceipt/index/inputs 递归公开白名单；全部 source_jobs.FAILURES 与各 phase 可读。
- 真实 SourceRepository 仅用于无 DB/网络的非法 URL 预验证；create_app 测试确认真实 SourceRepository 已实例化后再用合成仓储替换，以验证已接线的 HTTP 与 OpenAPI。

未覆盖/未声称：真实 PG 事务/持久授权/owner 隔离及索引溯源权限、真实套接字 HTTP、真实来源抓取/PDF HTML Markdown 解析、BGE 编码/检索、PG 重启、20MiB 边界成功解析、30秒真实等待、最终整票与独立验收。主已声明将通过 scripts/source_smoke.py / scripts/test_pg_queue.py --source-report 验证完整链路，本作者未执行那些脚本。未跑全仓库全套测试。

后续：主可直接在上述两个文件 hash 基线上集成/运行真实链路；作者文件已冻结，独立复核或明确返工前不再写入。
