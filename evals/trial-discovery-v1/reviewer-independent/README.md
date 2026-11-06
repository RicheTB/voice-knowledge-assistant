# DEV035 独立复核限定签收

2026-11-06。结论：**冻结源码在下述离线模拟范围内通过，无未关闭反例，未发现可复现产品缺陷。** 用户指定复核配置为 `gpt-6.1-sol / high`；此为请求配置，工具未提供可独立核验的实际模型 ID。

## 范围与证据

- 真实 `create_app` + LocalHTTP + `trial_support.discovery_preview`：正式应用无发现路由；只有显式 trial 注册。实际执行 `chat_fixture.main` 的普通、supplements、trial 分支并替换 `run`，另核对 `run` 中注册处的 AST 条件；未启动 fixture 的 PG/HTTP/Worker。
- 严格 query/JSON、额外字段、重复键、非有限数字、递归、C0/C1 控制字符、代理码点、120 字符边界、字节限制、恶意字符串；鉴权、loopback、Host/Origin、重复请求头、编码、chunked、长度不符及容量保护。
- 三个真实候选的 URL、source_id、正文与 trial Fetcher 固定目录一致；Fetcher 拒绝非精确地址。临时/保留 Web 仅副本含发现标记，原始构建不变。预览未访问业务 repository、检索或模型服务；PG、DNS、网络及子进程入口设有失败拦截。
- 当前 `TrialDiscovery.tsx`、`SourcePanel.tsx` 与真实 ASGI 导出回执互通（非手写候选替身）。查询与补采私有问题、网址草稿隔离；选择仅追加最新草稿，不授权、不提交、不覆盖既有内容；重复/无效/满额/11000 字符边界受限。
- 查询编辑、模式/主题切换、卸载、禁用及 session dispose 栅栏拒绝迟到 fetch/JSON；Enter 单次预览、IME Enter 不预览；异常回执拒绝，候选 HTML 保持文本。
- 精确主机、授权有效性及提交瞬间到期检查保留；选择后仍须显式提交；未知提交保留 key 并锁定。另经真实 collections ASGI 路由和真实 SourceRepository 提交流程，用合成事务行验证未授权/过期/主机不符/队列满拒绝，不连接 PG。

## 命令与结果

均从 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant` 执行，仅使用现有 Python 3.11.16 `.venv`、Node 24.22.2 和已安装依赖。

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest -q -p no:cacheprovider --confcutdir=evals/trial-discovery-v1/reviewer-independent --basetemp=evals/trial-discovery-v1/reviewer-independent/pytest-tmp evals/trial-discovery-v1/reviewer-independent/test_backend.py
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node apps/client/node_modules/vitest/vitest.mjs run --configLoader native --config evals/trial-discovery-v1/reviewer-independent/vitest.config.mjs
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node apps/client/node_modules/typescript/bin/tsc --noEmit --project apps/client/tsconfig.json
PYTHONDONTWRITEBYTECODE=1 .venv/bin/ruff check --no-cache scripts/trial_support.py scripts/chat_fixture.py
```

| 检查 | 最终结果 | 本目录证据 |
|---|---|---|
| 独立后端 | 136 passed，0 failed/skipped | `backend-run.txt`、`test_backend.py` |
| 独立 React + 相关回归 | 4 文件、168 passed：独立 44 + 既有 124，0 failed/skipped | `ui-regression-run.txt`、`ui.test.tsx`、`vitest.config.mjs` |
| 独立 React 初次单独执行 | 44 passed | `ui-run.txt` |
| TypeScript | 通过，无输出 | `typecheck-run.txt` |
| 两个脚本 ruff | All checks passed | `ruff-run.txt` |

既有回归限定为 `trial-discovery.test.tsx`、`source.test.tsx`、`supplement.test.tsx`。独立测试数量不重复累计：最终共 304 项。脚手架调试曾遇到 Popen 类型注解、跨根 setup 路径和 import.meta URL 兼容问题，仅修改 reviewer 文件后解决；不计作产品缺陷。

## 冻结源码 SHA-256

| 文件 | SHA-256 |
|---|---|
| `scripts/trial_support.py` | `aba2cf8ac962425b2c80ff32013a77c22c7afa8a779eb388b47398282b94d5fc` |
| `scripts/chat_fixture.py` | `c3dd080a9453d230e2ff8de0645ff9721a30c56979d2375e7f8ed2317ef20252` |
| `apps/client/src/TrialDiscovery.tsx` | `6c1dd23fb425998df04edff1bd7c8c6f0474886bed6dd69948a7d766aa03c4a3` |
| `apps/client/src/SourcePanel.tsx` | `075a5eed92e3a64963c512f59da3cd0135b38e41e84d66f7533c9cd176dffda3` |

完整 17 文件清单见 `source-hashes-before.json`、`source-hashes-after.json`、`source-hashes-final.json`；最终核对无变化。真实后端回执及两个试用副本 shell 见 `real-asgi-contract.json`、`temporary-shell.html`、`persistent-shell.html`。

写入仅限 `evals/trial-discovery-v1/reviewer-independent/` 的测试、回执及合成测试临时产物。未修改产品，未运行 PG、浏览器、真实网络、安装、全量套件或 DEV015 探针；未执行 Git/BM 写入。此签收不代表真实 PG 事务/并发、浏览器交互、真实外网/模型质量或完整 MVP 验收。
