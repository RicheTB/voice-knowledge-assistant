# DEV014 最终浏览器验收

版本v1.0.0；2026-11-05；主Codex/gpt-6-astra，session01a0c21b-9bf6-70d3-9896-385321ddb39e。真实Ego/loopback API/自建PG/已固定本机BGE-M3；合成资料，external_fetches=0，供应商调用0。不是真实DeepSeek质量验收。

最终构建index-Dq3KG1pi.js / index-BREMtj6d.css，与Planck冻结源码一致。pre-fix两份快照仅为早期PDF接线预验，不替代最终构建结果。

|操作|实际结果|原证据（相对本目录）|
|---|---|---|
|上传静态HTML，显式启动source worker，再启动index worker|先显示采集完成但索引排队；实际BGE完成后可检索，保留既有PDF|../browser/final-queued.txt、../browser/final-restart-provenance.txt|
|真实取消HTTP已返回后，由自有页面包装丢弃回执|仅1次POST；按钮锁定；切换聊天再回资料仍保留原key，GET恢复取消终态后解锁|../browser/cancel-audit.json、final-cancel-unknown.txt、final-cancel-recovered.txt|
|填写指定host/60秒期限|未明确同意前不能保存；同意后exact example.org允许，sub.example.org不允许；撤回local_only后URL不可提交|../browser/policy-audit.json|
|390×844浏览器窄屏|同轮innerWidth与scrollWidth均390，无横向溢出；截图已人工视觉检查|../browser/mobile-final.png|
|真实重启PG后按原key恢复HTML任务|UUID不变、upload:redis溯源和标题保留；BGE查询Redis首位，resolve显示当前原文|../browser/final-restart-provenance.txt、final-search-resolve.txt|
|退出登录|token输入清空、主题正文移除、localStorage空；sessionStorage保留工具handshake键|../browser/final-logout.txt|

最后一条临时JS诊断误用“Redis只是可丢弃的检索候选缓存”作为预期文本，导致verified:false；已直接核对保存的final-search-resolve快照，“本次核验通过的原文”中实际正文为“Redis用于缓存高频查询结果。缓存必须包含用户、主题和索引版本，删除资料后不能继续返回旧缓存。当前导入任务使用PostgreSQL队列。”此处保留诊断错误，不伪造布尔结果。若重现应使用真实fixture正文。

取消包装已恢复原fetch；没有提交任何真实URL。Ego TaskSpace10已finish({keep:[]})一次；source_fixture收到stop退出0，私有PG/API目录/private/tmp/vka-pg-xffgqsav已确认删除。令牌/control.json、DB、原用户资料未归档。移动viewport只对截图当轮有效，不等于实体手机或读屏验收。

工具定位的多义元素/文案错误通过重新读取snapshot纠正，不记作产品bug；本次没有升级Ego。fixture复现入口scripts/source_fixture.py，需自有PG17/pgvector、固定BGE资产与已构建dist；不得将测试令牌放命令行或提交Git。

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|最终构建浏览器流程、真实取消恢复/重启/窄屏、诊断边界和清理证据|
