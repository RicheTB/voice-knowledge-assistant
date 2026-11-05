# DEV032 独立复核

结论：**Memory 暂不通过；Jobs 本轮定向复核通过。** 2026-11-06，Node v24.22.2 / Vitest 5.1.0 / jsdom；全部合成 fetch/DOM 故障注入。基线及当前 HEAD：`537c8a47de6802f52e0caf07cf1dd3a17c2f1ad0`，分支 `task/DEV-032-recovery-bugs`。读取 AGENTS v0.3.0、CONTRIBUTING v0.6.0、README、ARCHITECTURE、DEV-032 任务票；Jobs 交付后才审阅，作者证据仅读 `author-receipt.txt`，未重跑或计入作者测试。

## 唯一阻断：P1 Memory 范围 key 碰撞

位置：`apps/client/src/MemoryPanel.tsx:26`，`key={personal ? 'personal' : topicId}`。

`personal` 是合法主题 ID。当该主题切换到个人记忆时，两边 key 相同，React 复用 MemoryScope；只运行一次的 load effect 不重载，旧 memories、editing、forget、ready 与在途请求都未隔离。

两个独立反例：

- 主题 `personal` 已读取后切个人范围，仍显示 `TOPIC_ONLY_SYNTHETIC`，未发个人 GET。
- 在主题中点击“忘记”后切个人范围，旧确认仍在；点击实际发送 `POST /v1/memories/delete`，body 为 `{topic_id:null,key:"review-key",expected_version:7}`。若个人同 key 版本也是 7，会删除未在该范围核对过的个人记忆。

这是基线已有、与本票范围恢复直接相关的问题，不是新校验引入的回归。建议 key 使用互不相交的范围命名，例如 `profile` 与 `topic:${topicId}`，确保切范围卸载旧请求和状态。未修改产品。

证据：`memory-before.log` 原件，9 项中 **7 passed / 2 failed / 0 skipped**，无未处理异常；两个失败为同一个 finding，不算两个缺陷。检查时 Memory SHA-256：`59723fd3b35d19900e71c6065ac14b040d087f5eb5f462c4c13b1ddecf45e7e3`。

## 已通过的独立覆盖

Memory 其余 7 项：新增写入成功后的网络、JSON 解析、字段形状三种读回失败仅开放 GET 恢复；未知 POST 连续经历网络/JSON GET 失败仍锁写，合法刷新后使用新 CAS；迟到写回执在普通范围切换/卸载后不触发读回；合法 profile/null 投影接受 128 字符键、2000 个 astral 字符及换行/tab。

Jobs **7 passed / 0 failed / 0 skipped**，见 `jobs-final.log`：多次 refreshVersion/主题 effect 更替与可见性切换，在旧 JSON 忽略 abort 后最终拒绝前只保留一条列表请求；旧主题取消成功/畸形回执均不取消当前读取、不触发旧回调；后台收到 cancelled=false 在前台才恢复 GET；嵌套无效 input 的 succeeded 行不展示、不触发回调；合法混合终态、失效历史 success、全部 8 个 error_code 与 16 inputs 被接受；只调用最新 onSuccess；卸载后迟到 JSON 不回调/轮询。

Jobs SHA-256 与作者交付一致：`5f1fb07be9be61995f3c12dee59aeab33eb936ff099b215e4f1ae698086a65d5`。检查 `workspace.py:271` 的 LIMIT 21→20/has_more、`import_jobs.py:199` 投影、`import_routes.py:71` 的 inputs 1–16/raw_size 1–65536、`chat_routes.py:316` 与 `chat_store.py:188` 的五字段 Memory/profile/null 契约，未发现本次 Jobs 校验误拒真实合法投影。主 session fixture 的空 inputs 不符合该 API 契约；主修正/全量结果不计入独立验证。

## 精确命令与回执

cwd 均为 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。仅复用已有依赖，创建 `reviewer-independent/node_modules -> ../../../apps/client/node_modules`；**该 symlink 与 cache/ 均排除提交**，不安装依赖，不改 Git ignore/index/config。

```sh
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH apps/client/node_modules/.bin/vitest run --config evals/recovery-bugs-v1/reviewer-independent/vitest.config.ts evals/recovery-bugs-v1/reviewer-independent/memory-independent.test.tsx > evals/recovery-bugs-v1/reviewer-independent/memory-before.log 2>&1
# exit 1; 7 passed / 2 failed
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH apps/client/node_modules/.bin/vitest run --config evals/recovery-bugs-v1/reviewer-independent/vitest.config.ts evals/recovery-bugs-v1/reviewer-independent/jobs-independent.test.tsx > evals/recovery-bugs-v1/reviewer-independent/jobs-final.log 2>&1
# exit 0; 7 passed
PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH apps/client/node_modules/.bin/tsc --noEmit -p evals/recovery-bugs-v1/reviewer-independent/tsconfig.json > evals/recovery-bugs-v1/reviewer-independent/typecheck.log 2>&1
# exit 0; reviewer tests/imported product typecheck only
```

独立唯一场景共 16 项：14 通过、2 失败；不与作者次数累加。首次测试配置把 root 放在 reviewer 子目录，导致根外 setup 导入失败，`memory-initial.log` 保留原件：exit 1 / 0 tests。随后把 root 调整为仓库、include 严格限定 reviewer 文件；这是工具配置失败，不算产品失败。

完整审查文件 hash 见 `reviewed-sha256.txt`。当前报告仅批准所列 Jobs hash；Memory 待作者修复后复跑同一反例，不授权整票完成。未运行 PG、browser、build、联网、安装或 DEV015 信号探针；未修改产品、作者测试、Git 或 BM；主真实 PG/浏览器与作者日志均未作为独立证据。
