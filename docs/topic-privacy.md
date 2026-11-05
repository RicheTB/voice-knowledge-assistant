# 主题隐私清除与恢复删除重放

版本v1.1.0，2026-11-06；核心清除从0.20.0提供，0.22.0增加本机整合入口。DEV022状态及证据见[任务票](tasks/DEV-022.md)。

## 清除与保留

普通来源/会话移除保留审计；本功能在用户明确确认后，清除整个主题的应用数据库内容，并永久封存原topic ID。创建新主题须使用新ID。

|清除|保留及原因|
|---|---|
|原件、规范文字、版本、分块、物理向量表、采集URL/载荷、任务与事件|最小owner/topic标识、删除key/时间、实例ID：识别清除及备份重放|
|会话标题、问题/回答、事件、主题记忆、来源标题|跨主题个人偏好：不属于单个主题|
|费用说明/核对人、用户填写的模型/价格标签、请求摘要和索引快照|冻结价格/限额/用量/金额、unknown/dispatching状态和关联UUID：仍需核账|
|原始自由文本费用回执键|费用回执键的稳定摘要：保留owner范围的防重复结算关联|

费用回执摘要是`purged·`加SHA256(owner、NUL、原key)，内部非ASCII前缀不能作为公开ASCII key提交。它是**可关联的假名标识，不是加密或匿名化**；低熵原key可能通过猜测验证。该残余属于保留的最小金融关联，不能宣称不可逆匿名化。owner/topic本身亦保留，不应把正文写入这些ID。没有新增密钥、HMAC或外部密钥服务。

迟到usage仍按清除前冻结数值结算，不把unknown或预留清零。清除后的人工核账只记录动作、input/output数值及`numeric-only-v1`标记；同原key/数值重复不收费，数值变化冲突。清除前人工回执的说明已移除，原完整事件重试会冲突，应查已有操作；清除前自动回执仍支持原key幂等。其他主题不能借用已经假名化的旧key结算。

这是可查询内容清除，**不是物理介质安全覆写**。数据库WAL、系统快照、外部备份不在事务中删除；回执始终`backup_cleanup_required=true`。Redis目前只有HMAC查询键及chunk ID/score，不含正文；封存主题拒绝解析候选，旧缓存按配置TTL过期，不承诺即时擦除缓存介质。

## 页面与HTTP

页面“主题隐私清除”先GET预览，输入原topic ID并勾选备份义务后才POST。写请求发送前保存UUID；任何未知结果都只查原key，不自动换key、重取摘要或重发POST。开始操作时卸载旧问答、搜索及采集视图。成功后目录隐藏主题；全局“找回已清除主题的回执”在刷新重新登录后仍可使用原ID/key。恢复身份仅在页面内存，刷新前须记录。删除清单可显式下载，核验owner、topic、key、时间、已知实例和规范SHA。

所有路由复用workspace开关及loopback/Bearer/Host/Origin/无额外参数等门禁；owner由服务端配置固定。

|请求|契约|
|---|---|
|GET `/v1/topics/{topic}/privacy-preview`|`{topic_id,purged,confirmation_sha256,counts,retained}`；counts恰为sources/conversations/messages/memory_versions/raw_bytes/pending_tasks六项；无body/query|
|POST `/v1/topics/{topic}/privacy-purge`|`{key:规范UUID,expected_sha256:64小写hex,confirm_topic_id:原topic,acknowledge_backups:true}`；预览改变409，未知404，同key幂等，不同key清除已封存主题409|
|GET `/v1/topics/{topic}/privacy-purge?key={原UUID}`|只读恢复；无记录404，不代表允许重发|
|GET `/v1/topics/{topic}/privacy-manifest`|`{schema_version:1,instance_id,owner_id,topic_id,key,purged_at,manifest_sha256}`；清单不含正文或认证凭据|

清除回执恰为`{topic_id,key,state:"purged",purged_at,retained,backup_cleanup_required:true}`。retained固定为billing_audit、owner_profile、deletion_receipt、external_backups。封存后新导入/采集/对话/主题记忆/授权和检索拒绝，领域抛TopicPurged，传输按各入口错误映射返回；账本读取与明确核账保留。

