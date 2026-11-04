# 知序 · 本机知识工作区（DEV-011）

React + TypeScript + Vite 的中文优先页面，完成主题目录、TXT 完整批次导入、任务状态/取消/原 key 恢复、候选检索和证据重验。没有答案生成、语音、网页或 PDF 采集。

## 安装与构建

Node 精确版本为 **24.22.2**（`.node-version`）；不修改系统 Node。依赖精确版本写入 `package.json`，传递依赖由 `package-lock.json` 锁定。已有官方 Node 放在临时目录时，仅对命令设置 PATH：

```sh
cd /absolute/voice-knowledge-assistant/apps/client
VKA_NODE_BIN=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin
PATH="$VKA_NODE_BIN:$PATH" npm ci --cache /private/tmp/vka-npm-cache --ignore-scripts --no-audit --no-fund
PATH="$VKA_NODE_BIN:$PATH" npm test --cache /private/tmp/vka-npm-cache
PATH="$VKA_NODE_BIN:$PATH" npm run build --cache /private/tmp/vka-npm-cache
```

`build` 先执行严格 TypeScript 检查（包含行为测试），再生成 `dist/index.html` 与 `dist/assets/*.js|css`。Vite `base=/app/`，无远程字体、分析脚本、内联样式或内联脚本；资料以 React 文本节点展示，无 HTML 注入入口。构建不启动服务，不下载模型。`dist/`、`node_modules/` 不进入版本库。

## 同源启动

从仓库根目录，按 [API 说明](../api/README.md) 准备专用 PG、显式迁移、强 token 和已验证的固定模型；API 不自动构建、迁移或启动 Worker。已有配置中加入：

```sh
VKA_API_IMPORTS_ENABLED=true VKA_API_SEARCH_ENABLED=true \
  VKA_API_WORKSPACE_ENABLED=true \
  VKA_WEB_DIST=/absolute/voice-knowledge-assistant/apps/client/dist \
  uv run --locked vka-api
```

浏览器打开配置的精确地址（默认 `http://127.0.0.1:8000/app/`），输入不含 `Bearer ` 前缀的 token。Host/Origin/loopback 限制不因页面开放而改变，不配置 CORS 或跨域代理。静态壳无需 token；所有 `/v1/` 请求仅在 `Authorization` 中带凭据，`credentials: omit`、`cache: no-store`、禁止重定向。

`npm run dev` 仅提供 Vite 本机界面开发入口，不代理业务 API；实际业务闭环须使用 API 同源的生产构建，Vite HMR 不用于生产 CSP 验收。本实现阶段未自行启动浏览器或服务器。

## 操作与恢复边界

- 创建主题只需中文名称，默认生成 `topic-UUID`；高级选项可编辑、选取复制 ID。名称 NFC/去首尾空白后 1–80 字，拒绝 Unicode `C` 类字符。目录按 API 游标每页 50 条；创建未知时锁定原 ID，刷新目录确认，绝不自动换 ID/重发。
- 来源 ID 根据文件名稳定派生 ASCII 值，可编辑为已有 ID；不从文件内容生成来源身份。更改文件名时，覆盖已有来源应手动保留原 ID。每批须含当前全部未删来源，不能以遗漏删除。文件 1–16 个、仅非空 UTF-8 TXT，原始与归一化各 ≤64 KiB、合计 ≤64 块；浏览器提前校验，服务端最终裁决。
- 现有来源目录仅显示元数据，最多 50 条。`has_more=true` 时禁止上传；超过 16 个现有来源也无法通过完整批次门禁。文件选择会替换当前待提交批次。
- 每次显式提交生成一个 key，发送前记入页面内存。网络失败、超时、5xx、损坏回执等结果未知时锁住新提交，只使用 `GET imports?key=原key` 查询。切换主题后仍可找回本次会话的待确认 key；**刷新会丢失内存 key，刷新前自行记下**，也可从服务端最近任务列表找回。404 恢复仍保留 key，不把“暂未找到”视为可以盲目换 key 的证明。
- 最近 20 条任务来自服务端。queued/running 每次请求完成后等 2 秒再查询，单一在途；隐藏页面暂停，重新显示恢复。发生错误后即使切回前台也不自动重试，须显式刷新。任务成功会刷新来源与主题目录。排队不代表 Worker 健康，无虚构百分比。
- 取消沿用 `POST /v1/topics/{topic}/imports/{UUID}/cancel`，无请求正文。取消回执未知时不自动重发，显式刷新任务确认状态。中止 fetch、退出或刷新都不等于服务端取消。
- query 归一化后 1–256 字，k 为 1–10。分数只是相关性。每次“核验并选用”都会 POST resolve，只发送 generation/index/data 三个快照字段与 chunk ID，剔除 profile_id；409 或 missing 清空旧候选和选用正文，提示重搜。成功核验只描述本次时点。
- token、待提交内容、查询与证据只保存在页面内存；没有 localStorage/sessionStorage/cookie、持久客户端历史或日志。退出会中止所有 fetch、清空 token 和页面状态；401 也会退出。主题/查询变更与退出均忽略迟到的请求/文件读取结果。HTTP 超时为 45 秒，无自动 POST 重试。

## 行为测试与验证范围

```sh
npm test --cache /private/tmp/vka-npm-cache
npm run typecheck --cache /private/tmp/vka-npm-cache
npm run build --cache /private/tmp/vka-npm-cache
```

Vitest + Testing Library + jsdom 使用合成响应/文件，验证凭据仅内存与退出、401、旧主题/查询/resolve/文件读取隔离、中文默认主题 ID 与未知创建、分页、完整批次限制、未知提交按原 key 恢复且不重复 POST、恢复 404、取消未知、轮询单在途/后台暂停/错误不自动恢复、目录同步、409/missing 清正文与 XSS 纯文本。

`api.test.ts` 与 `polling.test.tsx` 纳入独立复核者 Noether 的异步/轮询探针，并扩充显式刷新断言。上述测试均为 mock 行为证据；不代表真实 PG、模型质量、CSP 浏览器执行、移动设备/辅助技术已验收。真实 PG/固定 BGE-M3/同源 API/ego-browser 联调及独立签收由协调者完成。关闭 workspace 开关即可回退到既有 API/CLI，保留服务端资料与任务。
