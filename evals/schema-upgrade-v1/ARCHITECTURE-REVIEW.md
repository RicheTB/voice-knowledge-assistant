# DEV042 跨 schema 迁移架构审查

审查者 Banach，调用 ID `01a1f6d1-1b2d-7d20-be07-edd2a8a2828b`；模型元数据未提供。只读检查，没有编辑仓库文件，也没有运行产品测试。审查基线为 DEV041 合并前的主线代码；DEV041 合并后 SQL 006 的差异已由协调者按其原结论复核。

## 结论

旧数据根迁移到 0.38.0 是 P1 阻断。新版本当前只接受新建数据根；`upgrade-restore` 只支持旧策略白名单内且 SQL 资源相同的版本。恢复目标默认 `restore_hold=true`，现无解除 hold/激活 CLI。源码回退不撤销数据库迁移。

## 代码证据

|位置|现有限制|
|---|---|
|`scripts/local_mvp.py` 的 `run`、`init`、`backup`、`upgrade_restore`、`restore_verified`|启动前严格验证迁移清单；旧根缺少 006 会拒绝。备份受当前包资源与迁移版本约束。`restore_verified` 要求迁移清单与完整 inventory 与原快照完全一致，不能直接容纳 006。|
|`packages/core/vka_core/upgrade_policy.py`|来源版本白名单为0.22.0–0.26.0，且要求旧/新SQL资源完全相同。|
|`packages/core/vka_core/recovery_audit.py`|仅导出有限费用/授权/操作/删除投影；即使投影相等，仍固定 `safe_to_resume=false`、`modifies_restore_hold=false`，不能证明外部账单已齐或完整业务数据相等。|
|`scripts/local_mvp.py` 的 `privacy_operation`|删除重放要求同一实例身份和停机确认；不得将单项回执当作全部删除尾账。|

## 建议状态机

```mermaid
stateDiagram-v2
    [*] --> OldRunning: 0.37.0 旧根
    OldRunning --> OldStopped: 旧版停机且无其他数据库客户端
    OldStopped --> SnapshotFrozen: 旧版工具备份及费用/删除基线
    SnapshotFrozen --> TargetRestoredHeld: 新根恢复旧快照并保持 hold
    TargetRestoredHeld --> TargetMigratedHeld: 仅应用SQL 006并验证允许差异
    TargetMigratedHeld --> UserDecision: 外部账单/删除尾账/授权核对
    UserDecision --> OldRoot: 激活前回退，源根未变化
    UserDecision --> NewRootActive: 用户明确批准激活
    NewRootActive --> ForwardOnly: 新根产生业务写入
    ForwardOnly --> ManualRecovery: 停止自动回退，保留两边状态
```

**自动回退只允许发生在激活前。** 目标开始接收写入后，旧根成为过时分支；删除、费用、授权或其他新业务事实不能由旧快照自动恢复或合并。

## 必须满足的迁移不变量

1. 首期只支持可信的 `0.37.0 → 0.38.0` 相邻迁移。源为 PR40 合并基线 `79f4783de765abe7b398fca6699b7e6b1b6aa86f`；源 SQL 001–005 哈希必须由受信代码版本固定核验，不能只相信自签 manifest。
2. 停止源 API/Worker 并确认没有其他数据库客户端后，由兼容版 0.37.0 工具生成备份、迁移前完整 inventory 和费用/删除投影。保持源根、dump、manifest 不变。
3. 在全新目录恢复到 held 目标；先按源迁移清单验证原快照，再只在目标应用 006。失败保留现场，不修改源根；重试使用新的目标目录。
4. 迁移后只允许新增 migration 006、`relations_ready`、`relation_facts`、其索引/外键及合格代次的派生关系事实。其余 schema、费用、授权、删除标记、业务表、序列必须精确核对。无法证明当前的数据代次保持未就绪，不可伪装为空结果。
5. 目标通过迁移校验后仍保持 hold，不能启动正常 API/Worker。激活需要新的显式用户操作；外部费用未知态、未处理删除尾账或授权/模型凭据未确认时必须拒绝激活。
6. 激活前回退只可重新选择未变化的旧根/旧版；不对迁移目标执行 DROP 006，不把新 schema 根交给旧版程序。激活后回退只能转人工恢复流程。

