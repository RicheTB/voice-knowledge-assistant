# 本机启动、停机与备份恢复

版本v1.11.0；2026-11-29；DEV097中断恢复返修经独立复核P0–P3=0并同步至Draft PR #42；PG17集成覆盖预先残留的匹配实例，没有真实SIGKILL注入。DEV029同schema跨版证据见[DEV029任务](tasks/DEV-029.md)，DEV042跨schema流程见[DEV042任务](tasks/DEV-042.md)。main上的0.38.0正式运行器仍只支持新建数据根。DEV055聊天schema升级边界及已激活旧receipt-bound根限制保持不变。本文命令仅用于此仓库安装环境，不安装系统服务、不接管已有数据库、不自动选择供应商。DEV042/055/097工程切片不代表完整MVP、恢复尾账、真实问答质量或用户M9验收已通过。旧工具历史与未签收异常路径见[DEV015](https://github.com/RicheTB/voice-knowledge-assistant/pull/13)。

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

四类前台子进程是API、sources worker、imports worker、Redis；PG由该专用根的pg_ctl控制。生命周期锁拒绝同时run/backup。Ctrl-C或SIGTERM先停止业务并等待已有取消/结算，再停Redis/PG，数据保留。隔离PG17.11真实普通run已验证SIGTERM后的有序关闭和PID/socket/端口证据；此验证不覆盖任意强杀时序、所有平台或Worker应用级ready。强杀/掉电仍可能留下进程；若出现postmaster.pid、旧socket或shutdown_incomplete，不删文件、不猜PID。

API端口复用检查先以`SO_REUSEADDR`尝试绑定，再对精确loopback端点作有界连接探测：正常`TIME_WAIT`可通过，活动的loopback或wildcard监听会被拒绝。启动前的占用检查和停后证据使用同一规则。

### 启动器强制中断后的恢复

启动器意外退出后，先确保旧启动器已退出。下一次普通`run`会尝试取得根锁：若仍有运行中的操作则以`stack_is_busy`拒绝；若format-2 manifest仍处于非终态，则将其持久转为`manual_recovery_required`并停止启动，不会自动杀进程。format-1旧manifest没有历史endpoint摘要，程序以`run_endpoint_context_unbound`拒绝自动恢复并保留原清单；不要用当前API端口猜测旧端口。

恢复时按manifest核对每个PID的启动时间、可执行文件和argv摘要；只对全部匹配的登记进程组按sources worker、imports worker、API、Redis顺序发送SIGTERM并等待退出。PG须与manifest PID身份匹配后，才可对该专用根执行`pg_ctl -D "$ROOT/pgdata" stop -m fast -w`。任何身份不匹配、探测不完整或进程无法退出时停止操作，保留现场和数据库依赖；不使用`killall`、不盲杀、不删PID/socket文件。`run-reconcile`只做停后验证与写入SHA绑定回执，不负责停止服务。

如果PostgreSQL本身被强杀，登记PID已退出但`postmaster.pid`或PG socket仍在：先证明所有登记Worker/API/Redis的PID和进程组均已退出、run扫描为空、Redis socket不存在、API端口无活动监听。保留PG残留文件；仅在确认该专用根没有其他PostgreSQL进程后，使用配置的PostgreSQL 17二进制在**同一`$ROOT/pgdata`与socket目录**启动一次恢复实例，核对`pg_control_system()`的system identifier与`local.json`相同，再对该实例执行fast stop。复核`pg_ctl status`返回3、PID/socket消失、身份和组无残留后，读取最新manifest SHA与run-id，用固定venv Python执行`run-reconcile`。启动失败、system identifier不匹配或任何进程身份不确定时停止并保留现场；禁止手工删PID/socket文件或对其他根执行stop。

核对run-id和当前manifest SHA：

```sh
.venv/bin/python -I -c 'import sys; from vka_core import local_run_state; m, sha = local_run_state.read_run(sys.argv[1], sys.argv[2]); print(m["state"], sha)' "$ROOT" "$RUN_ID"
```

确认所有登记进程/组及run目录进程扫描为空、PG已停止、PG/Redis socket不存在且API端口已释放后，将上一步打印的manifest SHA-256赋给`RUN_SHA`，再直接用固定venv Python运行（不要外包一层`uv run`；其wrapper argv可能被run目录安全扫描命中）：

```sh
.venv/bin/python -I scripts/local_mvp.py run-reconcile \
  --root "$ROOT" --run-id "$RUN_ID" \
  --expected-manifest-sha256 "$RUN_SHA" \
  --confirm-run-id "$RUN_ID" \
  --output "$ROOT/runs/$RUN_ID/reconcile-receipt.json"
```

