# DEV013-C 独立前端复核

结论：**暂不签收；1 项 UI-R1/P1 需修复。** Hegel 只读复核前端，不复核自己的 SDK 实现；SDK 两文件 hash 保持上一回执冻结值。没有 repository source/Git/BM/config/dependency 修改，没有供应商或网络调用。探针、快照、日志及构建只保存在本目录。

## UI-R1/P1：旧 response 关联能解除新 unknown key 的锁，允许再次生成新收费请求

文件 `apps/client/src/ChatPanel.tsx`，关键位置：78（linkedId）、90–93（receive 更新锁/remember）、127（send 更新 originalKey 却不清旧 linkedId），另 135 换恢复 key 时也应审计关联生命周期。

独立完整交互复现（实际 App/Api/Requests + 合成 fetch）：
1. 提交问题 A 成功，receive(..., true) 将 linkedId 关联到响应 A。
2. 同会话提交问题 B；POST 回执断开未知。originalKey 已是 B 的新 key，但 linkedId 仍是 A。
3. 点击历史中“核验响应 A”；服务器返回合法成功 A。receive(value, false) 因 linkedId===A，把 locked 设为 false，还把 **B 的 key** remember(..., false)。
4. 发送按钮重新可用；保留的 B 问题再次点击发送，会生成 key C 并发出第 3 次 POST。B 的恢复目标因此被新 key 覆盖。

观测日志 `pending-key-observations.json` 三次均 wronglyUnlocked=true、responsePostCount=3、uniquePostKeys=3。原断言没有降格：当前完整 92 项中唯一失败仍是 `R1: previously linked success must not unlock a newer unknown operation via old history`。

影响边界：证明 UI 错误解锁、把未知提交标记非 pending，并允许用户再点击发出新 key/POST；**不是后台自动重发，不证明真实供应商已双计费，也不是账本越权/重复结算证据**。但网络回执丢失是正常故障窗口，未知费用尚未查明即允许重复派发，须在开启收费 UI 前修复。

建议作者仅修改：
- `apps/client/src/ChatPanel.tsx`：每次建立新 pending key、或切换按 key 恢复目标时，清除旧 response 关联；更稳妥地将关联绑定为 `{key,responseId}`，只有属于当前 pending key 的响应才能更新该 key 的锁与 remember。单纯显示历史回答不能改变另一提交的 pending 状态。
- `apps/client/src/chat.test.tsx`：在现有 122 行“reading an older historical answer...”用例旁增加**先成功一次、再 unknown、再核验旧成功**的连续场景，断言锁仍在、原 key 不变/只读、跨视图 pending 仍在、第三次发送不产生 POST。可以移植本目录 review-interactions.test.tsx 首个探针，修复后保留严格断言。

## 实际验证

| 阶段 | Pass | Fail | Skip | 证据 |
|---|---:|---:|---:|---|
| 初始复制源码，作者原有测试 | 58 | 0 | 0 | author-tests.txt |
| 初始独立探针（含3个措辞匹配错误） | 15 | 4 | 0 | independent-first.txt |
| 修正措辞匹配后的独立探针 | 18 | 1 | 0 | independent-corrected.txt |
| 加真实路由字节消费，独立探针 | 20 | 1 | 0 | independent-final.txt |
| 首份快照作者+独立组合 | 78 | 1 | 0 | all-tests.json |
| **当前增量快照作者+独立组合** | **91** | **1** | **0** | latest-all-tests.json |
| 其中当前作者测试 | 69 | 0 | 0 | 同上，排除review-*.test.tsx |
| 其中当前独立探针 | 22 | 1 | 0 | 同上，review-*.test.tsx |
| 真实 FastAPI 路由 ASGI 合成仓储序列化 | 3 | 0 | 0 | api-wire-tests-final.txt |

不将不同阶段重复运行相加充当新增覆盖。当前 npm run build 实际通过，包含 tsc --noEmit，Vite8.3.5 32 modules，输出 index-D1xobFYp.js / index-FStC1zw1.css，仅临时目录。首轮 build-review.txt 的 5 个 TS 报错均在本人临时探针 RequestInfo 参数，已改 String(p)，不是产品错误。首轮 Python 路由探针 2pass/1fail 是合成服务错误类型构造不当：ChatError 基类不拥有 stream invalid_cursor，改合成服务子类暴露正确静态码后 3pass；原件/日志保留，不计产品缺陷。