## 未决实现检查

- 证明 0.37.0 源构建身份的可信锚点与迁移 hash 清单。
- 以旧包生成的 FORMAT3 备份如何由新包验证“迁移前精确相同”，再核对 006 的允许差异。
- 关系事实回填失败、磁盘/权限故障、进程中断时如何保持目标 held、保留现场并安全重试。
- 激活接口需要的结构化用户确认与本机费用/删除/授权检查；投影相等不等于外部权威核对。
- 激活前证明源根未变化、目标未发生业务写入的本地证据。

## 最小验收矩阵

|场景|通过条件|
|---|---|
|来源版本/hash|只接收固定 0.37.0 来源和 SQL 001–005 哈希；其他版本、hash 漂移、catalog/inventory 不符在目标创建前拒绝。|
|备份与冻结|源服务/其他客户端均停止；原根、manifest、dump 摘要前后相同。|
|迁移前恢复|新目录恢复后，源迁移、表行摘要、序列和 catalog 精确一致；目标 held。|
|SQL 006|只应用允许的 schema 差异；合格代次回填正确，过时代次仍未就绪；不重嵌入、不外呼。|
|失败重试|失败后目标仍不可运行且源不变；保存失败现场，重试必须使用新目标目录。|
|费用/删除尾账|未知操作继续占额；删除 tombstone 保留；快照后删除需要精确清单/实例及确认；超限拒绝并保持 hold。|
|激活前回退|源根未变、目标无业务写入时给出回退回执，按旧包运行原根，held 目标保留。|
|激活后回退|出现目标业务写入后自动回退被拒绝；不合并账本、不撤销删除、不清除 hold。|
|激活门禁|费用未决、删除尾账不全或授权未确认时拒绝；确认完整后仍须用户显式批准，且不自动外发。|

DEV042 开发只使用带标记的合成数据库和临时目录，不迁移用户真实数据、不调用供应商或外站。任何无法得到可信源版本证明或完整尾账验证的情况，都应保持 hold 并作为阻断回报。

---

## Ramanujan 二审（2026-11-20）

审查者 Ramanujan，调用 ID `01a1f6e3-6743-7b73-95f1-21e2e8227de7`；模型元数据未提供。只读审查 DEV042 v0.1.0、Banach 初审、恢复/审计/迁移相关实现及任务索引；没有修改文件、运行测试、访问数据库或进行外部请求。代码基线为 DEV041 合并提交 `335a8c67821211da8c9a79fb71db197fdd736d8d`。结论：**4 项 P1、2 项 P2、无 P0；不可进入实现。**

### P1 发现

