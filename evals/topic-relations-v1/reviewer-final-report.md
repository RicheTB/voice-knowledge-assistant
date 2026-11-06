# DEV037 独立复验签收

2026-11-06，限定签收通过。Workspace.tsx 的 SHA-256 为 `2f0f3d5cb3794881c96259ebf86322948c0eed12a1e475493ad27c310a01fe3c`。十个复核源码文件在运行前后哈希一致，见 reviewer-final.sha256。相对 reviewer-integrated.sha256，只有 Workspace.tsx 发生变化。

沿用原 reviewer-ui.test.tsx 和真实 ASGI 回执 reviewer-wire.json，在现有 Node 24.22.2 / Vitest 5.1.0 / jsdom 环境运行原 UI 文件，3/3 通过，见 reviewer-final-ui.log。

- 原 P2 已关闭。页面先显示索引修订 4 的引文，Jobs 随后确认修订 5 的新代仍为当前有效索引，旧关系区域随即清除。
- 查询先改名再改回并切换方向，旧请求的慢 JSON 抵达后仍保留正确的入向路径。切换主题后迟到的旧 410 也未清除新主题结果。
- 实体名前置 U+FEFF 时没有发出查询。源码另核对了「刷新来源」按钮和 Jobs 成功回调都调用 refreshIndexedSources，递增 searchVersion、重读来源并通知目录刷新。该回调不递增 jobsVersion。显式刷新按钮和轮询次数仅做源码核对。

后端文件与原 ASGI 3/3 通过时的哈希一致，沿用 reviewer-asgi.log。本次只重跑上述 UI 文件。原报告 reviewer-report.md 和两份失败日志 reviewer-ui.log、reviewer-integrated-ui.log 均原样保留。真实 PG 验收由主负责。

重跑命令（仓库根目录）：

```sh
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node apps/client/node_modules/vitest/vitest.mjs run --config evals/topic-relations-v1/reviewer-vitest.config.mjs --configLoader native --reporter verbose
shasum -c evals/topic-relations-v1/reviewer-final.sha256
```
