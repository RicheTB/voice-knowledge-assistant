# DEV-031 fix2 追加独立审查

结论：ResearchPanel/ResearchOutcome → ChatPanel/ChatConversation/Workspace 的完成通知与 grant_scope_denied 静态提示未发现产品缺陷，独立 15 项通过。当前不能无条件签收全部变动：主随后新加的 chat.test.tsx 用例实际失败，需要修复测试 fixture/选择器。此前到期 P2 已由 fix1 关闭；真实浏览器最终结果仍由主补齐。

## P2：新提示回归测试存在多个 alert，定向套件失败

位置：apps/client/src/chat.test.tsx:243，测试 memory data-scope denial explains the next action without expanding consent or resending。

复现：运行下述 fix2-chat-latest 命令，13 项中 12 通过、1 失败。fixture 只覆盖提问 POST，ResearchOutcome 自动只读 GET /research 无对应 mock，产生网络失败 alert；同时目标 grant_scope_denied alert 正常显示。`screen.getByRole('alert')` 命中两个元素，TestingLibrary 报 multiple elements。建议补 GET /research → `{ run: null }` mock；若测试有意保留第二个错误，可按目标文本或容器精确定位。未改产品/主测试。此项是可复现的测试门禁失败，不表述为产品越权或重复提问。

证据：fix2-chat-latest.log；当时测试原件保存 fix2-chat-latest.test.tsx.txt；源码摘要见 fix2-all-client-source.sha256。

## 实际独立覆盖

research-fix2.test.tsx 共 15 项（新写，非作者测试转录）：

- Panel/Outcome 两例：queued→complete，仅调用最新回调一次；父 rerender 更换回调、重复 GET 均不重复通知。
- Panel/Outcome 两例：响应头已到、JSON 尚未完成时切 topic；原 signal aborted，迟到 complete 不通知旧/新 topic，不显示旧成功。
- Outcome 五例：malformed、跨 topic 子索引、错误 response 身份均拒绝通知；合法 queued 与 index_stale 同样不通知。合法非 complete fixture 另用 parser 验证，避免以非法样例虚报过滤覆盖。
- Panel/Outcome 两例：用户显式取消与完成竞争，取消回执为 complete 时通知一次；后续读取不重复，仅一次用户取消 POST。
- 真实 Workspace 两条入口：research 及 chat（完整 ChatPanel/Conversation/Outcome 接线，不 mock 子组件）。完成使 sources GET 从 1 到 2，外层事实刷新 1 次；推进 30 秒无新增请求。research 零 POST，chat 只有用户提问原始一次 POST，不自动再问。
- 静态错误码两例：grant_scope_denied 提示新保存的个人/主题记忆和授权操作；未知合成错误码保持通用失败且不回显任意码。30 秒后写请求仍只有用户原始提问，无授权写入、无自动重发。

去重范围是当前 Connected 组件挂载周期内按 run_id，而非整个 API session 永久去重。重新进入视图可对历史 complete 做一次有限刷新；不是循环。批量读取先严格解析整个 envelope、rememberResearchRun 再通知；取消分支也经严格 parser。请求生命周期取消/版本检查及带 topic/API/response 的组件 key 阻止跨身份迟到通知。

grant_scope_denied 修改仅在通过 isChatResponse/身份校验的 failed response 上匹配精确静态码，输出固定文本。未改模型参数、外发权限、请求逻辑或授权路径。

## 命令、通过与失败

工作目录 /Users/zyb/Desktop/mcp/voice-knowledge-assistant。Node 24.22.2 / Vitest 5.1.0 / jsdom / mock fetch，非浏览器、PG或联网验收。

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=Asia/Shanghai node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/fix2.config.mts --configLoader runner --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/fix2-run1.log 2>&1
```

首次退出 1：8 失败、128 通过。原因是 reviewer fixture 使用普通 source-one，但 supplement source ID 必须 web-64hex；产品严格校验正确拒绝。失败原 fixture 保留 fix2-run1-fixture.tsx.txt。仅修 reviewer fixture 的 collection source_ids 与 index.inputs 对应 source_id。

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=Asia/Shanghai node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/fix2.config.mts --configLoader runner --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/fix2-run2.log 2>&1
```

修正后退出 0：4 文件、136 项通过 = 独立 15 + 当时既有 research/chat/workspace-experience 共 121。主已加入的两项 research 通知测试包含在 121 中，不计为独立。该次 chat 仍为 12 项。

发现主新增错误提示测试落盘后定向重跑：

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=Asia/Shanghai node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/fix2.config.mts --configLoader runner apps/client/src/chat.test.tsx --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/fix2-chat-latest.log 2>&1
```

退出 1：12 通过、1 失败，见上方 P2。复跑数量不累加为独立覆盖。原报告与 fix1 证据保留；本轮不重复全前端、后端或 DST 套件。

## 全部产品变动摘要签收范围

六个变动产品 TSX + styles.css，运行前后 SHA256 相同（fix2-before.sha256 / fix2-after.sha256）：

|文件|SHA256|
|---|---|
|App.tsx|7e791cf363b121e6f7c84f2a4cd3c1d9a1e4ea7afafd221532450c3c01414b67|
|ChatSettings.tsx|f9546b0dd680b1f908d7d368f1a298b99be1ef43b5f0a5a72c626d4baccf3211|
|SourcePanel.tsx|500dca6fdfe5188c524d72f46fcbca5edeca0c8642e38fba149e999be56d0687|
|Workspace.tsx|cafd9e80c7ae2b1d0b1cc5443fd56c0f9a38318b7fd26d5402e6e4efe43c412a|
|ChatPanel.tsx|e089ac0cdb37c789c81a1e0c7d0414c73e680618a9b046f43885bc45812655a9|
|ResearchPanel.tsx|42a211cefb45f3508900199cac5a9b559116c3cd623c26c6aadc461311e72799|
|styles.css|d0ac3b6ad7a61bca3748511f67f12ca249efe8397d6768053be14550d10c1789|

全客户端源码与测试逐文件 hash 见 fix2-all-client-source.sha256。App/ChatSettings/SourcePanel/styles 与已审轮次一致；Workspace 除已审上传 slot/清检索逻辑外新增两条通知接线。本轮仅新增 reviewer 文件，未修改产品/主测试/Git/BM，未运行 build/PG/browser/DEV015 探针。主仍使用旧 dist，源码测试不能代替最终新构建浏览器验收。