1. **旧版来源真实性说得过头。** PR40 提交 `79f4783de765abe7b398fca6699b7e6b1b6aa86f` 的 `pyproject.toml` 确认版本号 0.37.0，但未验证签名 tag、签名发布物或离线 build proof。FORMAT3 manifest 及 `--expected-manifest-sha256` 能绑定内容，不能证明由哪个二进制产生。要求二选一：固定可离线验证的可信构建锚点，或将承诺限定为“符合 0.37.0 schema/content profile”，要求操作员使用兼容工具生成，并清楚标注不认证来源。
2. **迁移后差异算法不够精确。** 现有 inventory 是整表聚合摘要，catalog helper 输出摘要，不能单独证明只有白名单改变。必须把迁移前的精确恢复验证与 SQL 006 后的差异核验拆成两段；逐表/逐主键比对旧行和旧列；`generations.relations_ready` 只允许符合 migration 条件的转变；`relation_facts` 必须对照解析器重算值；catalog 只能新增 SQL 006 规定对象；其它表/列/数据/序列/费用/删除状态完全不变。
3. **hold 激活缺少可执行契约。** `recovery_audit.safe_to_resume=false` 不能当解锁授权。需要单独激活命令、锁与精确用户确认；绑定两根身份、备份 SHA、审计报告 SHA；重读确认相关状态，过期即拒绝。未知/dispatching 操作不能靠人工确认释放 reserved 费用；必须有权威回执/结算，删除义务及每主题授权须显式核验。无凭据恢复与供应商自动切换。
4. **源冻结和激活后回退边界未被持久证明。** 当前无跨根互斥，备份后旧根可能变化；目标没有“正常服务已启动”的单向标记。须在激活/中止重验源身份、迁移/数据/账务/删除状态，旧根保持离线；目标记录不可逆激活/服务启动标记，正常服务一启动（即使零业务请求）禁止自动切回。术语应是“激活前显式中止并选择旧根”，不能称为自动回退。

### P2 发现

- 回填的 5 秒 statement timeout 与 `fetchall()` 无法定义较大库的资源上限。要求设定支持上限、分页/流式读取、确定的失败与超时行为，并在接近上限的合成工作量检验。
- 迁移缺少可恢复状态记录。应持久化 `requested/restored/migrating/verified/activated/failed` 等阶段；中断目标保持 held、不允许启动；重试用全新目录。

### 修订状态

DEV042 v0.2.0 已将来源承诺改为 profile 符合性（明确不认证备份生产二进制），增加四套 migration profile 及 SHA256 固定清单；定义迁移前精确恢复、SQL 006 白名单对象和迁移后逐主键/逐字段比对；定义独立 hold 激活/中止门禁、未知费用/删除/授权检查、双根生命周期锁、单向服务启动标记、阶段回执和有界流式回填。该修订尚未获得第三方确认；**DEV042 仍不得编码**。这些是设计文字变化，没有产品测试或动态验证。

---

## Noether 第三轮设计复核（2026-11-20）

复核者 Noether，调用 ID `01a1f716-1dbe-7e20-aba6-28a1425812be`；默认继承模型 gpt-6-luna。对DEV042 v0.2.0与source profile做只读复核；没有修改文件、运行测试、访问数据库或网络。结论：**3项P1、2项P2、无P0；仍不可编码。** Noether核对profile内14个migration SHA与PR40提交内容一致，但未运行产品测试或动态迁移。

### 对前轮问题的复核

|发现|结论|需补充|
|---|---|---|
|旧版来源真实性|已关闭（承诺限定）|本地检查14个迁移hash与固定profile一致；profile只验证schema/content，不认证备份生产二进制。|
|迁移前后精确差异|部分关闭，P1仍在|必须指定专门验证旧0.37 profile的代码路径；现有`verify_migrations()`按目标0.38清单比对，会要求vector 006，不能验证迁移前状态。需要先恢复并按旧profile核对，再进行006，再逐主键/对象做diff。|
|激活与hold|部分关闭，P1仍在|`recovery_audit`没有覆盖`vka_queue.source_removals`任务/索引尾账；逐topic授权spec摘要与未结状态的激活判定也要明确。|
|源冻结与激活后边界|部分关闭，P1仍在|回执未绑定源根路径。现有`lifecycle.lock`是协作式文件锁，不阻止旁路数据库客户端；需绑定根路径/身份，并说明服务停机与无旁路客户端的检测/威胁边界。|
|有界回填|部分关闭，P2仍在|批次与时限已有，但`extract_declarations()`仍排序并构造全量list；须改为稳定有序cursor和generator，并限制每批去重/插入内存。|
|阶段回执|部分关闭，P2仍在|状态图包含`forward_only/manual_recovery`，phase枚举未包含；统一哪些是真实phase、哪些是单向marker，并定义崩溃后拒绝续跑语义。|

