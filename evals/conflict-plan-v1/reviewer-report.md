# DEV-040 独立复核

**最终签收通过。** 第二次修复关闭了第一轮修复遗留的两个同一响应并发反例。以下按冻结轮次区分证据，首轮服务端 17 场景、UI 7 场景沿用当轮结果，第二次修复只做定向复验。

## 第二次修复最终签收

用 fix1 原样的 --trace-overlap 再现相同点击顺序。“核验当前响应”和“重连 / 重取快照”都没有发出竞争 GET，计划请求在 409 交付前均未被取消；交付后两项均为 0 条引用、0 条历史，无旧手动按钮和定向草稿。reviewer-fix2-overlap.txt 退出 0。第一次失败的 reviewer-invalidation.txt、fix1 失败的 reviewer-recheck.txt 和 reviewer-overlap.txt 单独保留。

reviewer-lock.cjs 另从实际按钮断言这两条路径的 disabled 状态，确认所有读取保持 GET。四个释放场景覆盖选择成功返回手动草稿、可恢复的 503、页面隐藏再恢复及切走视图再返回。页面隐藏和视图卸载均触发 abort；故意交付迟到的成功体后，界面仍停在当前会话，没有转草稿。每种场景都能再次显式发起当前响应 GET，回执显示后两个按钮均可用。6/6 通过。第二次冻结源文件哈希在 reviewer-fix2.sha256。

最终两条命令从仓库根目录执行，退出码均为 0：

```sh
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node evals/conflict-plan-v1/reviewer-recheck.cjs --trace-overlap
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node evals/conflict-plan-v1/reviewer-lock.cjs
```

## 首轮证据

- 进程内 TestClient 运行实际鉴权、中间件、计划路由、快照读取、权限/版本判断和手动补采参数校验。17 个请求均得到预期结果。资料版本变化为 409 snapshot_changed，记忆版本变化为 409 context_changed，撤销模型授权为 409 authorization_changed。已存在的其他主题、同主题其他 owner 的响应均为 404；伪造 owner 查询为 400，错误令牌为 401。缺少分类的历史 answered 与 insufficient_evidence 均为 409 plan_unavailable，另覆盖 running、failed、cancelled。
- 两个最长 128 字符来源 ID；普通、2000 个非 BMP 字符、内嵌换行、制表符、合成已保存 C1 问题。两条步骤都保留来源，原问题不可用时回退。每条步骤都能带 conflicting_evidence 通过 supplement_spec。C1 属于持久行防御性输入。正常操作的成功/拒绝请求均未改变已有合成行计数器。
- 7 个独立 App 场景。把 ASGI 实际成功响应交给 React/jsdom，核对两种选择、可编辑、网址/两个限制初始为空、补齐后提交按钮可用。只读取历史回答，不发送新问题，整个过程无 POST。换视图或换主题后延迟选择返回，独立打开的手动草稿仍保留用户输入。替换第二份引用版本或返回失效时，禁止定向转入。
- 首轮针对父会话未清理的 3 个 409 复现均失败。每次仍有 2 条引用和 1 条历史，可从旧手动按钮把原问题复制进草稿。原日志 reviewer-invalidation.txt 完整保留。

## 第一次修复的定向复验（历史失败）

- 原 3 个 409，以及 404 not_found 和 410 topic_purged，均清除父会话当前引用、审计正文和旧手动入口。5 个场景均未转入草稿。
- 在选择期间手动刷新历史，计划 409 先返回，随后到达的历史 200 无法恢复旧内容。
- 另外两条路径可重现旧内容显示。选择的第二个计划 GET 在途 → 用户点击同一响应的“核验当前响应”或“重连 / 重取快照” → 父会话清除当前响应，计划组件卸载 → 传输层返回 409 → 后发的同一响应读取交付较早快照的 200。两条路径中，返回 409 **之前**计划请求的 AbortSignal 均已 aborted。页面按存活请求的 200 重新显示两条引用，一条历史及旧手动按钮，均未自动转草稿。测试采用可忽略 abort 的延迟传输，客户端未消费被取消请求的 409。此处覆盖的是并发读的显示时序，不是已消费 409 后仍继续使用旧计划，也不是服务端在授权撤销后重新放行。若要求同一响应在选择期间只有一个有效核验，可在该期间串行化同一响应读取。
- 修复后复验仅运行新失效路径和并发场景，未重跑上述首轮通过的场景。reviewer-reviewed.sha256 / reviewer-fix.sha256 分别记录首轮及复验源码。

## 首轮和第一次修复命令

从实际共享仓库根目录执行。下面前两条为首轮，后两条为修复后复验。

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python evals/conflict-plan-v1/reviewer-api.py
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node evals/conflict-plan-v1/reviewer-ui.cjs
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node evals/conflict-plan-v1/reviewer-recheck.cjs
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node evals/conflict-plan-v1/reviewer-recheck.cjs --trace-overlap
```

首轮失效复现命令为同一个 reviewer-ui.cjs 加 --invalidation。首轮正向日志 reviewer-api.txt、reviewer-ui.txt；修复复验日志 reviewer-recheck.txt 和 reviewer-overlap.txt。第一次修复冻结时两个复验命令对上述并发断言退出 1；第二次修复结果见顶部。

## 实际边界

数据库为已有合成行的内存 SQLite，执行产品 owner/topic/response 查询、会话删除条件及授权判断，适配 SQL 参数、PG 锁函数和 FOR UPDATE。阻断 psycopg.connect 与 socket.connect，未连接 PG、供应商或业务服务。快照读取复用 owner_context 的幂等 INSERT；这里的“无副作用”限已有行未变、无任务提交、无外部连接和模型调用。未验证真实 PG 事务隔离、真实供应商或浏览器网络时序。UI 在内存构建，使用 jsdom/fetch 合成传输，未实际提交手动表单。只写 reviewer-*，未安装或运行旧套件，没有操作 Git、basic-book 或 DEV015 探针。
