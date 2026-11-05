# DEV-025 前端作者回执

实现完成，待主协调者独立复核与集成。实际调用 ID/模型 ID 对本作者不可见，由主记录；派发要求 gpt-6.1-sol / high。

连接后无选中主题时展示 GettingStarted。默认只展开建主题，七步单层折叠；阅读只改变组件内存状态，不请求 API、不读写持久存储、不创建业务或预授预算。无 key 可先上传、索引、检索核验。配置帮助区分 launcher 数据根 text-model.json 与手工服务 .env。

## 验证

- 指定 Node v24.22.2：`/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node`。
- apps/client：`npm test -- src/getting-started.test.tsx`，5/5，通过。
- apps/client：`npm test`，17 个文件、412/412，通过。
- apps/client：`npm run build -- --outDir ../../evals/first-trial-v1/frontend-build`，typecheck 与 build 均退出 0；未覆盖共享 dist。
- 构建实页静态检查：390×844，七步逐项展开均 scrollWidth=390，始终只有一个说明区域；Enter 可展开。1280×900 scrollWidth=1280。截图均已目视核对。
- 静态检查仅提供空目录响应，未连接真实 API/PG/模型；主的真实模拟试用闭环不在本作者验收中。

## 失败与限制

首次失败原文：frontend-first-failure.log（静态检查监听被沙箱拒绝）；浏览器沙箱启动失败另存 frontend-browser-sandbox-failure.log。两项获准仅本机提权后成功。测试与类型检查没有断言失败。首次390设置跨浏览器轮次未保留，曾测得1334；在同一轮重新固定390后，最终七项均为390，未把原测量记为通过。

Vite 提示输出目录不在 client 根、不会清空；这是为保护共享产物而选择的证据目录，不使用 emptyOutDir。浏览器空间已正常 finish，检查服务器由专用退出入口正常结束（exit 0），未发送信号。Ego Lite提示有更新，本次未升级。

## 精确源码写集与 SHA-256

| 文件 | SHA-256 |
|---|---|
| apps/client/src/GettingStarted.tsx | `34020dff33e0f2040626d293f19222b88aa70c7cc023338734d44bfb6adebe9e` |
| apps/client/src/getting-started.test.tsx | `6a5d9d3ecee848bad4a6e3eb31bf29b3ee0e400083fa0392c417d03376ec51c7` |
| apps/client/src/App.tsx | `12c9a1a4418e1fbb079227b9150bdfc80f4d47f5b1eb03d198a2b29ffb828de6` |
| apps/client/src/ChatSettings.tsx | `86ca6f01f181a51f50c2fcf3cbce61de4a0acda05760db11a39b0a39d59adef4` |
| apps/client/src/styles.css | `f4bacc8361e45a77c6ffa11f14da73efbbcb62a593d77df7dba43938208e11fa` |

源码写集整体 SHA-256：`67d22815e501946e5f4b1c3627f60f809626851297a92aeb2686cd643e9de14f`。算法定义见 frontend-receipt.json。原文件基线 hash 见 frontend-baseline.json。

源码写集仅上表五项；额外输出仅 evals/first-trial-v1/frontend-*（日志、静态检查脚本、截图、测量、构建目录和回执）。无 Git 命令或操作，无 API/契约/其他组件/主文档/版本/BM 修改。未新增依赖、外站/供应商/下载/PG/异常信号测试。

实现回滚由主按上述五文件基线恢复并移除两个新增文件；不触碰其他作者共享改动。独立复核/试用签收由主完成。
