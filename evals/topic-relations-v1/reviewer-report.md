# DEV037 独立复核回执

2026-11-06，主整合版限定复核暂缓签收。三组合成 ASGI 全部通过，三个 Node 24 / jsdom 工作区场景中两项通过，一项失败。输入名前置 U+FEFF 的问题已修复。当前仍有一处可重复的旧证据展示问题。

## 当前复现

1. 打开 topic-a 的资料工作区。用真实 ASGI 回执显示索引修订 4 的路径「根 → 至 → 桥 → 至 → 终」。
2. 让正在等待的任务列表请求返回一个成功的索引任务。其 generation 不同，result_index_revision 为 5，result_current 为 true。
3. 页面已展示「结果仍是当前有效索引」，同时保留来源 src-62 的旧引文。期望清除旧图，并使仍在途的旧查询失效。

对应 reviewer-ui.test.tsx 的第二个场景。Jobs.tsx 第 69–71 行识别新成功任务并通知工作区。Workspace.tsx 第 79 行的回调重读来源并通知目录刷新，第 80 行用于重建 SearchPanel 的 searchVersion 没有增加。源文件版本见 reviewer-integrated.sha256，失败 DOM 片段见 reviewer-integrated-ui.log。

## 已验证的边界

- 当前路由经过 LocalHTTP、SearchService 及 IndexRepository 的实际主题读方法。62 个无关片段排在目标之前，后两个片段仍能组成正确方向的路径。返回根的环和自环均排除。第 65 个片段没有声明，查询空实体匹配仍整次返回 422 relation_scope_limit。64 块内无匹配时返回空 edges、paths 和 evidence。
- 直接边优先。16 条直接边占满时，两跳扩展不能挤掉直接边。恰好 16 条边、恰好 12 条路径没有误报，存在被省略的可达边或第 13 条路径时 truncated 为 true。入向路径沿事实顺序「源 → 前 → 根」。逐条核对引用的来源、版本和码点切片，evidence 恰好是返回边使用的完整片段，各 chunk_id 唯一。
- 使用同一来源名，在不同 owner、不同 topic 中各放一条同实体声明。真实仓储生成的可见性 SELECT 在内存 SQLite 合成行上执行，仅适配参数和 PG 文本转换语法。当前版本从旧切为新后，即使旧 embedding 仍在物理表也只返回新版本，逻辑删除后返回空集。他人和他题的引文均未交付。
- 静态核对 PG 读路径在同一 scope 锁内绑定 owner、scope、token、profile、租约代次，并比较当前 active_generation_id 和 index/data revision。SQL 只从注册的物理代次表取未删除、当前版本且归属该 owner/topic 的来源，LIMIT 65 后再验租约。合成游标在读后模拟过期，整次失败并释放租约。代次变化、index revision ABA、data revision 变化、未就绪返回 409，清除主题返回 410。
- reviewer-wire.json 保存真实路由的双向响应。整合 UI 接受该证据格式，入向路径按事实方向展示。查询 ABA 后迟到的旧 JSON 无法覆盖新结果，跨主题迟到的旧 410 无法清除新结果。前置 U+FEFF 的请求被 UI 和 API 一致拒绝。

## 重跑

在仓库根目录依次运行以下两条命令。第一条产生第二条消费的合成回执。未启动 PG、浏览器或外站，也未执行安装、DEV015 或产品/Git/BM 写入。真实 PostgreSQL 隔离和事务并发验收由主负责。

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q evals/topic-relations-v1/reviewer-asgi.py
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node apps/client/node_modules/vitest/vitest.mjs run --config evals/topic-relations-v1/reviewer-vitest.config.mjs --configLoader native --reporter verbose
```