命令失败时保持根处于阻断状态，先根据固定错误码核查对应身份、端口或socket证据；不要手工修改manifest、恢复回执或启动标记。

## 文本模型配置与外发

初始text-model.json为两个null。仅接受项目当前已审核profile，详细模型、价格版本与三层额度见[授权对话](authorized-chat.md)。编辑该私有文件为以下形状；示例占位值不是可用密钥，不要直接提交或粘贴到版本库：

```json
{"model_id":"deepseek-flash","api_key":"由用户在本机填入自己的密钥"}
```

文件必须保持0600、当前用户所有且不是符号链接。重新run加载配置；界面显示可配置状态后，还需逐项授权evidence/history等数据类别、月度/主题/单次USD硬限额和到期时间。没有授权不会调用模型；撤权不抹去已经发生的供应商费用，unknown不自动退款/重发。环境变量和其他应用凭据不会自动进入此专用启动器。

创建主题→上传TXT/Markdown/静态HTML/文本PDF→等待“索引完成”→检索核对原文→配置与授权后提问。指定URL需精确host/期限；[指定网址补采](automatic-research.md)支持显式host及URL/次数/请求/期限授权后的零候选自动单轮采集；不搜索开放网络、不自动收费重答。已有Worker会处理持久队列中的明确已授权任务，正常重启前先核对未知任务，不擅自换key重发。

## 停写备份

先Ctrl-C结束run并确认stopped。backup在独占生命周期锁下仅启动该自有PG，不启动任何业务worker；锁住项目表并使用导出的同一PG快照执行pg_dump。不能同时用另一个CLI或手动服务写该库；工具发现其他数据库连接会拒绝。

```sh
.venv/bin/python -I scripts/local_mvp.py backup \
  --root '/Users/zyb/Library/Application Support/VKA' \
  --output '/Users/zyb/Library/Application Support/VKA-backup-20261105'
```

备份根必须全新且不在数据根内部。产物database.dump和manifest.json为0600，目录0700；FORMAT3包含原文、规范化事实、向量/索引代、tombstone、对话/消息/事件、显式记忆、主题知识提案及其原文证据引用、任务、费用账本、隐私实例/删除回执和研究政策/决策，含私人内容，不提交Git。manifest记录快照时点、行数/精确文本摘要、序列、catalog/迁移与运行资源hash、dump字节/hash和耗时。还绑定固定模型manifest、前端文件、启动器/校验helper、lockfile/pyproject、Python与所有可见已安装发行包的名称/版本。这里绑定发行包元数据身份，不逐字节验证第三方包；增加无关包也可能触发不匹配。API key/API令牌不备份；模型/依赖/Web构建需另外保存其固定版本。原始dump上限8GiB，超限拒绝而不截断；本机无自动备份计划或自动保留清理。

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

恢复自动生成新API令牌、空模型密钥，并设置restore_hold；普通run拒绝。review-only禁用sources入口、不启动任何worker、忽略后来填入的模型key，允许本地检索/历史/记忆/账本核对。恢复页面只允许GET/HEAD与精确的search/resolve查询POST；新主题、修改记忆、导入、取消、修改授权或核账等业务写请求均返回409 restore_review_only。检索仍会使用短期数据库租约和派生Redis缓存，因此不把此模式等同PostgreSQL只读事务。默认恢复根继续保持hold，必须完成下述显式核对/激活；激活不会恢复供应商权限。

### 同schema恢复后的显式核对与激活（DEV-097）

仅用于普通同schema `restore` 产生的 held 新根；迁移根仍使用 `migrate-activate`。先停掉服务，保留原根和备份，检查恢复点后的费用、删除和未决账本操作，再执行核对。命令要求精确输入两根绝对路径并逐项提供确认，不会发起外部请求。`approval_sha256` 是本机回执摘要，不是费用凭证或外部账单证明。

```sh
SOURCE_ROOT='/absolute/path/to/original-root'
RESTORE_ROOT='/absolute/path/to/restored-root'

.venv/bin/python -I scripts/local_mvp.py restore-review \
  --source-root "$SOURCE_ROOT" --root "$RESTORE_ROOT" \
  --confirm-source-root "$SOURCE_ROOT" --confirm-target-root "$RESTORE_ROOT" \
  --acknowledge-current-source \
  --acknowledge-costs-reviewed \
  --acknowledge-deletions-reviewed \
  --acknowledge-recovery-point \
  --acknowledge-original-retained \
  --acknowledge-unresolved-not-replayed

# 从上一条命令的本机回执中人工核对后，替换下方64位摘要。
.venv/bin/python -I scripts/local_mvp.py restore-activate \
  --root "$RESTORE_ROOT" \
  --confirm-source-root "$SOURCE_ROOT" --confirm-target-root "$RESTORE_ROOT" \
  --expected-approval-sha256 VERIFIED_64_HEX_APPROVAL_SHA256
```