### v0.4 修订后的处置

DEV042 v0.4.0补入独立source profile迁移账本校验、源/目标锁内流式逐主键比较、固定catalog增量fixture；扩展source-removals及隐私清除/备份副本尾账；绑定源/目标规范化路径、设备号/inode和system ID；明确lifecycle lock的协作边界与旁路连接检查；要求迁移期间冻结账务账户和停用每主题grant，用户逐项重新授权；并将phase与service_started/manual_recovery标记分开。此版本尚未复核；在新一轮独立复核通过前，**不开始实现**。这些仍是设计文档变更，未运行测试或真实数据操作。

---

## Anscombe 对 v0.4 的设计充分性复核（2026-11-20）

复核者 Anscombe，调用 ID `01a1f727-b306-7783-b6bd-6661fc6146f4`；模型 gpt-5.6-luna。初次回执按代码实现审查，将“尚无实现”列作阻断；协调者明确纠正任务范围后，Anscombe重新按**编码前设计是否可执行/可验收**给出结论。只读检查，无编辑、无测试、无数据库或网络访问。修正口径后结论：**v0.4 尚有2项P1、2项P2；无P0，暂不直接编码。**

### 设计问题

|级别|问题|v0.4复核意见|
|---|---|---|
|P1|catalog比较事务契约冲突|任务要求源侧read-only repeatable-read比较，但现有`scripts/pg_snapshot.py`使用临时对象且明确需要read-write事务。必须选定接口：允许仅临时DDL并强制rollback，或实现不使用临时DDL的纯catalog comparator；还需明确owner/ACL是否纳入比较。|
|P1|source_removals/隐私备份输入不完整|source_removals主体条件已较清楚；但操作员如何提交隐私manifest、外部备份副本清单、清理回执与“无副本”声明没有固定输入格式/完整性规则。缺输入时也不能区分无副本与未找到副本。|
|P2|双根启动/锁交接细节|还需明确0.38如何校验并短时打开0.37 PG且不调用旧Python服务、源PG配置/二进制、activation命令退出到target run之间的锁交接、中断后PG停机和锁重取，以及旁路client验收方法。|
|P2|phase与激活重试表|状态图、正文和验收对`activation_pending`恢复有原则但缺完整合法转移表；需列出中断时字段、幂等步骤和`failed/aborted/activated`终态行为。|

### v0.5 处理状态

Anscombe v0.5复核，调用ID `01a1f73b-5424-7cc3-9630-7892a3bccc54`；模型gpt-5.6-luna。按编码前设计充分性检查；只读，无代码编辑、测试、数据库或网络访问。结论：**1项P1、正文列出3项P2、无P0；暂不进入编码。**复核摘要称“2项P2”，但详细正文实际列出3项P2，协调者按三项正文全部处理，并请下一轮复核澄清计数。

|级别|问题|v0.5复核意见|
|---|---|---|
|P1|隐私清单与source_removals绑定不足|cleanup topic元素没有`owner_id`/privacy `instance_id`，无法与以owner/topic键的purge唯一匹配；source-removals缺固定投影顶层、owner/instance绑定、canonical排序/hash、copy_id唯一性与字段约束/错误码。|
|P2|catalog输出仍有歧义|未定义对象类别边界、字段顺序、NULL/数组/表达式规范化；应以固定JSON schema或fixture权威输出，避免各实现签名不同。|
|P2|源配置映射仍有占位|未列出FORMAT3精确键集/嵌套格式、文件权限、PG配置校验项及从旧配置到0.38操作器的适配。|
|P2|activation_steps语义未完全机械化|缺固定step键集、各step实际完成证据和不变量；`target restore_hold=false`后、`activated`持久化前必须明确普通`run`仍被拒绝。|

### v0.6 修订状态

