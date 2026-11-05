# DEV032：失败后恢复与任务轮询

版本v1.1.0；2026-11-06；任务docs/tasks/DEV-032.md。合成业务数据、已有依赖；真实浏览器与正常PG/API，失败仅由浏览器注入一次只读响应，不触发异常信号或真实供应商。

## 问题、修复及证据

|问题|修复|验证|
|---|---|---|
|保存/忘记成功，随后读取失败，busy永远不释放，刷新不可用|读取失败恢复刷新按钮；ready仍false，新写入禁用，只有有效GET后恢复|主两反例修复前失败；真实页面保存与忘记后各注入一次GET503，显式刷新恢复，每步仅原始一次POST|
|记忆列表未核验格式/范围，错误主题内容可能展示，null列表会破坏渲染|进入状态前核验scope/topic、字段、合法内容、唯一key与安全CAS版本|主跨scope反例修复前失败，该阶段9新用例+原3共12通过|
|Jobs隐藏→恢复或refreshVersion变化时，旧fetch/JSON未结束就再次查询|跨effect保留在途Promise，等待旧请求真正结束，再发最新读取；迟到结果不通知成功|作者fetch/JSON/刷新版本反例，单在途和旧回调隔离通过|
|Jobs非法列表进入渲染，取消未知期间可能恢复读取|回执先核验形状、主题、任务结构、20项/has_more和唯一ID；取消回执校验；结果未知显式刷新|作者初始11反例失败，另2渲染异常；修后Jobs/robustness/polling共18通过。真实浏览器注入jobs:null，页面存活且可显式刷新回真实任务|
|合法主题personal与个人范围key相撞，旧删除确认可能带入个人范围|profile与topic:前缀互斥身份，切范围卸载旧状态/请求|独立先7通过2失败，原9反例复跑全通过；最终页面同key/同version切换清确认且无POST，两边资料保留|

## 验证口径

主全前端23文件483通过；typecheck/构建通过。全套首轮482通过1失败，原session测试fixture使用非法inputs:[]，与真实ImportJobReceipt min_length=1矛盾；改为已有job.inputs，保持原目录刷新断言，重跑483通过。不是放宽生产校验。最初typecheck新测试unused imports失败已纠正，原日志保留。

0.30自身包editable/wheel均offline、no new dependencies，70外部lock记录不变，wheel与API源码一致（main-package.json）。不重复无关后端/真实模型质量/备份恢复测试。独立最终Memory9+Jobs7共16唯一场景签收，见reviewer-independent/REPORT-fix2.md；原失败日志/测试未被覆盖。Fix2后主定向13记忆及typecheck/build通过，未重跑完整前端套件，不声称全量484通过。

真实浏览器证据main-browser-memory-save/forget.json、main-browser-jobs.json。注入只替代一次GET响应，真实POST和后续GET仍经过API/PG；没有代替数据库写成功，也没有自动重发业务写入。只提交合成结果，不提交token/control/数据库/浏览器状态。

最终Fix2页面证据main-browser-scope-isolation.json；两自有合成根正常stop(exit0)，stopped/pid不存在/socket空及精确token/DSN扫描后清理，Ego21已finish、两成员关闭。未调用真实模型/外站，见main-lifecycle.json。浏览器登录前两次按钮定位失败（可见箭头为aria-hidden、button无type属性），核对DOM后用唯一按钮继续；未重复业务写入。文档收口脚本首次因stdin编码解析失败且未执行，改用项目venv并显式UTF-8后继续。

若底层被取消的请求永远不结束，Jobs会继续等它结束，避免创建并行查询；正常fetch的abort/45秒请求超时仍由既有Api处理。本轮不新增自动写重试、供应商或权限。

## 主执行命令

在apps/client中以现有Node24 PATH运行vitest全套、定向memory-recovery/memory、tsc --noEmit、npm run build，原输出分别为main-client-fixed.log、main-memory-fix2.log、main-typecheck-fixed.log与main-build-fix2.log。作者和reviewer命令见各回执；主实际页面观测为四份main-browser-*.json。wheel/offline元数据和外部lock不变见main-package.json。

## 版本记录

|版本|日期|成员|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|缺陷与修复、反例/回归、真实页面故障恢复和范围；独立结果见最终任务票|
|v1.1.0|2026-11-06|Codex|补独立P1范围确认修复、16场景签收与最终真实页面/正常清理证据；保留全量和定向口径|