独立通过的主要证据：
- 在已有包含 profile_memory 的 grant 上重新打开授权表单，所有勾选/明确同意仍未选，三层预算仍为空，没有默认正预算/自动写入。
- 终态 GET 核验还在等待时，分别切 topic、logout、cancel、按 key recover；忽略会返回私有旧正文的迟到回执，旧请求 signal 均 abort，没有第二次问题 POST。
- 已显示成功后 snapshot 授权过期409，清掉回答、引用、审计正文，保留原 key；未自动发问。
- SSE 序列缺口/批次缺口、重复、缺少事件尾部空行、comment-only30秒关闭均要求显式恢复；事件文本不直接变成已核验回答，不自动 GET 重连、不重新 POST。UTF8中文/emoji逐字节拆分和重复事件保持精确正文和批次。
- Python 通过真实 chat_routes 的 ASGI/StreamingResponse 生成成功 SSE/快照和有界 comment-only EOF；前端另消费这些**实际路由序列化字节**逐字节解析。Python断言默认 STREAM_SECONDS=30，再以 .025秒缩短轮询；前端30秒关闭使用虚拟时钟，未声称实际等待30秒或真实PG。409预检也在ASGI返回JSON而非SSE。
- 私有 credential/question/answer/memory 实际交互期间，Storage.prototype getItem/setItem均0次；个人记忆写入尚未回执时切主题范围或退出，不显示迟到私有回执；个人写入topic_id=null。
- unknown原月预留显示0.315803 USD、费用待核对，不显示已退款、不自动核账；人工释放仍需明确原因/核对人/确认。小数金额最小单位、六位小数和上限 round-trip精确；当前作者新增 unsafe金额测试也通过。

## 版本与范围

收到的作者初始 manifest 18文件/58测试。首次快照时 api.ts / ChatPanel.tsx / ChatSettings.tsx 已与其 hash不同；第一次运行期间又出现6文件并行增量，详见 author-manifest-comparison.json / concurrent-delta.patch。本人没有修改它们。为避免把旧结果套用新源码，已重新复制到 client-latest 并重跑全部当前69作者测试和23独立探针、build。最终 source-latest-before.json 与 source-latest-after.json **无漂移**。

UI-R1 的 ChatPanel.tsx 在这两轮测试快照中 hash 相同，准确当前源码行号如上。关键冻结 SHA256：

| 文件 | SHA256 |
|---|---|
| apps/client/src/ChatPanel.tsx | `22d3d1c737329d8c6bde921f26303b574b01f7e8379073467795dfb446060855` |
| apps/client/src/chat-stream.ts | `c2bcc659963e4aa5cfb8a5cc79271add217f6ad7b98d8624768db8080399310d` |
| apps/client/src/ChatSettings.tsx | `b8a85c398da7485e5d0d31784de303554ce028d0853ece0d31d2396b2ba2129f` |
| apps/api/vka_api/chat_models.py | `4de7cd8339d8cfd6a1693dfa1a9917068af2c29e66d554e4cd48cf2fa75b4dd9` |
| apps/api/vka_api/chat_routes.py | `b60f822c8c75c741627d23abc50d44a83bec748a4cc45eb6dbc3072f3bcb69eb` |

完整源码hash在 source-latest-before.json；精确命令、cwd、退出码、阶段结果、探针hash在 execution-receipt.json。最短重现：

```sh
cd /private/tmp/vka-dev013-ui-review/client-latest
env -i PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:/usr/bin:/bin \
 DEBUG_PRINT_LIMIT=800 NO_COLOR=1 node node_modules/vitest/vitest.mjs run \
 src/review-interactions.test.tsx --reporter=verbose
```

依赖复用已有node_modules，未安装。临时快照只修改自身 vite.config.ts 的 cacheDir；最终快照的 node_modules 顶层为临时自有目录，依赖条目只做符号链接，Vite/cache/build落在本临时树。首个测试运行用整体node_modules链接，Vite曾创建/清理既有依赖目录下临时配置bundle；检查其 .vite-temp 为空，后续改为临时自有目录隔离；未修改任何依赖包或配置源码。SDK两文件仅对hash确认冻结，没有重新实现/审查/测试。

未跑：真实浏览器/窄屏/CSP/辅助技术、真实同源HTTP监听部署、PG/实际chat_service端到端、真实DeepSeek及账单。路由测试仓储为明确合成对象，不替代主正在进行的PG/API集成。不签收UI-R1，也不代替整个DEV013最终验收。
