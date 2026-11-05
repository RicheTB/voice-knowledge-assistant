# DEV026主集成回执

范围：显式SourcePanel提交前读文件；不改Api.upload/后端业务/高级TXT入口。主helper、Curie已落盘页面接线，Curie额度终止后主接管类型修正与验证。具体ID/模型和命令在main-receipt.json。Locke是主实际调用的独立模型上下文；初次将自身无派发工具误当模型未满足，已在reviewer-static更正。

主helper11、相关五文件152（重叠不相加），最终类型改动后readiness16通过；typecheck/build和uv lock离线通过。首次helper parse失败与构建test类型失败如实保留。无新增依赖/迁移。152结果来自主工具session44090而非子agent回执，后续16原始输出已保存。不再扩大运行其他全套。

真实Ego19 + 自有PG/API正常试用，只提交一份既有合成Desktop文件。先读取后生成key，实际POST体为Blob/94B/text/plain、URL不含文件名；source和index均succeeded，数据库raw与原文件逐字节一致，原URI upload:readiness-desktop。页面最终终态main-browser-final.txt，main-browser-reading.txt实际已进入请求阶段，不作为捕获到读取提示的证明。只读fetch观察器记录路径/方法/体类型大小，不改参数/响应、不记录凭据或正文；SQL核对见main-pg-receipt.json。

这次原Desktop读取挂起没有复现，不据此宣称修复Ego/OS根因。超时、失效reader及取消在jsdom受控测试验证，非真实浏览器故障注入。/private/tmp备用合成文件已准备但未上传；未为提高覆盖重复提交。旧DEV025未知请求保持历史、不曾重试。浏览器截图实际查看，末尾显示索引完成。前端built hash与最终源码一致；API在版本标记改0.24前启动0.23，后端业务未变化，不宣称新wheel运行过。

正常status确认worker_failed=false/calls0/spent0/reserved0；stdin stop exit0，自有root删除，Ego19 finish一次。没有异常信号探针/真实外站/付费模型/安装或全局更改。最初沙箱桌面连接失败后经既有授权升级；登录名字误含隐藏箭头、旧ref过期，均观察后修正，未产生重复业务写入。

回滚：纯前端与说明revert即可，保留既有业务库和未知key；运行版本回到0.23，不能把前端回滚当恢复数据。独立最终签收后才能done/merge。

Curie留下author-typecheck.json配置，排除主helper测试；它不是命令回执或通过证明。主最终构建使用项目标准tsconfig，未用此排除配置。0.24 wheel已构建且API main字节与源码一致，main-wheel.json；本阶段未重复clean-install。

独立P2返工：原定时回调可能晚于load，现读取完成时同时比较performance.now经过时间和Date.now经过时间（补不同平台休眠行为），超期拒绝；不保证页面冻结期间实时渲染。原browser证据标识修复前源码，新修复离线反例验证后另构建，不倒算旧证据。

最终：Locke独立离线反例检查及主155/build证据核对通过，reviewer-fix1.md；原P2报告和复验过程失败保留。只签收本票上传分界，不声称严苛系统时钟异常下实时硬墙钟保证。完整MVP目标仍active，下一DEV027补恢复费用与删除核对工具。

补录作者留存日志：归档时发现原author-*.log（被忽略规则隐藏于rg文件枚举）已有141通过与初次1失败/140通过；标准typecheck/build受主helper缺括号阻塞，scoped类型检查仍有RequestInfo错误，单独vite bundle成功但非完整build。作者无最终回执仍保持；这些是实际原始日志，不能称作者无任何测试证据。主标准155和构建负责最终验证。两份主原始Vitest日志末尾空行警告保留，源码diff check通过。