激活前会再次锁定并比较两根及运行资产；随后恢复根账户被冻结、有效授权停用，原根被置为hold，最后才开放恢复根。未知操作保留，不自动重放；账户余额、已花费/预留金额不被清零。成功后可正常运行本机应用，但模型密钥为空且付费授权已冻结；操作者需要按当前授权流程重新配置，不能将旧凭据或旧授权视为仍有效。报告进入`freezing`时普通`run`拒绝启动；使用原根、目标根和同一批准摘要重试`restore-activate`。重试会核对PostgreSQL PID文件指向的数据根、配置及system identifier；对已停止实例只清除经根路径验证的stale PID，对仍运行实例仅在无其他客户端时快速停机。客户端仍在、路径/身份不符或状态未知时拒绝，不清理不明进程。账本投影核对通过后才落`freezing`，若核对失败仍可再次review。摘要不匹配、状态漂移或费用/删除差异时保留两根，不手改配置或删除回执。

恢复点是manifest的snapshot_at；之后产生的文本、删除、撤权或真实供应商费用不可能由旧备份凭空恢复。上线前必须核对这些差异和unknown账本，不能直接把旧余额当可花费额度；不能用旧备份恢复被用户要求彻底删除的资料。应用主题清除与同实例删除重放已实现；外部备份/RPO/保留期限仍需决定，当前不自动清理外部备份。原文事实恢复、旧向量读取、从事实重建新派生索引是不同验收，报告分别列出。

## 停机重放后续删除

正常run停止后，可从原根导出已完成的删除清单；恢复根必须保持hold。以下命令固定owner=local，持生命周期锁，仅启动根内PG并验证迁移，调用已有隐私CLI时禁止cwd dotenv；不启API/Worker/Redis，不修改hold，不处理或清零unknown费用。输出必须为全新绝对路径。

```sh
.venv/bin/python -I scripts/local_mvp.py export-deletion \
  --root /absolute/original-root --topic-id TOPIC --output /absolute/new/deletion.json
.venv/bin/python -I scripts/local_mvp.py replay-deletion \
  --root /absolute/restored-root --manifest /absolute/new/deletion.json \
  --confirm-instance-id ORIGINAL_INSTANCE_UUID --confirm-topic-id TOPIC \
  --acknowledge-stopped-restore --output /absolute/new/replayed.json
.venv/bin/python -I scripts/local_mvp.py deletion-receipt \
  --root /absolute/restored-root --topic-id TOPIC --key ORIGINAL_PURGE_UUID \
  --output /absolute/new/recovered.json
```

`privacy_outcome_unknown_check_original_receipt`不能当回滚；只用deletion-receipt查询原清单中的key到新输出，不自动重放。错误清单/实例/确认也可能统一返回此保守错误，需检查私有文件与原记录。单清单成功不证明删除尾账完备，核账和所有后续删除未确认时hold保持；这个版本没有解除hold入口。

## 恢复费用与删除状态的只读核对（DEV027）

分别正常停止原实例和恢复实例。保持恢复hold，从两个私有根导出状态，再离线比较。输出必须是全新绝对路径，父目录已存在；用与备份匹配且已安装本工具的运行环境，不手改配置中的资源hash。原实例不可取得时，没有这个权威参考，保持受限并另行核对供应商/备份外记录。

```sh
.venv/bin/python -I scripts/local_mvp.py export-recovery-state \
  --root /absolute/original-root --output /absolute/private/original-state.json
.venv/bin/python -I scripts/local_mvp.py export-recovery-state \
  --root /absolute/restored-root --output /absolute/private/restored-state.json
.venv/bin/python -I scripts/local_mvp.py compare-recovery-state \
  --reference /absolute/private/original-state.json \
  --restored /absolute/private/restored-state.json \
  --output /absolute/private/recovery-comparison.json
```