SHA清单算法：去掉manifest_sha256，对其余六字段键排序、JSON无多余空格、Unicode不转义、UTF-8编码后SHA256；时间字符串须保持原样。摘要能检测意外改动，**不是数字签名**，受信操作者仍须核对同实例、owner、topic及原回执，不能接受陌生人提供的清单作为删除授权。

## CLI与备份恢复

安装包提供`vka-privacy`，或源码环境运行`.venv/bin/python -m vka_core.privacy_cli`。目标库从已明确配置的`VKA_DATABASE_URL`读取，命令不自动探测用户数据库。所有输出要求新的绝对路径；整个父路径按目录FD拒绝符号链接，预检到写出持有同一父目录FD，文件独占创建0600；不能使用macOS `/tmp`、`/var`等符号链接别名，应使用实际的`/private/...`路径。输入清单最大16KiB，拒绝链接/重复JSON键/非普通文件及读期间变化；不覆盖已有文件。

```sh
vka-privacy migrate --output /absolute/new/migration.json
vka-privacy preview --owner-id OWNER --topic-id TOPIC --output /absolute/new/preview.json
vka-privacy purge --owner-id OWNER --topic-id TOPIC --key ORIGINAL_UUID \
  --expected-sha256 PREVIEW_SHA --confirm-topic-id TOPIC --acknowledge-backups \
  --output /absolute/new/receipt.json
vka-privacy get --owner-id OWNER --topic-id TOPIC --key ORIGINAL_UUID \
  --output /absolute/new/recovered-receipt.json
vka-privacy export --owner-id OWNER --topic-id TOPIC --output /absolute/new/manifest.json
```

退出0表示命令及输出完成；2表示失败（数据库调用失败时结果可能未知）；3表示数据库已返回成功但写文件失败。按原topic/key只读恢复到新输出路径，不认为失败等于事务回滚，不自动重发。目录在操作期间被重命名时，文件仍写入原已打开目录，不会跳到替换目录。

恢复旧备份必须停API和全部Worker、保持恢复hold并禁止外呼，再按该恢复点之后所有权威删除记录逐一重放：

```sh
vka-privacy replay --owner-id OWNER --manifest /absolute/manifest.json \
  --confirm-instance-id ORIGINAL_INSTANCE_UUID --confirm-topic-id TOPIC \
  --acknowledge-stopped-restore --output /absolute/new/replay-receipt.json
```

`--acknowledge-stopped-restore`是操作者声明，CLI不会机械检测全部进程，也不会解除hold。仅接受同实例、同owner/topic、正确摘要及有时区时间；同key/时间重放幂等，错误实例/键冲突拒绝。恢复点之前尚未存在该主题时，也会创建封存记录防止以后复活。备份早于本功能、没有实例身份时迁移会产生新实例，不能自动认领旧清单；需另行审查恢复方案。

本机启动器提供受独占生命周期锁保护的export-deletion、replay-deletion及deletion-receipt，详见[本机手册](LOCAL-RUNBOOK.md#停机重放后续删除)。底层CLI新增顶层`--no-env-file`选项，启动器总是设置，防止读取工作目录.env；普通CLI默认兼容原显式配置用法。

清单没有全局序号/完备性证明，单次成功不能证明“所有后续删除都已重放”。缺少权威删除记录或费用尾账时保持受限，不能宣布恢复可用；外部备份清理、RPO/保留期限、完整恢复上线授权仍在后续交付门禁中。

## 迁移与回退

停API与全部Worker后，使用0.20.0显式`vka-privacy migrate`（它依次迁移queue/source/vector、chat、billing）。新增vector005永久封存/实例/删除记录；旧SQL校验和不改。启动前确认新包能够识别所有迁移。旧0.19迁移器会拒绝未知vector005，且旧运行器无永久封存检查，**不能降级业务后端继续接入此库**。回退可关闭入口、仅回退兼容前端或采用保留防复活检查的前向修复；不得删除005/清除记录或用旧备份撤销删除。

scope及owner锁使清除和主题写入串行；清除事务失败整批回滚。当前采用单事务，操作受既有SQL/锁超时限制，大历史库可能失败，应按原key核对，不能宣称任意规模清除已验证。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|明确主题内容清除/费用假名关联、恢复清单及不足、FD路径安全、005升级与禁止不兼容后端降级|
|v1.1.0|2026-11-06|Codex|补本机停写锁/hold删除重放与原回执入口、隔绝dotenv参数及恢复授权边界|
