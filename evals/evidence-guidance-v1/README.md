# DEV018 证据状态与拒答引导验证

版本v1.0.0；2026-11-05；Codex。任务真源 [DEV018](../../docs/tasks/DEV-018.md)。范围是执行路径分类、规范拒答及显式补资料交互，不评判真实模型的语义正确率。

|证据|结果/范围|
|---|---|
|main/offline-03.txt|369定向Python测试，包含新增23项；旧offline-01错误路径exit4/无测试不覆盖|
|main/pg-02-full.txt|321真实PG通过，4专用Redis测试因没有独立实例跳过；8项新增API/SDK/费用/持久回归|
|main/commands.json|准确命令、exit、结果；本机普通隔离PG，无用户数据或外呼|
|main/package-check.json|0.16.0 wheel SHA及5个变更Python模块的字节一致性，非完整部署验收|
|author/frontend-receipt.md|Pauli 174前端测试（49新增）、类型检查/构建及源码hash；包含一次证据包装脚本失败|
|main/BROWSER.md|真实Ego Lite + 临时PG/API/SDKMock，拒答/零候选/主题跳转/恢复key通过；截图已检查，夹具清理完成|
|reviewer/report.md|James独立PASS：486离线、132PG、23探针（18PG）、174前端/build通过；源hash绑定71421a3|
|ARTIFACTS.json|本票冻结证据的相对路径、SHA256；不包含会变化的本README和清单自身|

所有文本模型请求使用真实Agents SDK + 显式MockTransport；向量为合成fixture，未重跑BGE，因为检索算法/权重未改。本次无候选测试显式控制检索返回空集合，不宣称实际未知问题已经不返回相似候选。模型拒答fixture故意含“火星”等错误断言，验证持久化前规范拒答；真实模型能否正确选择拒答仍未评测。

原始文件只追加不覆盖；main/与author/、reviewer/区分实际执行者。临时构建包、浏览器control文件/令牌、PG数据不提交。重新运行必须使用新的输出路径，测试可能重叠不可累加。

## 版本记录

|版本|日期|修改者|内容|
|---|---|---|---|
|v0.1.0|2026-11-05|Codex|登记主/作者实际验证、显式跳过、包和模拟质量边界；待浏览器与独立签收|
|v1.0.0|2026-11-05|Codex|主浏览器与独立签收完成、冻结证据入口；保留原失败及真实质量限制|