DEV042 v0.6.0针对上述问题补固定source-removals投影行和绑定键、实例/owner与backup SHA绑定、内容/原字节双hash、排序/空值/错误码及限额；cleanup清单按`(owner_id,topic_id)`匹配全量privacy manifests，明确copy ID唯一性、字段限制、状态枚举和数组顺序；列出FORMAT3配置keyset、`pg_config`/`prerequisites`字段、权限及PostgreSQL运行参数，并规定专用`SourcePostgresSpec`字段映射；固定catalog section/schema、字段来源/排序/NULL/deparse/owner-ACL范围；固定五个activation step与每步持久证据，并规定`activation_pending`下即使本地hold标志已清除，普通run仍必须拒绝启动。等待Anscombe新一轮设计复核；复核通过前不编码。上述均为设计文档修改，未运行产品测试或真实数据迁移。

---

## Parfit 对 v0.6 的独立设计充分性复核（2026-11-20）

复核者 Parfit，agent ID `01a1f75e-87ad-7eb2-a443-caa836e00f9b`；模型未指定。只读审查DEV042与v0.5审查记录；未修改文件、未运行测试、未访问数据库或网络。按编码前设计充分性口径：**P0：0；P1：3；P2：3；暂不建议进入编码。**

### P1

|问题|复核意见|
|---|---|
|投影生成/备份绑定顺序|`source_removals`投影依赖manifest/dump SHA，但未定义先预检、旧版backup、生成绑定投影的唯一顺序；未明确备份前待处理source-removal任务如何阻断。|
|隐私清理绑定具体副本|清理文件顶层system ID与manifest/dump SHA未明确等于本次迁移receipt；每个copy没有区分本次迁移backup与可能含purge前内容的其他历史副本，也没有dump SHA标识具体副本。|
|源配置hold状态跨阶段冲突|初始校验要求旧`restore_hold=false`，激活后/运行又要求`true`；需要按phase/step定义配置校验期望值及原配置对比。|

### P2

|问题|复核意见|
|---|---|
|catalog字段/数组|section与部分序列化约定已增加，但PR40查询列依赖、types/type_labels字段及数组逐列排序规则仍需固定。|
|copies是否必需|topic元素列为固定`copies`键，正文又称省略等于无副本；需要固定为必需并用`[]`表示无副本，或声明可选。|
|首次启动后的重启|`service_started_at`写入后，正常停止/意外退出后是否允许再次启动不明确；需要区分回退限制与目标服务的显式正常重启。|

### v0.7 修订状态

DEV042 v0.7.0定义四段唯一流程：源库preflight先挡住待处理队列/费用和数据库状态，之后由0.37 backup生成FORMAT3，再由`inspect-source --bind-backup`核对源inventory并生成绑定实际manifest/dump SHA的投影，最后迁移命令复验后创建目标；外部cleanup JSON顶层哈希必须匹配本次迁移backup，copies只列带manifest+dump SHA绑定的历史副本；源配置按迁移前、activation_pending各step、activated分别校验`restore_hold`并对照原配置SHA；catalog投影固定PR40 helper SHA及新增类型字段，规定数组保序/排序方式；`copies`固定必需、无副本写`[]`；首次service marker只写一次，服务不自动重启，显式run通过不变量复验后可重启。等待新的独立设计复核；复核通过前不编码。以上均为设计文件修改，无产品测试或真实数据迁移。

## 协调者对 v0.7 的一致性自检与 v0.8 修订（2026-11-20）

协调者在准备实现前发现 v0.7 生命周期表存在一处内部冲突：一方面要求 activated 后用户可逐 topic 重新授权；另一方面又要求每次目标服务启动时 billing/grants 仍保持冻结/停用，合法重新授权后将无法重启。

