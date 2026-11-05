# 本机启动、停机与备份恢复

版本v0.5.0；2026-11-05；DEV015试运行操作手册，独立验收边界见任务票。本文命令仅用于此仓库安装环境，不安装系统服务、不接管已有数据库、不自动选择供应商。当前工程状态与原证据见[DEV015](tasks/DEV-015.md)，不代表完整MVP或真实DeepSeek质量已验收。

## 准备固定依赖与私有目录

使用已锁定Python3.11、uv.lock及apps/client/package-lock.json。首次依赖安装需要访问包仓库；模型权重按evals/bge-m3-cpu-v1/assets.json事先准备，程序不自动下载。固定BGE资产约需GiB级内存/空间。先在仓库根完成：

```sh
/Users/zyb/.local/bin/uv sync --locked --group embedding
cd apps/client
npm ci
npm run build
```

本机现有PG17/pgvector0.8.6与Redis可复用其**可执行文件**，不连接它们已有服务。没有这些依赖时先完成对应安装方案，不运行随机安装脚本。以下示例以当前机器路径为准，其他机器必须替换。

数据根、备份根须选在已确认不由云盘/同步软件管理的本机目录。建议应用专用的Library/Application Support目录；名称本身不证明没有同步。工具检查新目录、真实路径、当前用户与0700/0600权限，无法识别用户自行设置的任意同步软件。不要选仓库/data、Desktop、Downloads或云盘；检查实际同步规则后再放私人资料。父目录须存在，目标根必须全新，整个socket路径最多100字节。

## 初始化与运行

回仓库根运行，明确选择本地端口。init显式创建全新的私有PG、固定迁移、随机API令牌和空模型配置，然后停库；失败保留该新目录，禁止把它当空目录覆盖重跑。

```sh
.venv/bin/python -I scripts/local_mvp.py init \
  --root '/Users/zyb/Library/Application Support/VKA' \
  --pg-bin /opt/homebrew/opt/postgresql@17/bin \
  --redis-bin /opt/homebrew/bin/redis-server \
  --web-dist /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/dist \
  --model-root /Users/zyb/Desktop/mcp/voice-knowledge-assistant/models/bge-m3-5617a9f \
  --assets /Users/zyb/Desktop/mcp/voice-knowledge-assistant/evals/bge-m3-cpu-v1/assets.json \
  --api-port 8000

.venv/bin/python -I scripts/local_mvp.py run \
  --root '/Users/zyb/Library/Application Support/VKA'
```

看到serving后打开输出的本机/app/地址，在浏览器输入api-token文件里的令牌；不要把令牌贴进聊天、URL或Git。脚本只输出令牌**路径**。仅127.0.0.1提供API；PG/Redis只有私有Unix socket，Redis关闭持久化。run核对PG配置hash/有效数据路径、资产/前端/代码与锁文件、实际依赖版本和迁移，不自动升级数据库；默认dense检索+Redis候选缓存，既有无答案质量门禁未因此解除。

四类前台子进程是API、sources worker、imports worker、Redis；PG由该专用根的pg_ctl控制。生命周期锁拒绝同时run/backup。Ctrl-C或SIGTERM先停止业务并等待已有取消/结算，再停Redis/PG，数据保留。PG start/stop关键段会先收束命令再处理信号，收束已知启动窗口。该修复已有确定性模拟与独立静态复核，新版真实异常信号路径尚未独立动态签收，不能据此承诺任意时刻强制终止均无遗留。关终端/强杀不保证清理；如果出现postmaster.pid、旧socket或shutdown_incomplete，不按PID盲杀或删文件，先按自有根确认进程、日志和未完成外部结果。此版没有后台守护或跨进程stop命令。

## 文本模型配置与外发

初始text-model.json为两个null。仅接受项目当前已审核profile，详细模型、价格版本与三层额度见[授权对话](authorized-chat.md)。编辑该私有文件为以下形状；示例占位值不是可用密钥，不要直接提交或粘贴到版本库：

```json
{"model_id":"deepseek-flash","api_key":"由用户在本机填入自己的密钥"}
```

文件必须保持0600、当前用户所有且不是符号链接。重新run加载配置；界面显示可配置状态后，还需逐项授权evidence/history等数据类别、月度/主题/单次USD硬限额和到期时间。没有授权不会调用模型；撤权不抹去已经发生的供应商费用，unknown不自动退款/重发。环境变量和其他应用凭据不会自动进入此专用启动器。

创建主题→上传TXT/Markdown/静态HTML/文本PDF→等待“索引完成”→检索核对原文→配置与授权后提问。指定URL需精确host/期限；自动搜索与问题驱动补采尚未实现，不能期待输入主题就自动全网采集。已有Worker会处理持久队列中的明确已授权任务，正常重启前先核对未知任务，不擅自换key重发。

## 停写备份

