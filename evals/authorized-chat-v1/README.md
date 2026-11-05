# DEV013 授权对话验收证据

版本v1.0.2，2026-11-05；主Codex整理，原件逐字复制。任务真源../../docs/tasks/DEV-013.md。所有资料、账号与用量均为合成；真实SDK配MockTransport，不代表DeepSeek在线兼容性、回答质量或账单已验收。

|归属|最终证据|实际结论|
|---|---|---|
|主Codex|main/offline-final.txt、main/pg-final.txt|2258离线通过；281真实PG通过/4专用Redis跳过；自建PG重启持久事件通过|
|主Codex|main/package-final.json|0.14.0隔离wheel、50资源、10 CLI、API启停；污染父PYTHONPATH仍核对安装来源|
|Peirce账本作者|billing-author/RECEIPT-late-settle.md|88离线/54真实PG，原token late settle及人工释放竞争|
|Hegel SDK作者|sdk-author/REPORT.md|184实际SDK边界通过；非秘密严格usage跨错误保存|
|Meitner后端独立|backend-review/recheck-r4-final/BACKEND-SIGNOFF.md|R1/R2/R3/R3b/R4关闭；最后8真实socket HTTP/PG/CLI探针通过；完整范围及前轮证据在报告|
|Tesla页面作者|ui-author/receipt.txt、hover-receipt.txt|71行为测试/build；随后纯CSS build，行为源码未改|
|Hegel前端独立|ui-review/r1-revalidation/RECEIPT.md、hover-revalidation/RECEIPT.md|71作者+23独立=94通过；路由ASGI wire3通过；UI-R1关闭，CSS仅静态增量核对|
|主Codex浏览器|main/BROWSER-ACCEPTANCE.md及browser-final-*|最新构建实际loopback/PG/React/SDK合成问答、取消/unknown/人工核对/重启恢复/退出；390px窄屏|

测试集合重叠，不相加。独立实现者不签收自己的实现：Hegel的SDK由Meitner复核；Hegel前端复核对象是Tesla源码。主汇总不冒称独立亲跑了包/浏览器。

原失败保留：SDK已知usage丢失；重复取消使后台结算/fail线程脱离槽；SSE背压期间撤权/自然到期/明确忘记后仍发送缓存正文；旧历史A误解锁unknown B。原探针及旧失败日志未降低断言；最后报告绑定源码hash。沙箱RSS monitor19失败后授权自有进程检查重跑通过；HTTP初轮测试调用了不存在的方法，修测试后11通过；build-final.txt是uv路径写错，corrected才通过。早期日志仅作历史，不作为最终版本通过证据。

原始失败日志/补丁带尾随空格，SSE原件有必要的结束空行；完整git diff --check对原件有空白告警，非evals源码/文档检查通过。保留原始字节，不把原件格式告警误报为实现检查全绿。

artifact-sha256.json记录复制原件、原路径、字节数和hash；机器临时路径是来源，不是共享依赖。探针源码以.py.txt/.tsx.txt保留原字节，避免被仓库自动收集；部分独立运行器含原绝对路径，重放应在隔离临时目录按相同依赖/自建PG契约调整路径，不能连接个人库。归档不含临时数据库、控制文件、凭据、node_modules或权重。

final-source-sha256.json冻结可执行源码、测试、构建配置和验证脚本；后续纯文档/发布记录不改变实现。停用chat开关可保留账本/对话并回退服务；完整旧版本数据库恢复由DEV015单独验收。GitHub发布失败不等于工程未做，但也不算交付成功。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|归档DEV013分角色原件、失败复验及最终工程证据，明确模型和发布边界|
|v1.0.1|2026-11-05|Codex|补原始证据空白告警与源码检查边界，不改原件|
|v1.0.2|2026-11-05|Codex|补齐独立最终前端探针原件和各次PG运行回执，版本表连续性修正|