v0.8 将冻结 account、停用 grants 定义为迁移交接及 activated 提交时的门禁/审计快照；`activation_pending` 恢复仍要求冻结状态可验证。进入 `activated` 后，用户按现有授权与费用策略显式变更属于正常运行状态，启动校验只检查迁移身份/回执、源根 hold、manual-recovery 与进程状态，不将历史冻结当永久运行条件。授权后仍由常规门禁决定是否可外发/收费；不自动切换供应商；迁移回执保留初始快照，不随正常业务授权改写。任务包增加激活后重新授权与重启的验收条件。

当前 DEV042 为 v0.8.0，等待独立只读复核；复核前不编码。本次仅修改设计文档，未改产品代码、未运行测试或访问数据库/网络。已请 Parfit 停止对过期 v0.7 的复核，改审最新 v0.8；其对 v0.7 是否已形成结论尚待回执。

## Parfit 对 DEV042 v0.8 的设计复核（2026-11-20）

复核者 Parfit，agent ID `01a1f75e-87ad-7eb2-a443-caa836e00f9b`；模型元数据未提供。只读检查任务文档及相关billing/launcher代码；未编辑文件、未运行测试、未访问数据库或网络。按编码前设计充分性口径：**P0：0；P1：2；P2：4；暂不建议进入编码。**审查内容读取时页首版本仍显示v0.7.0，而正文/版本记录已为v0.8.0；协调者已统一页首状态为v0.8.0，v0.9继续保持统一。

### P1

|问题|复核意见|
|---|---|
|缺用户显式解冻billing account入口|现有`policy-put`会启用grant并写预算，但不将`accounts.frozen`改回false；请求准入持续返回`account_frozen`。需独立显式resume动作，不得由run或policy-put隐式解冻，并核查未结算operation和剩余额度。|
|源`restore_hold`副作用与step marker崩溃冲突|phase配置校验在`source_restore_hold_set=false`时只接受hold=false；但副作用可能已把hold写成true而step marker尚未fsync。此窗口会在恢复器识别副作用前被通用配置校验拒绝。应先检查绑定SHA与副作用，再允许精确postcondition补记step。|

### P2

|问题|复核意见|处置|
|---|---|---|
|页首版本不一致|复核时页首为v0.7.0，正文和版本表为v0.8.0。|协调者已在v0.8任务包页首/状态栏统一为v0.8.0；v0.9继续版本号同步。|
|catalog引用标识|新增types字段内的关系、collation、opclass和函数引用不能只写“schema-qualified”；需无OID且可区分重载/访问方法的稳定编码。|v0.9固定为JSON数组tuple：schema/name、opclass/access method、function kind/argument type identities；原始名称字符串、参数顺序固定、空值null。|
|source-removal当前代次/历史任务语义|“index revision有效”未定义；允许新generation覆盖旧任务结果时，不能修改历史任务或回执。|v0.9明确定义scope active pointer、唯一active generation、profile、built_data_revision/data_revision和正index_revision的联合判定；仅影响迁移准入，历史任务与回执只读保留，报告单列派生判断。|
|异常退出后残留进程|当前launcher子进程使用独立session，父进程意外退出后worker可能遗留；端口检查不能发现不监听端口的worker。|v0.9要求私有service-run.json、进程启动握手注册、PID+进程组+OS启动时间+executable/argv摘要；重新run前扫描所有进程组，残留/不完整/身份不符时manual recovery且不自动kill。|

### v0.9 修订状态

DEV042 v0.9.0新增用户显式`vka-billing account-resume`：要求owner/version/确认短语匹配、全部grants inactive、无dispatching/unknown operation、无reserved余额、指定月额度足以覆盖当前支出；事务内CAS解冻并递增版本，只出具本机回执，不启用grant或外呼。源hold恢复器按原配置SHA与精确held配置SHA识别“副作用未发生/已发生但marker未落盘”两态；补全catalog tuple、source-removal代次/历史只读、服务进程组清单及恢复拒绝条件。当前等待独立设计复核，复核通过前不编码。上述为文档设计修订，尚未运行产品测试。