先Ctrl-C结束run并确认stopped。backup在独占生命周期锁下仅启动该自有PG，不启动任何业务worker；锁住项目表并使用导出的同一PG快照执行pg_dump。不能同时用另一个CLI或手动服务写该库；工具发现其他数据库连接会拒绝。

```sh
.venv/bin/python -I scripts/local_mvp.py backup \
  --root '/Users/zyb/Library/Application Support/VKA' \
  --output '/Users/zyb/Library/Application Support/VKA-backup-20261105'
```

备份根必须全新且不在数据根内部。产物database.dump和manifest.json为0600，目录0700；包含原文、规范化事实、向量/索引代、tombstone、对话/消息/事件、显式记忆、任务和费用账本，含私人内容，不提交Git。manifest记录快照时点、行数/精确文本摘要、序列、catalog/迁移与运行资源hash、dump字节/hash和耗时。还绑定固定模型manifest、前端文件、启动器/校验helper、lockfile/pyproject、Python与所有可见已安装发行包的名称/版本。这里绑定发行包元数据身份，不逐字节验证第三方包；增加无关包也可能触发不匹配。API key/API令牌不备份；模型/依赖/Web构建需另外保存其固定版本。原始dump上限8GiB，超限拒绝而不截断；本机无自动备份计划或自动保留清理。

## 恢复到新的隔离根

只恢复自己创建并信任的私有备份。SHA证明字节一致，不证明来源可信；PG dump可以含数据库执行语句，禁止下载陌生dump冒充应用备份。restore要求当前Python包版本/运行资源/依赖/模型manifest/前端/启动器hash及迁移匹配，用新建PG执行pg_restore，然后在同一REPEATABLE READ事务中核对迁移、逐表行数/精确文本摘要、序列和catalog；catalog临时DDL会回滚，不改变持久对象，故不能改为READ ONLY；源库不会被覆盖。恢复期间不启动业务服务。

```sh
.venv/bin/python -I scripts/local_mvp.py restore \
  --backup '/Users/zyb/Library/Application Support/VKA-backup-20261105' \
  --root '/Users/zyb/Library/Application Support/VKA-restored-20261105'

.venv/bin/python -I scripts/local_mvp.py run \
  --root '/Users/zyb/Library/Application Support/VKA-restored-20261105' \
  --review-only
```

恢复自动生成新API令牌、空模型密钥，并设置restore_hold；普通run拒绝。review-only禁用sources入口、不启动任何worker、忽略即使后来填入的模型key，允许本地检索/历史/记忆/账本核对。恢复页面只允许GET/HEAD与精确的search/resolve查询POST；新主题、修改记忆、导入、取消、修改授权或核账等业务写请求均返回409 restore_review_only。检索仍会使用短期数据库租约和派生Redis缓存，因此不把该模式等同PostgreSQL只读事务。此版没有自动解除hold或自动重新开放付费运行。

恢复点是manifest的snapshot_at；之后产生的文本、删除、撤权或真实供应商费用不可能由旧备份凭空恢复。上线前必须核对这些差异和unknown账本，不能直接把旧余额当可花费额度；不能用旧备份恢复被用户要求彻底删除的资料。用户尚未选择RPO/备份保留/彻底删除策略，当前不自动物理清理。原文事实恢复、旧向量读取、从事实重建新派生索引是不同验收，报告分别列出。

## 升级、回退与问题定位

先停写并完成可验证备份，再按新版本显式迁移方案升级；run只读校验迁移，遇版本差异直接拒绝。恢复需要匹配备份的代码/依赖版本；保留对应Git提交、lockfile和前端构建。源码回退不能自动回退数据库，禁止DROP新表/清账本实现“降级”。本地任务分支支持审核后的revert/前向修复，GitHub同步故障不改变备份点。

静态错误码不打印配置/正文；启动子进程日志在数据根/runs/<随机ID>/，PG日志在根/postgres.log。日志仍可能含本机运行信息，应按私有数据管理，不为了排障上传整目录。恢复/启动失败保存的新根先确认已停止，再选择新的全新目录重试；不自动清理失败现场。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.1.0|2026-11-05|Codex|新增固定依赖、统一前台启停、显式停写备份和恢复hold操作流程；独立验证进行中|
|v0.2.0|2026-11-05|Codex|按独立发现收紧恢复核对写保护，补启动/停机信号收束与验证未完成边界|
|v0.3.0|2026-11-05|Codex|补FORMAT2固定运行输入、私有子目录与PG启动前配置检查；catalog恢复校验返工中|
|v0.4.0|2026-11-05|Codex|同步第五轮实际运行/恢复、事务接线与依赖绑定边界；明确真实中断尚未独立复验|
|v0.5.0|2026-11-05|Codex|最终85项与第七轮/BGE通过，A/helper独立签收；保留新版异常信号/用户验收范围|
