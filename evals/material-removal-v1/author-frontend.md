# DEV021 前端实现回执

2026-11-05 Asia/Shanghai。前端实现可供主侧集成和独立复核；不将此回执作为整票验收。工作区 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`，共享分支 `task/DEV-021-material-removal`，开工 HEAD/base `79078dbed83528acedffea5310a00e4f0c54ad3c`。读取 AGENTS 0.3.0、CONTRIBUTING 0.6.0、README、ARCHITECTURE、DEV-021 完整契约和现有 Workspace/ChatPanel/Api/Requests/useRequests/测试辅助。按用户限定直接编辑，未切分支、未提交、未改依赖、未写主侧任务票或 BM；共享树的后端改动属于主侧，不是此前端写入。

## 文件与行为

- `apps/client/src/Workspace.tsx`：接入来源移除；开始和成功核对时重挂 SearchPanel，中止旧 search/resolve 并清除候选和原文；成功刷新来源、任务、主题目录；删除指定会话的恢复 key。
- `apps/client/src/ChatPanel.tsx`：显式确认后仅一次原会话 ID `/delete` POST `{}`；开始时卸载当前会话以中止 history/send/control/SSE 并清除页面响应；成功或原 ID history 404 时清除该会话恢复 key。未知/false/404/409/畸形回执只允许原 ID GET 核对，目录缺项不视为物理删除。200 history 核对 ID/topic 后仅表示仍可访问，不展示此查询中的历史正文。
- `apps/client/src/MaterialRemoval.tsx`：完整来源 ID/version、确认影响、`has_more` 下精确移除、原版本 GET 恢复、原索引任务 ID/状态/尝试数、全部索引状态提示。确认期间来源版本变化会禁用旧确认；刷新后的新版本需要另一次用户确认，旧恢复记录仍保持原版本。
- `apps/client/src/removal-contracts.ts`：严格六字段来源回执、`audit_retained`、原身份/主题/任务校验，复用既有 `isImportJob` 和 `result_current` 检查；兼容 `empty` 携带历史原任务。连接/主题隔离的 WeakMap 仅保存页面内恢复身份，跨视图和主题切换，不写浏览器持久存储。已尝试的同一身份不再 POST。
- `apps/client/src/removal.test.tsx`：32 项定向用例，覆盖确认/取消、精确请求、所有索引状态、empty+历史任务、超时/断网/404/409/无效回执、跨视图/主题恢复、原任务不被换 ID、显式新版本确认、迟到 search/resolve/send/history/snapshot 丢弃、成功与 history404 清理恢复 key、原 ID/topic 校验与请求范围。
- `apps/client/src/styles.css`：沿用 panel/notice/danger button/inline-controls 的确认框与哈希换行样式。内联确认使用有名称的 group，初始焦点为取消按钮，非模态不添加焦点陷阱。
- 本目录 `author-frontend.md`、`author-frontend.log`：此回执和执行证据。

## 验证

下列 npm 命令均在 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client` 执行，使用已存在 Node v24.22.2 / npm 11.19.1：

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH npm test -- src/removal.test.tsx
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH npm test
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH npm run typecheck
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH npm run build
```

最终定向 **32/32**、全量 **273/273（14 文件）**、typecheck 和 build 均通过，exit 0。build 含自身 typecheck，产出 36 模块；其后仅增加测试，生产代码未变。首轮 6 项失败均因测试文本匹配歧义，修正查询后已通过；日志保留原失败及后续结果。`git diff --check` 通过。

使用 [ego-browser 技能](/Users/zyb/.agents/skills/ego-browser/SKILL.md) 在真实 Ego Lite 浏览器走通来源确认→移除→原版本 GET、会话确认→移除→原 ID history404；断言各一次移除 POST，所有业务路径为 `/v1/` 相对路径，无外部调用。浏览器 API 为页面内合成 fetch，**不是与真实后端的联调**。检查桌面 1334px 和窄屏 390px 无横向溢出，语义快照含确认/审计/费用提示；取消按钮获得初始焦点。详细脱敏请求与边界见 [author-frontend.log](author-frontend.log)。临时截图在日志列出的 `/private/tmp` 路径；截图未写入仓库。浏览器空间和自建 Vite 已关闭；未升级工具。

## 交接边界

- 未执行主侧 PG/HTTP 验收、真实后端浏览器闭环或独立复核；由主侧继续。此处不复述为自己通过的结果。
- 恢复身份只在当前连接页面内存中保留；整页刷新或退出会丢失，UI 提示预先记下原 ID/version，未新增持久化或自动重试。
- UI 对同一已尝试的来源/version 或会话 ID 保持只读核对；不会因为 GET 未找到或目录缺项生成新 POST。刷新并选中不同来源版本须重新明确确认。
- 本票为普通逻辑移除，原件/版本/旧索引/审计/备份不承诺物理擦除；真实语义质量和彻底隐私删除仍属后续。
- 可按文件审查此限定写集；回退仅由主侧恢复此前前端版本，不能通过前端回退撤销服务端墓碑或清库。