## Parfit 对 DEV042 v0.9 的设计复核（2026-11-20）

复核者 Parfit，agent ID `01a1f75e-87ad-7eb2-a443-caa836e00f9b`；模型元数据未提供。重新读取任务文件并确认页首为v0.9.0。只读检查；未编辑文件、未运行测试、未访问数据库或网络。结论：**P0：0；P1：1；P2：2；暂不批准按v0.9.0开工。**

### P1

|问题|复核意见|
|---|---|
|源held SHA必须先于配置副作用持久化|v0.9要求marker=false时依据回执中的expected held SHA验证，但step描述未规定SHA写回migration-state的先后。若先替换`local.json`、后保存SHA，崩溃窗口无法安全识别。应先持久写intent和expected SHA，再替换/fsync配置，复读验证后写step marker。|

### P2

|问题|复核意见|v0.9处置|
|---|---|---|
|账务恢复确认未绑定月额度|确认短语含owner/version，却不含命令写入的monthly_limit；输入文件可能被修改而复用同一确认。|v0.10把精确monthly_limit加入`RESUME_BILLING`确认短语；测试额度变更但确认短语未更新时拒绝。|
|service-run状态/转移未固定|已有进程身份清单和残留拦截，但未固定state枚举及prepared/start/stop/fail/manual路径。|v0.10固定run/process状态枚举、合法转移、显式run-reconcile与恢复回执条件。|

### v0.10 修订状态

DEV042 v0.10.0规定每个activation step先写不可变intent并fsync；source restore-hold的expected SHA在替换`local.json`前持久化，崩溃恢复只接受精确pre/post SHA。账务恢复确认绑定monthly_limit。service-run枚举准备/启动/运行/停止/失败/manual/reconciled状态，记录PostgreSQL、Redis、API与Worker身份；父进程/身份异常进入run级manual，只有显式`vka-local run-reconcile`在核实进程组、PostgreSQL、端口和socket均停止后出具回执，才允许新run，不自动kill或清理。migration receipt的顶层manual标记只表示迁移根/身份/回执不变量损坏。当前请求Parfit复核最新v0.10；复核前不编码。文档变更，没有产品代码或测试运行。

## Parfit 对 DEV042 v0.10 的设计复核（2026-11-20）

复核者 Parfit，agent ID `01a1f75e-87ad-7eb2-a443-caa836e00f9b`；模型元数据未提供。重新读取工作树并确认页首为v0.10.0。只读审查；未编辑文件、未运行测试、未访问数据库或网络。结论：**P0：0；P1：1；P2：0；暂不批准实现。**

### P1

|问题|复核意见|
|---|---|
|正常关闭缺PostgreSQL停止顺序|任务规定正常退出停止Worker/API/Redis并将进程记stopped，却未写由`pg_ctl`管理的PostgreSQL也须停止；这与显式重启可运行及run-reconcile要求PostgreSQL已停相冲突。需规定正常关闭顺序、`pg_ctl`停止和确认条件，以及只有PG真正退出后才能将run标为stopped。|

### 已复核通过

- source held SHA intent先持久化并fsync，再替换`local.json`，恢复pre/post窗口明确。
- account-resume确认绑定monthly_limit；grant/费用/未知操作门禁和无外呼要求足够。
- service-run状态枚举、子进程登记握手、进程身份与run-reconcile门禁已明确。

### v0.11 修订状态

DEV042 v0.11.0规定正常run进入stopping后，依序停止imports/sources Worker、API、Redis，然后退出database上下文，由其执行`pg_ctl -m fast -w stop`。只有`pg_ctl status`显示停止、`postmaster.pid`消失、PostgreSQL socket清除且进程PID/启动时间已退出时，PostgreSQL和run才可标记stopped；任何超时/失败转manual recovery并拒绝重启，run-reconcile只读核验、不替用户停服。增加正常停服故障注入验收；等待Parfit重新复核，之前不编码。
