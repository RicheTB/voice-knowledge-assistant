# DEV025 主集成与实际试用回执

主Codex / gpt-6-astra / 01a0c21b-9bf6-70d3-9896-385321ddb39e；仅合成资料。运行基线0.22.0加本票实现，发布0.23.0仅API版本字符串/包元数据更新；源码hash和前端实际构建见ARTIFACTS。Turing作者与Hypatia独立报告另列，不累计为虚构总测试数。

## 实现及针对性验证

显式`chat_fixture.py --trial`使用init-only TrialSettings、精确三URL替身、MockTransport摘录、本机真实PG/API/解析/队列、合成向量与自动索引。原构建不改；临时副本插入外部CSS和顶部模拟提示，随页面滚动。默认fixture路径不变。主离线先12通过、补环境隔离13通过、补租约P1返工最终16通过（重叠集合）；Ruff通过，无新依赖/迁移。Hypatia独立发现丢租停全Worker，主改index_one仅丢弃lease_lost领取，其他错误仍停止；原复核者有独立丢租→下一任务及未知异常探针。此处都是纯stub，不是DEV015被禁的异常信号测试。

Turing5新增及412全前端、typecheck/build通过；其静态布局及原沙箱失败见frontend-*。主复用该精确构建进行下列实际浏览器操作，未为凑数量重跑全套。

## 实际Web流程（Ego Space18）

|动作|实际结果与证据|
|---|---|
|登录/七步引导/虚拟预算|只从私有token文件读入内存；手动模拟月2/主题1/次0.5USD、2026-11-07T08:00到期，勾问题/证据/历史；不配置真实key|
|两轮中文对话|seed synthetic-chat；两次Mock SDK调用、4条持久消息；回答明确模拟摘录，引用来自seed正文，见answer/followup|
|上传与检索|独立主题topic-7babc915-e78b-416e-94c8-fc1b9945f055，用自有/tmp短TXT，真实上传→source worker解析→自动索引→dense候选→核验原文；见upload/resolve|
|空主题自动补采|topic-bae8fbcd-3465-4c1f-b6d9-dc895a0ddd03，host+精确URL双授权，单次/单请求，提问零候选→安排→索引可用，实际1模拟请求，未自动再次生成；见auto-policy/auto-final|
|记忆|明确保存answer-style→更正→忘记，预览显示3版本；不是自动记忆抽取|
|隐私|预览1来源/1会话/2消息/3记忆版本/81原件字节/0在途→输入原topic确认→清除封存；刷新登录后原topic+key只读回执恢复；见purge-final/receipt|
|刷新历史/失效|seed四条审计消息仍可展开；查询旧响应返回资料/记忆/授权变化提示，不继续给有效引用；见history-reload/context-recheck|
|布局|390宽=scroll390，顶端banner高138；1280桌面及390截图均主目视核对，提示清楚、无全页横向溢出|
|最终状态|SQL只读assert：清除主题raw0，seed消息4；原失败上传无source run；虚拟spent156微USD/reserved0；status calls2/worker_failed false，见main-final-state|
|正常结束|Space18 finish一次；stdin stop退出0，两自有临时根均消失，见main-stop。未发异常信号|

## 原失败与操作修正

浏览器最初选择仓库Desktop路径的94字节合成TXT，File.text在1秒后仍pending，上传35秒超时；服务端按原key GET404且只读SQL无source run，未重新POST。界面保留未知提交锁。没有断言TCC或Ego根因已确定。另建独立主题，以相同合成内容的/private/tmp副本先确认File.text返回32字符，再正常上传成功。不是把原未知key换key重发。首次新主题渲染还未完成时选择落在旧DOM，后来检测files=[]，在稳定新面板重新选择后只提交一次。原失败界面见main-browser-upload-first.txt。

若浏览器不能读选中文件，应在发送前识别并避免把纯本机读取失败混成发送结果未知；该产品改进作为下一DEV026，不能在本票假称已修。操作手册没有声称所有目录文件读权限均已验证。

其他自动化问题：datetime-local高层fill未写入值，按钮保持禁用；读取确认后用DOM原生value setter触发input/change，仅随后提交一次。snapshot subtree误传CSS报参数错误、加载后ref陈旧、关闭details拦截、等待精确“更正”而实际按钮含键名、闭合历史使innerText条件超时，均先只读观察修正，没有重复业务提交。main-browser-auto-complete.txt是过早只读loading快照，最终证据用auto-final；purge.txt是提交中，最终用purge-final。早期history等待未展开details，最终展开可见四条消息。保留原快照，不冒充中间态为终态。

uv lock默认cache因sandbox拒绝，改已授权/private/tmp/vka-uv-cache后离线check和wheel构建通过。无下载。原命令错误并未表示锁文件不一致。

## 边界与接手

MockTransport/精确fetch覆盖与无真实凭据由代码和已运行探针限定，并非全机器网络审计。语义正确性、真实向量排序、DeepSeek输出质量、开放网络搜索、真实金额、任意时刻故障恢复均未因此通过。未运行被禁DEV015探针。临时体验资料不保留到明天；用户按FIRST-TRIAL重开新临时实例，正式持久数据用LOCAL-RUNBOOK。Ego更新通知已告知，未升级。下一步发布0.23/同步basic-book，然后实现发送前文件可读性检查。
