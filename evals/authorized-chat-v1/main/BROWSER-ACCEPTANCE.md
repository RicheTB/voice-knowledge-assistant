# DEV013 主浏览器验收

版本v1.0.0，2026-11-05，主Codex/gpt-6-astra，session01a0c21b-9bf6-70d3-9896-385321ddb39e。ego-browser TaskSpace9/p1；真实React/loopback HTTP/自建PG17/实际SDK，固定合成向量及MockTransport，无真实供应商调用。

初次fixture验证默认预算为空、6个复选框未勾，profile_memory始终未授权。通过页面选择question/evidence/history/topic_memory，填月10/主题5/单次0.5 USD与次日到期并明确同意。中文问题得到已保存回答和synthetic-pg原文引用，原文位置10–18、版本hash可见；重取快照无新调用。主题记忆保存v1、更正v2、明确忘记后，旧回答核验409，页面清除正文/引用/审计展示。折叠历史需先展开summary；曾直接点隐藏按钮超时，属于测试操作，不是产品点击遮挡。datetime-local的高层fill未输入，改原生setter及input/change触发正常表单校验；没有绕过授权验证。

随后停止初次fixture，启动最终R3b/R4后端与UI-R1构建；最后重新加载CSS增量dist（index-BbfNhs7D.js/index-DNUwFMRP.css）。最终实际路径：

1. 重新登录、显式授权、创建“最终构建验收”、提问“项目资料存在哪里？”，得到“项目资料由PostgreSQL保存。”、quote“用于保存项目资料”；真实SDK合成usage100/40，operation settled78 microUSD。
2. 下次合成调用延迟5秒；用户通过原key读running并取消。UI显示cancelled、不呈现迟到答案；供应商替身迟到usage仍结算78，账户总spent156/reserved0，calls2。
3. 下次合成ReadTimeout：response失败，原key查询没有第二次POST；操作unknown，保留315802 microUSD，页面显示待核对和不可凭超时退款。
4. 明确打开人工核对、选择release_proven_unbilled，填写核对人和“本次自建fixture明确MockTransport，无真实供应商请求”的证据理由，再勾选确认。操作released，预留归零，spent仍156；这是合成核账验收，不能以此理由释放真实供应商未知账单。
5. 实际pg_ctl restart成功；刷新页面必须重新输入本机令牌。重新进入同会话可看到完整历史，通过旧成功response核验及snapshot恢复原答案；calls始终3，未生成新模型请求。
6. 新CSS实际悬停选中会话显示白字深色底；截图browser-final-hover.png。390px模拟视口document.scrollWidth=390、引用长ID换行、按钮可见，见browser-final-layout.json和browser-final-narrow.png。不是实体手机或完整辅助技术验收。
7. 退出并清空后token输入为空，旧问题/答案不在页面，localStorage无键。sessionStorage存在__imt_handshake_page_id，仅记录键名，不声称所有storage为空；前端独立探针另证明产品不读写Storage。browser-final-logout.json为实际观测。

最后status calls3/spent156/reserved0。停止fixture，两个自有临时PG目录均确认删除，API已退出；TaskSpace finish({keep:[]})执行一次成功。截图仅合成资料，未保存控制文件/测试令牌。初次记忆路径使用旧dist，但MemoryPanel源hash与最终相同；其余关键最终路径使用新后端，最后恢复/窄屏/退出使用最终CSS构建。UI-R1连续未知场景的严格新key锁由Hegel独立交互探针验收，本浏览器未人为拦截成功POST来冒充该场景实跑。

浏览器发现唯一样式问题为selected/primary hover白字浅底，Tesla仅改CSS选择器优先级；Hegel只读确认其他源码不变。主实际截图确认深底白字，不将静态focus/disabled未改当成浏览器重新测试。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|保存真实浏览器动作、合成边界、构建身份和清理结果|