导出持有停机锁，仅启动该根PG，在同一REPEATABLE READ READ ONLY事务验证迁移并读取固定local所有者。七类投影包含账户/月账/授权的金额、费用操作、回执摘要、主题封存标志、删除回执；合计最多10,000行、文件最多16MiB，超限拒绝，不输出截断快照。不包含资料/对话正文、访问令牌、dispatch token或核账说明；模型配置与回执事件只存SHA摘要。ID、时间、金额和摘要仍是私人可关联信息，文件0600，应留在私有本机目录；SHA不证明文件来源可信或匿名化。

比较只读两个文件，不启动任何服务。先验证严格格式、摘要、无重复身份及相同owner/实例UUID；报告逐表的missing_in_restored、extra_in_restored和changed，以及两边unknown/dispatching未决操作、金额汇总、授权缺失主题、已释放却带费用及删除封存/回执不一致。equal_projection=true仅表示这两个有界投影相同，不证明参考文件最新/完整、所有外部费用和删除尾账已收齐或已满足RPO。报告始终safe_to_resume=false、external_verification_required=true。

差异报告不重放、改账、退款、关闭unknown或解除hold。仅重放删除后，金融差异仍须显示；按原操作和已核实的供应商记录另行处理，不能因为“删除完成”把钱账清零。输出失败时导出/比较不会改变业务事实；保持原文件，选择新输出路径重新只读核对。该工具不升级旧备份格式，也不绕过备份运行资源匹配。

## 升级、回退与问题定位

普通restore仍要求同版代码/依赖/Web；FORMAT3不接纳旧草稿FORMAT2，不能手工改数字或hash。保留原Git提交、wheel/lockfile、Web、原工作区和停写备份。SQL结构、外部依赖、Python、模型或快照helper变化需要单独迁移方案，不能使用下面的有限入口。run只读校验迁移，不自动升级；源码回退不自动回退数据库，禁止DROP表/清账本实现“降级”。

**main 0.38.0迁移限制：** 新版本机运行器的迁移清单新增 `vka_vector/006_persistent_relations.sql`。main上的0.38.0只接受全新数据根；已有0.37.0或更早根在普通`run`中会因迁移清单不匹配而拒绝启动，`upgrade-restore`也会拒绝迁移hash变化。不得通过修改manifest、删除迁移记录、手动运行局部SQL或源码revert绕过。旧根继续用其原兼容版本。

**DEV042 Draft显式迁移：** PR #42中的代码仅支持严格匹配固定0.37.0 FORMAT3 profile到全新0.38.0目标根，并通过Ubuntu 24项/0 skipped Linux门禁。它不在旧根上原地升级，不提供反向schema降级，也不代表已发布或完成M1/M9产品验收。正式使用前需等待PR及M1/M9整体验收；开发验证仅操作隔离合成根。执行边界、命令契约、回执状态及故障处理见[DEV042任务票](tasks/DEV-042.md)。

**DEV055 chat 004升级边界：** 普通根必须先inspect，再用同一个root与检查得到的ledger SHA显式确认。执行前要求服务停止且无额外PG客户端；迁移写入私有v2 intent，绑定迁移前数据和表结构；中断后只允许按原intent续跑。旧普通根已有v1回执时保留文件原字节并将摘要写入v2回执。已激活的DEV042 receipt-bound目标若旧回执只覆盖003，当前命令拒绝并提示`migration_chat_upgrade_required`；不得删回执/账本、手工运行SQL或将旧003报告当作004成功。该路径继续使用原兼容版本，后续需单独实现receipt successor与恢复测试。

## 版本记录

|版本|日期|变更|
|---|---|---|
|v1.3.0|2026-11-20|DEV024本机初始化、运行、停写备份及恢复操作手册。|
|v1.4.0|2026-11-22|补充真实PG17普通启停证据、启动器强制中断后的manual/run-reconcile流程、format-1恢复限制及固定venv调用方式。|
|v1.5.0|2026-11-23|记录TIME_WAIT/活动监听端口检查规则与PG自身SIGKILL后的同根系统标识核验、快速停库和SHA绑定run-reconcile步骤。|
|v1.6.0|2026-11-24|同步main 0.38.0新根限制与Draft PR #42固定profile显式迁移门禁；说明不支持原地降级，M1/M9仍待验。|
|v1.7.0|2026-11-26|记录DEV055普通根002/003→004的可续跑迁移及已激活receipt-bound旧003根的明确拒绝边界。|
|v1.8.0|2026-11-26|DEV056补充FORMAT3包含主题知识提案及原文证据引用；隔离PG备份恢复、隐私删除重放回归通过，M9用户验收仍开放。|
|v1.9.0|2026-11-29|DEV097新增同schema恢复后六项操作者确认、计费冻结/授权停用、双根隔离与可恢复freezing状态；PG17合成端到端通过，独立复核及M9用户验收仍开放。|
|v1.10.0|2026-11-29|DEV097按只读复核补充强制中断后匹配空闲PG/stale PID安全恢复及拒绝其他客户端；账本不一致时保持prepared便于重新核对；返审与M9用户验收仍开放。|
|v1.11.0|2026-11-29|Wegener独立返审P0–P3=0；记录PG17残留实例测试边界和M9未验收状态。|

