# DEV-031 fix1 最终独立源码复核

结论：原 P2 已修复并通过独立定向复测；本轮未发现新问题。签收限于下列源码 hash 和 mock/jsdom 用例。等待主 Agent 最终浏览器布局、跳转及完整流程结果，不据此关闭整票。

原始 report.md、expiry-dst.test.tsx、dst.log、source-sha256.txt 完全保留，不覆盖失败原件。fix1 新用例在 expiry-fix1.test.tsx：验证真实表单可用性与提交 payload；不再将无 offset 的原生 datetime-local 字段自行重新解析当作产品实际保存值。原失败测试现仅是历史反例，不是 fix1 验收判据。本轮未重新运行历史反例或全套测试。

## 验证结果

Node 24.22.2、Vitest 5.1.0、jsdom；时钟 2026-11-01T05:30:32Z，fetch mock，无网络。纽约 7/7、上海 7/7，退出码均 0；7 个独立用例、14 次时区执行，不计为 14 个不同用例。本轮无失败尝试，原纽约失败保留于 dst.log。

1. 1h/24h/7d 三例：明确填写三层不同预算、仅 question 数据及同意后，快捷点击零 POST，保存按钮可用；手动点击保存后恰好一个 POST，完整 payload 预算、数据、版本、模型参数不变，到期等于绝对目标时间向下取整到分钟。
2. 原纽约回拨反例：控件仍显示 2026-11-01T01:30（本地字段，符合原生行为），实际保存 2026-11-01T06:30:00.000Z；有效性不再受较早重复时刻影响。实际到期说明包含对应 instant 的本地时间及 timeZoneName。
3. 空表单连续点三个快捷按钮：三层预算保持空，全部数据 checkbox 与 consent 保持未选，保存禁用、零 POST。
4. 快捷后手动改为 2026-11-02T12:45：实际到期快捷提示消失，保存使用该时区手动字段解析后的 ISO，替换旧 instant。
5. 快捷后清空、快捷后改成过去时间（两例）：保存禁用；直接触发表单 submit 也零 POST，不能继续借用旧 instant 授权。

## 实际命令

工作目录 /Users/zyb/Desktop/mcp/voice-knowledge-assistant。

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=America/New_York node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/vitest.config.mts --configLoader runner evals/dogfood-ux-v1/reviewer-independent/expiry-fix1.test.tsx --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/fix1-new-york.log 2>&1
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH TZ=Asia/Shanghai node apps/client/node_modules/vitest/vitest.mjs run --config evals/dogfood-ux-v1/reviewer-independent/vitest.config.mts --configLoader runner evals/dogfood-ux-v1/reviewer-independent/expiry-fix1.test.tsx --reporter=verbose > evals/dogfood-ux-v1/reviewer-independent/fix1-shanghai.log 2>&1
```

## 源码复核与边界

ChatSettings 校验和提交共用 `shortcutExpiry ?? new Date(expires).getTime()`；快捷保存绝对 minute instant，手动 onChange 清掉快捷值。快捷按钮仍 type=button，不写预算、allowed、consent。展示额外时区说明准确。

Workspace 中 #workspace-upload 现在在独立 div.upload-slot（tabIndex=-1）上，不在 display:contents 的 materials-column 上；窄屏 CSS 对 upload-slot 设 grid-row:1，search-slot 保持 grid-row:2，两个 slot 都有 scroll-margin-top。源码层面的无 box 锚点原因已消除。未使用浏览器，未验证真实跳转坐标、窄屏布局、键盘或辅助技术行为；留待主最终结果。

当前 tracked diff 实际为 4 个产品 TSX（App、ChatSettings、SourcePanel、Workspace）+ styles.css，另有测试/测试助手。为避免遗漏用户所指第五产品文件，签收清单覆盖全部 apps/client/src 的 TS/TSX/CSS：fix1-all-client-source.sha256（也含测试，逐路径区分）。关键产品与依赖另列 fix1-source-before.sha256、fix1-source-after.sha256，运行前后完全一致；包含 App、ChatSettings、SourcePanel、Workspace、Jobs、SearchPanel、ImportPanel、styles.css。

关键更新 SHA256：

- ChatSettings.tsx：f9546b0dd680b1f908d7d368f1a298b99be1ef43b5f0a5a72c626d4baccf3211
- Workspace.tsx：0580218638acd4fe5a4f5ab60a41f1f30b998c7b59ed5496e3629a5fe9fc6b75
- styles.css：d0ac3b6ad7a61bca3748511f67f12ca249efe8397d6768053be14550d10c1789

SourcePanel/App/Jobs/SearchPanel/ImportPanel hash 与上一轮一致；上一轮 96 项既有 + 10 项独立上海通过是历史结果，不冒充本轮复跑。旧 test 原件的本地字段解析断言不适用于新的绝对 instant 保存方式。

未修改产品、Git 或 BM；未运行 build、PG、浏览器、后端、联网及 DEV015 拒绝探针。只新增 reviewer-independent 产物。最后一次只读 rg 搜索 apps/evals 内嵌 AGENTS 无匹配，命令返回 1；不属于测试失败。
