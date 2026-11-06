# DEV036 独立限定复核

结论：**PASS（本次授权的后端/纯数据/合成 ASGI 与冻结前端范围）**。未发现需要返工的阻断缺陷。实际 API 路由生成的 JSON 已由当前前端解析并展示；失效时整批拒绝、清理旧结果的检查通过。此结论不替代真实 PG、浏览器视觉检查或整票最终集成验收。

复核日期：2026-11-06。已读 AGENTS.md、README.md、CONTRIBUTING.md、ARCHITECTURE.md、docs/tasks/DEV-036.md。按本次用户授权，不执行本地规范中的 Git/BM 写入或共享任务票更新。没有修改产品代码、Git/BM，没有启动 PG/browser、访问外站、安装依赖或执行 DEV015 探针。所有新增测试、日志、临时文件均位于本目录的 `reviewer-*` 文件或目录下。

## 版本依据

以工作区文件 SHA256 为准，不以未核验的 Git head 代替。完整清单和 Python 依赖版本见 [reviewer-baseline.json](reviewer-baseline.json)。

| 文件 | SHA256 |
|---|---|
| evidence_relations.py | 22db95a4c826cfac922ee37851955497f21b90fa4cb457cba16cf94572ac4576 |
| search_routes.py | 99d4673e2fe279a4ec2addc7474bc7b990dcf024a1ee267d42876e98cb09edb9 |
| SearchPanel.tsx | 430e2f0d01bd17d65c59e1a1501fa0a9a316061311109b1e4782fff162a4cbf7 |
| Relations.tsx | c41546f2779ce494b321e6647d528f1c4f2232a6ea5593e478f8c7ac81bf1f53 |
| relations.test.tsx | 2eda05bd9744d7fcf39577529f87c96082abdd532ee6732d43fb2e57e97a822f |

Relations.tsx 按主整合后的完整标记、重复边/路径/候选校验版本复核。作者测试文件在复核前后整合过链接断言；最终执行对应上表 hash。SearchPanel.tsx 和 Relations.tsx 在独立测试期间未变化。

## 可复查的关键反例

1. **完整路径与真实协议**：真实 LocalHTTP → search router → SearchService → 合成仓储，再由 relations router 重验并投影。正文为 23 个前缀码点，加 `😀e\u0301前缀` 和两条声明；第一条完整标记在来源 `[28, 51)`，版本为完整合成正文 UTF-8 SHA256。两块重叠只保留一次引用，输出两条边及 `[[0,1]]`。逐项核对来源切片、块内切片、完整 quote、去空白字段和来源 hash。[reviewer-wire.json](reviewer-wire.json) 保存真实响应；独立 UI 测试直接导入该文件，核对显示、来源版本、区间、路径链接及请求体。UI 请求仅带三字段 snapshot 和候选 chunk_ids，响应带 profile_id。
2. **完整性优先于可展示性**：即使第二块只是第一条声明的重叠副本，该块丢失仍返回 `409 snapshot_changed`，不能因其他块足够构图而返回部分结果。未知但格式合法的 chunk_id、全部缺失、重验期间变化同样拒绝；generation/index/data 变化和 revision ABA 均拒绝并释放租约。profile 不匹配在申请租约前返回 409，purged 返回 410，存储及 release 失败不伪装成功。
3. **owner/topic/profile**：客户端顶层与 snapshot 注入 owner/topic/profile/lease 等字段为 422，query 注入为 400，错误 bearer 为 401，拒绝前不调用仓储。实际 SearchService 调用始终使用服务端 owner；跨 topic 合成仓储拒绝被映射为 409。另静态核对 IndexRepository 的 owner/scope/profile 租约绑定、同 scope 锁下的当前 snapshot 比较，以及可见 SQL 的 owner/scope、当前版本和未删除过滤。这里的动态隔离测试使用替身，不声称执行了真实 PG 隔离验证。
4. **Unicode、标记、限额**：astral 字符和组合附加码点均按 Python 码点/JS Array.from 对齐。拒绝缺标记、自然语言猜测、ASCII 分隔替代、额外分隔符、空字段、自环、控制/格式/代理/行段分隔字符；64/32/64 码点边界、同位置重叠去重和稳定引用通过。16 条边、12 条路径恰好满额不误报 truncated，第 17 条边/第 13 条路径才截断；两跳循环不输出。
5. **UI 伪造与迟到**：独立挑战来源/版本/chunk、四字段 snapshot、UTF-16 偏移误用、越界/零长/小数区间、伪 quote/字段、自环、重复候选/重叠引用/路径、反向/越界路径和数量超限，均拒绝。分别执行仅改查询、仅换主题、查询 ABA、改候选数、卸载期间的慢 JSON 迟到；旧成功/旧 409 均不能覆盖或清空新一轮已展示关系。409/410 在关系已展示后清除图和全部旧正文；resolve 失效也清除图；resolve 接管后迟到关系不能复活。

## 实际执行与证据

| 检查 | 结果 | 证据 |
|---|---|---|
| 独立后端/纯投影/ASGI | 57 passed，0 skipped | reviewer-backend-test.py、reviewer-backend.log、reviewer-backend-results.xml |
| 现有搜索路由与核心回归 | 371 passed，0 skipped | reviewer-existing-backend.log |
| 独立 UI + 作者关系/搜索回归 | 64 passed，0 skipped，其中独立 44 项 | reviewer-ui.test.tsx、reviewer-ui.log |
| 冻结前端 TypeScript | exit 0 | reviewer-typecheck.log（成功为空） |

合计 492 项通过；其中新增独立检查 101 项。后端为 Python 3.11.16 / pytest 9.2.0；UI 为现有 Vitest 5.1.0 / jsdom，不使用浏览器。UI 日志中的 Node 原生 Type Stripping 提示不影响结果。没有运行安装、真实模型、收费调用或真实 PG；未重复作者构建。

以下命令均在 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant` 执行。先执行独立后端以生成 UI 使用的真实 wire fixture。

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider evals/evidence-relations-v1/reviewer-backend-test.py --junitxml=evals/evidence-relations-v1/reviewer-backend-results.xml --basetemp=evals/evidence-relations-v1/reviewer-pytest-tmp -q > evals/evidence-relations-v1/reviewer-backend.log 2>&1

PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider tests/test_search_routes.py tests/test_local_search.py --basetemp=evals/evidence-relations-v1/reviewer-existing-tmp -q > evals/evidence-relations-v1/reviewer-existing-backend.log 2>&1

node apps/client/node_modules/vitest/vitest.mjs run --config evals/evidence-relations-v1/reviewer-vitest.config.mjs --configLoader native --reporter verbose > evals/evidence-relations-v1/reviewer-ui.log 2>&1

(cd apps/client && node node_modules/typescript/bin/tsc --noEmit --incremental false > ../../evals/evidence-relations-v1/reviewer-typecheck.log 2>&1)
```

## 明确验收

本切片的独立限定门禁通过：真实响应与 UI 协议一致；来源版本与 Unicode 区间可复查；不展示部分或失效的关系；过期响应和跨查询/主题迟到不能恢复旧图。没有新增待修复项。真实 PG 路径与视觉体验不在本次授权范围，协调者按独立证据合并最终签收。
