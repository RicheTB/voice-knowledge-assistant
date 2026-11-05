# DEV029 同schema跨版本恢复证据

版本v1.0.0；2026-11-06；任务真源../../docs/tasks/DEV-029.md。只允许显式受限的新根恢复，原库/备份不改，hold与unknown保留；不代表跨schema迁移、完整尾账或允许上线。

|入口|内容与证据边界|
|---|---|
|main-final-receipt.json|最终源文件、三成员身份、实际版本切换、恢复和开发环境还原|
|reviewer-final-receipt.json|独立200离线覆盖与主真实PG证据只读复核；没有独立启动PG|
|main-normal-upgrade.py|主串行正常PG两阶段：已发布0.26 wheel及原脚本创建合成库/备份，0.27 wheel恢复新hold根；不是便捷用户入口|
|main-baseline-failure.json / main-normal-upgrade-initial.py|首probe错误引用不存在的费用表；PG正常停机，原失败保留|
|main-baseline-pg-fixed.json / main-upgrade-pg.json|修正表名后显式续接已有数据而未重种；真实恢复完整事实与原输入不变|
|main-deletion-receipt.json|恢复后原删除key只读查回执；保留归档JSON层级纠错，未重复PG命令|
|main-environment-switch.json / main-environment-restored.json|只安装自项目旧/新wheel，66已安装外部包不变；最后恢复editable0.27且试用预检ready|
|synthetic-projections/|四份可分享的合成最小投影/比较/删除回执原字节，不含正文/配置/凭据/数据库/dump|
|reviewer-evidence-check.py/json|对当时自有临时根的只读检查；清理后不直接重跑现场脚本|
|ARTIFACTS.json|源码和白名单证据SHA-256索引；不包含pytest临时目录，不是签名|

170是主/作者组合，独立追加26反例和4既有hold投影后共200个案例；不要相加重叠运行。外部锁记录70与实际安装外部分发包66是不同分母。模型权重没有新增下载，业务外部调用0；只进行了自有PG正常生命周期，未重复DEV015异常信号探针。原始中间回执描述当时未安装/未验收状态，以最终回执与任务为准。

仅同SQL/迁移、Python/外部包版本、模型及snapshot helper兼容；目标Python源码变化被显式记录。manifest摘要绑定原字节，不认证来源。unknown继续占额20，投影相等仍safe_to_resume=false。恢复后操作仅只读核对，没有清账或解除hold。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|归档受限跨版本恢复、真实版本切换/PG和独立证据，保留验证脚本失败与边界|