### 同schema版本转移（DEV029）

当只有本项目Python实现/版本、启动器/lock/pyproject或Web构建变化时，使用显式upgrade-restore恢复到**全新目录**。仅接纳FORMAT3的源发行版本0.22.0、0.23.0、0.24.0、0.25.0、0.26.0，目标必须是更高的当前0.x正式版本。SQL资源/迁移/完整事实catalog不变，Python版本、除本项目外的全部安装包、模型资产和snapshot helper必须相同。条件不满足会拒绝，不放宽普通restore或原地改配置。

在仍可运行的旧环境正常停写并创建备份，保留原环境。准备新版环境时只采用已审核的版本及锁定依赖；不能为通过检查改manifest或移除安装包记录。确认是自己创建的私有备份，并核对manifest的SHA-256：

```sh
shasum -a 256 /absolute/private/backup/manifest.json
# 在新版环境执行，将下面值替换为已核对的64位小写摘要：
.venv/bin/python -I scripts/local_mvp.py upgrade-restore \
  --backup /absolute/private/backup --root /absolute/private/new-version-root \
  --expected-manifest-sha256 VERIFIED_64_HEX_DIGEST \
  --acknowledge-version-change \
  --web-dist /absolute/new-version/client/dist
```

摘要绑定同一份读取的manifest字节，防止误选或内容变化，不认证备份来源。--web-dist可省略，此时沿用备份里的路径并检查该处当前构建。新根不允许在备份目录内；输入和原库不改写。导入成功必须逐项验证完整原事实/迁移/catalog，且实际目标资源仍等于事先批准的资源，之后才标ready。私有upgrade-receipt.json记录事实核验、源/目标版本、允许的变化种类和摘要；ready仍以local.json为准，单独回执不代表启动成功。

结果upgraded_stopped_hold表示已停机的受限新根，不等于可正常外发。unknown继续占额，旧备份缺失的后续删除/费用仍按上文显式重放/只读核对；没有解除hold入口。失败时新根可能保留未完成导入现场，不覆盖它重试，不启业务；确认原实例和备份保持完整后另选新目录。回退使用保留的原环境及原备份，不能把新库直接交给旧程序。

静态错误码不打印配置/正文；启动子进程日志在数据根/runs/<随机ID>/，PG日志在根/postgres.log。日志仍可能含本机运行信息，应按私有数据管理，不为了排障上传整目录。恢复/启动失败保存的新根先确认已停止，再选择新的全新目录重试；不自动清理失败现场。

|版本|日期|作者|内容|
|---|---|---|---|
|v0.1.0|2026-11-05|Codex|新增固定依赖、统一前台启停、显式停写备份和恢复hold操作流程；独立验证进行中|
|v0.2.0|2026-11-05|Codex|按独立发现收紧恢复核对写保护，补启动/停机信号收束与验证未完成边界|
|v0.3.0|2026-11-05|Codex|补FORMAT2固定运行输入、私有子目录与PG启动前配置检查；catalog恢复校验返工中|
|v0.4.0|2026-11-05|Codex|同步第五轮实际运行/恢复、事务接线与依赖绑定边界；明确真实中断尚未独立复验|
|v0.5.0|2026-11-05|Codex|最终85项与第七轮/BGE通过，A/helper独立签收；保留新版异常信号/用户验收范围|
|v1.0.0|2026-11-06|Codex|整合当前迁移/七schema FORMAT3备份、hold删除清单重放与原key恢复，更新自动补采及旧格式升级限制|
|v1.1.0|2026-11-06|Codex|新增停机受限财务/删除投影导出与纯文件差异核对；等值不授权上线、unknown不清零|
|v1.2.0|2026-11-06|Codex|显式同schema跨版新根恢复、原manifest摘要确认及私有回执；保留同版入口和hold，验证范围见DEV029|
|v1.3.0|2026-11-20|Codex|声明0.38.0仅支持新数据根；禁止旧schema根直接启动、manifest绕过和源码回退冒充数据库回滚|
