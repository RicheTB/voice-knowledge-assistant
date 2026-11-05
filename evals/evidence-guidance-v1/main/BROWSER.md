# DEV018 主浏览器回执

2026-11-05，主Codex/gpt-6-astra；源码71421a3e621fa771abd64d7da9aba286149d2549。实际Ego Lite 0.6.2.5，TaskSpace 11，临时本机API/真实PG + 合成向量/真实SDK的MockTransport；仅合成资料，未调用供应商。

入口命令 `.venv/bin/python scripts/chat_fixture.py --web-dist /private/tmp/vka-dev018-browser-dist`。构建使用作者final build-03，index引用assets/index-QeLk6Idp.js。夹具生成专用127.0.0.1端口/令牌和自建0700 PG目录，control文件未提交。测试用冻结profile经本机API建立合成授权；没有把此步骤冒充授权表单交互测试。

|实际步骤|观察结果|证据|
|---|---|---|
|UI登录、选择synthetic-chat主题、新建会话、显式发送问题；fixture=abstained|模型标insufficient但带“火星/自动采集已完成”正文；页面只展示规范拒答、模型拒答分类、1片段及100/40模拟usage|browser-abstained.json/.png|
|点击前往当前主题资料与检索|当前主题不变，资料页出现；未创建新的模型调用|DOM读取及夹具status：calls=1/spent=78/reserved=0|
|回聊天、选原会话|原key保留，显式按key查询能恢复旧拒答，不重发问题|browser-empty.json的recoveryKeyPreserved=true|
|fixture=empty，显式发送第二个问题|展示未返回片段、0片段、未调用模型和0/0usage|browser-empty.json/.png；browser-final-snapshot.txt|
|status后stop|总Mock调用仍1、合成账本spent78/reserved0；stop exit0，临时PG根已不存在|工具回执、下列最终状态摘录|

最终夹具状态（只保留非秘密计数）：`{"mode":"empty","calls":1,"spent":78,"reserved":0,"frozen":false}`。这里的78是合成usage按冻结profile算出的microUSD测试值，不是真实费用估算/账单。

两张截图均已实际查看，未发现文字遮挡或溢出。已调用 `task.finish({keep:[]})` 一次关闭测试空间；临时服务正常关闭，没有未完成业务请求。补资料按钮不产生POST的完整断言由作者前端交互测试覆盖，浏览器额外验证主题/恢复key及模型调用计数，不声称做过全网络抓包。

## 失败与恢复

- 默认沙箱ego-browser首次exit4，macOS桌面服务连接失败；获准在沙箱外执行同一本机测试后成功，未更换浏览器/用户配置。
- 一次精确文本等待“证据分类：模型未能据资料作答”10秒超时；只读快照显示页面已成功，文本被分段表示。没有重复POST，后续用已观察到的结果容器文本断言。
- 零候选截图已保存后，snapshot subtree传CSS root报错（该API要求snapshot ref）；后续只读完整快照确认，未重跑应用动作。
- 工具提示Ego Lite有更新，测试完成后告知用户；没有升级。

范围：真实浏览器/PG/API与工程交互；无真实模型拒答质量、自然语言蕴含或自动补采验证。
