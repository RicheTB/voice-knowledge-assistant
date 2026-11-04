# DEV011 本机工作区验收

版本v1.1.0，2026-11-05，主Codex汇总。只用合成TXT、固定本机BGE-M3 FP32、自建PG17 Unix socket/API；无收费推理、用户资料或既有数据库写入。工程验收不代表完整MVP或模型无答案质量放行。

|验证/执行者|结果|原件|
|---|---|---|
|主完整离线|1799通过24.51秒|offline-frozen.txt|
|主真实PG|164通过56.53秒，4专用Redis用例显式skip|pg-delivery.txt|
|主执行独立3PG|3通过1.63秒，包含来源截断/更新/删除、并发名称、同时间任务排序|independent-pg.txt|
|主页面测试/类型/构建|24通过1.88秒；严格tsc与Vite通过|client-tests.txt、client-build.txt|
|主合并独立边界|55通过1.83秒，含编码路径及迁移PG环境隔离|review-fixes-final.txt|
|主真实浏览器|上传/Worker/检索/重验、未知恢复取消、删除409、窄屏、键盘、重启和退出|browser-verification.json、screenshots/|
|主最终实际HTTP|6项：换行别名400，壳200，业务401，Host/Origin403|real-http-boundary.json|
|主0.12.0隔离安装|35源码/SQL资源hash、8CLI帮助、实际API启动关闭；无dev/embedding|package-verification.json、package-run-final.txt|
|Noether独立复核|55边界、24作者页面+4额外独立、前端逐字节重建、35安装资源与40源码hash|independent-source-review.md、independent-source-manifest.json、independent-client-build.json、independent-wheel.json|

这些是重叠集合，不能累加为测试总数。Noether没有亲跑PG、模型或浏览器；独立3PG由主执行。Copernicus只实现apps/client的28文件并做24个mock行为测试，真实成员ID与分工见docs/tasks/DEV-011.md。最终独立PASS原件已纳仓independent-final-signoff.md/.json，绑定冻结实现28708f15b6a88b79e62de91a0e987e0c17a75d3f及tree902a84ea80bac30de9cfea2aef33002f1508c333；GitHub状态以任务票所链PR9为准。

## 真实流程及边界

最终页面JS SHA256为18961056cbb40370a672dd5d2eecb7eff17eac7777b3af793dc76710373182c9，CSS为875891399c65a95d489eecc153a4c8fcc1c5e511f75e2dfff218fc82dc47dc59。API同源生产构建经过实际浏览器CSP执行，不使用Vite开发代理。

三TXT通过文件输入提交到自建PG队列，真实监督Worker发布active代，网页真实query返回3候选、PostgreSQL首位，随后resolve回传当前原文。最终Worker4.844秒、采样进程树峰值RSS1642004480字节，是单次观察而非SLO。模型质量边界沿DEV010，没有拒答/生成回答承诺。

故障注入仅在浏览器包装fetch：先等待真实POST得到202，再抛出合成网络错误；服务端提交真实发生。页面显示unknown、保留key并禁新提交，GET同key恢复，实际取消queued任务；计数确认仅一次POST。实际tombstone合成来源后resolve409，候选和已核验正文都清除。最终修复版重新创建夹具重复正常链路，任务成功自动刷新目录。PG真实重启后主题/3来源/成功任务恢复。token扫描确认不在DOM/storage/cookie，刷新/退出清页面；浏览器扩展自己的无关storage键没有被应用创建，也不为测试清除用户数据。

截图只含合成资料；390×844是浏览器模拟窄屏，不是实体手机或读屏器验收。键盘Tab/Enter登录通过。两套临时PG/API均正常停机清理，唯一ego TaskSpace已finish，无日常用户数据库部署。

## 失败原件与修复

- pg-initial.txt：旧迁移枚举漏004，1失败160通过；补预期后pg-final.txt为161通过，再纳入独立3用例后pg-delivery.txt为164通过。
- offline-initial.txt：沙箱真实进程/RSS监督19失败；原监督业务不变，允许只读进程观测后59子集通过（process-permissions-recheck.txt），完整1744通过（offline-final.txt）。
- independent-pre-review/round2：三P2为错误后前台自动轮询、编码换行路径绕过壳边界、夹具迁移继承PG环境；均复现后修复复验。另修主浏览器发现的副栏目录元数据陈旧。
- review-fixes.txt：整合独立探针时模块名未改全，收集失败；修正导入后55通过。offline-delivery.txt：新入口400契约导致两条旧422预期失败；仅改显式换行参数预期，保留服务未调用断言，最终1799通过。
- 浏览器首个重启探针只等任务而太早读取异步来源，改为等待来源请求完成后复验；未改产品，见browser-verification.json的probe_failures。
- package-before-review-fixes.json保留修复前包；当前package-verification.json已针对修复后新wheel重装。Node首次系统Python不支持tar filter，改项目Python重新核验官方SHA256并安全解压；未改变系统Node。

## 复现

依赖及启动见根README、apps/api/README、apps/client/README。Node24.22.2校验来源为[官方发布目录](https://nodejs.org/dist/v24.22.2/SHASUMS256.txt)；darwin-arm64归档SHA256 aa9549349e47dffaa42dcf95d6e06ade8c4bdafc980979883b88767670df385a。

```sh
.venv/bin/pytest --ignore=tests/integration
.venv/bin/ruff check .
.venv/bin/ruff format --check .
PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py
# 真实浏览器夹具：只建自己的临时PG/API，控制文件0600，不输出token
PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/workspace_fixture.py \
  --model-root /absolute/models/bge-m3-5617a9f \
  --assets /absolute/evals/bge-m3-cpu-v1/assets.json \
  --web-dist /absolute/apps/client/dist
```

夹具stdout给私有control文件位置；用其中本机URL/token登录，选择其合成uploads。stdin输入worker运行一个真实导入，restart重启自有PG，stop停API/PG并清理；PG停止失败保留目录，不能直接删活库。夹具迁移移除并恢复PG环境，子进程使用清洁环境；不要把control文件或token复制进Git。完整测试需当前环境允许本机socket及自有子进程观测，限制环境的skip/权限失败不能冒称通过。

回滚关闭workspace，保留目录元数据及原API/CLI，前端产物可重建。没有自动数据删除、GC、付费模型、CORS扩权、录音或移动端发布。

## 版本记录

|版本|日期|修改者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|汇总分层真实证据、独立复核、原始失败与恢复限制|

## 版本记录

|版本|日期|修改者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|汇总工程验收及原始失败/复验入口|
|v1.1.0|2026-11-05|Codex|纳入独立最终冻结签收与PR9交付入口|
