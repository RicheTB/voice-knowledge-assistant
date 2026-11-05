# DEV013 切片 A 实现回执

范围：仓库 /Users/zyb/Desktop/mcp/voice-knowledge-assistant。先读取 AGENTS.md、CONTRIBUTING.md、README.md、ARCHITECTURE.md、docs/tasks/DEV-013.md 与现有 ChatRepository/迁移/pg_dsn fixture。遵循用户直接写入授权，Git/BM/依赖/旧迁移/共享文档/网关/finish hook/API 均未编辑；主负责集成及独立复核。未执行 Git 或 BM 命令。

## 仓库源码写集

- packages/core/vka_core/billing.py
- packages/core/vka_core/billing_sql/001_billing.sql
- tests/test_billing.py
- tests/integration/test_billing_pg.py

本目录保存临时 PG runner、执行日志与此回执。首轮 ruff format 未加 --no-cache，可能更新仓库既有忽略目录 .ruff_cache 的工具缓存；未将缓存作为源码产物、未删除或改写其他协作者的缓存。后续全部 ruff 使用 --no-cache，pytest 使用 -p no:cacheprovider、PYTHONDONTWRITEBYTECODE=1。

## 冻结接口与接线

全部冻结公开方法均已实现，BillingRepository 继承 ChatRepository；BillingError 继承 ChatError，只暴露固定 code。

- operation 主键字段：operation_id；response_id 为唯一派发身份。
- summary.grant 为 null 或 {version, active, spec}，spec 为完整非秘密授权快照。
- summary 额外字段：month、owner_version、monthly_limit_microusd、spent、reserved、frozen、topic_spent、topic_reserved；未配置时 owner_version=0、monthly_limit_microusd=null，不创建默认账户或 grant。
- admit 首次返回 {created:true, operation, dispatch_token}；存在操作时仅 {created:false, operation}。重复 admit 即使传入不同 payload/token 也只读取原 operation，不替换、不取回 dispatch_token、不再次占额。
- operations 的游标为 operation_id UUID 字符串，按 UUID 升序；默认50、最大100。recover 默认/最大100。
- 金额为整数 USD microUSD；输入和输出分别 ceil(count * frozen_price / 1000000)，再求和。月度账户 owner 跨主题共享；topic_spent/topic_reserved 跨 grant 版本与月份累计。主题 policy 中的 monthly_limit 是该版本写入的快照，当前 owner 总限额以 summary.monthly_limit_microusd 为准。
- input_token_limit 与 admit input_tokens_bound 已依用户本轮批准从 1,000,000 放宽到 1,048,576，Python/SQL/测试同步；百万 token 计价分母仍为 1,000,000。除该批准调整外，公开签名无需调整。
- admit token 上界要求正整数（input 1..1048576、output 1..8192）；真实已知 usage 允许0，必须严格 int、非 bool、非负且 <=2^63-2，缺失 usage 拒绝。计费 NUMERIC 无固定精度并由 Python int 对外返回，超 bigint 的估算可记账。
- spec.expires_at 接受带时区 datetime 或 ISO 字符串，规范化为 UTC ISO；allowed_data/data_kinds 排序规范化。owner/topic/UUID/usage/金额/分类/快照/审计文本等在打开 DB 事务之前验证。
- receipt_key 为 owner 范围唯一，ASCII可打印1..128；同键跨操作、改usage、改actor/reason/action 均冲突。reason/actor 经既有 _text NFC/换行/strip 规范化，分别限2000字符/8000字节、128字符/512字节。
- 每次成功 CAS policy 写入产生新的 owner/grant 版本及 owner context revision；准确 expected+1 重放不推进。revoke 推进 grant/owner 版本及 context revision；仅 expected+1 的准确重复撤权幂等。政策更新不清余额或解除 frozen。

## 并发、unknown 与发布语义

所有业务写入先用既有 _owner；需要 vector scope 的 put/revoke/admit 再用既有 _scope。结算/人工核对/recover 不检查会话、取消、撤权、当前预算或 grant active，避免阻塞本地账务。迁移独立显式执行，调用方须先显式应用旧 vector/chat 迁移，本类 migrate 不隐式调用父迁移。

admit 一事务写 dispatching 意图与 owner 原月/主题预留，并检查 call 上界；没有可自动回收的未派发 reserved 阶段。执行 token、response deadline、未删除会话、context revision、完整当前 snapshot、grant active/version/expiry/provider/endpoint/model、实际 data_kinds、token上界均检查。admit 使用同一个 DB UTC 时刻保存创建时间与归属月份。None snapshot 不能绕过已存在 active generation。

mark_unknown 和超期 recover 保留全部原月/主题预留。unknown 只用 reconcile 进入 settled/released，普通 settle 对 unknown 报 operation_conflict；这是本实现的显式状态机选择，方便主网关对接。reconcile 为受信内部方法，release_proven_unbilled 要求双usage为null、非空依据与actor；不宣称自动验证人工提供的供应商证据。

settle/reconcile 使用 operation 冻结单价及原月份。usage 超 input/output 预留边界或估算超过预留时仍记录真实计数与估算费用、释放原预留、冻结整个 owner。冻结没有自动解冻入口。计费是按冻结单价与已知usage估算的上界，不等于供应商最终账单，不保证供应商usage正确，也不计算实际cache折扣。

guard_result 只使用传入 conn，不开事务；调用方先持有 owner/scope 锁。有 operation 时，仅 settled 且当前 grant active/version相同/未过期可发布；released 也不可发布。没有 operation 时返回true，只供主的无模型本地拒答路径，主 finish hook 须维持这个前提并继续做既有 response/context/snapshot 检查。

公开 operation 为白名单，保留冻结 spec/data_kinds/context快照、费用/计数/state/overrun/时间/response关联；不返回 dispatch_token、执行 token、payload hash、正文、审计 reason/actor 或凭据。查询不依赖会话未删除，已取消/删除会话仍可查原操作并结算。

## 实际验证与过程

工作目录均为仓库根，使用现有 .venv Python3.11/依赖，未安装任何东西。

1. 离线测试：
   PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider tests/test_billing.py -q
   最终：88 passed in 0.38s，0 skip。
   初次：86 passed / 1 failed；原因是放宽token上界时误改了一个纯计价测试的参数而未更新期望值。已恢复百万分母边界并新增1048576应向上取整用例，后续88项通过。

2. 静态检查：
   .venv/bin/ruff check --no-cache packages/core/vka_core/billing.py tests/test_billing.py tests/integration/test_billing_pg.py
   结果：All checks passed!
   .venv/bin/ruff format --no-cache --check packages/core/vka_core/billing.py tests/test_billing.py tests/integration/test_billing_pg.py
   结果：3 files already formatted（最终回读见下方）。
   初次lint有一条101字符SQL字符串，拆行修复。

3. 真实 PG：
   PYTHONDONTWRITEBYTECODE=1 .venv/bin/python /private/tmp/vka-dev013-billing/run_pg.py > /private/tmp/vka-dev013-billing/pg-final.log 2>&1
   runner 只新建 /private/tmp/vka-pg-*，使用现有 PG17/pgvector，创建 DEV002_TEST_CLUSTER marker、0700目录与Unix socket、listen_addresses=''；复用 tests/integration/conftest.py 的 pg_dsn 创建/删除每用例独立DB，最后停机删除本次集群。
   内部命令：现有 .venv/bin/python -m pytest -p no:cacheprovider tests/integration/test_billing_pg.py -q -ra。
   首次沙箱 initdb 失败（shmget Operation not permitted），未进入PG测试，不算pass或skip；日志 pg-first.log。随后经执行权限审查允许，同一隔离方案成功执行；阶段结果先43 passed in 9.89s，再补充用例50 passed in 11.15s。最终版51 passed in 11.85s，零跳过；stdout见下方。

PG覆盖：策略CAS/replay与owner revision、撤权replay、跨topic共同月度并发、同topic不同response并发、同response四线程唯一创建、三层限额分别拒绝、取消/过期/token/删除/忘记/资料/授权失效、取消owner锁序、撤权/删除/预算变化后late settle、冻结价格、并发重复/冲突receipt、缺usage拒绝、越界冻结跨topic、unknown/reconcile审计、proven-unbilled释放、跨月recover持久化、三阶段commit成功丢失回执、admit余额故障回滚、settle/reconcile回执故障回滚及冻结回滚、公开游标/owner/topic隔离、删除后原操作可查、guard状态/到期、迁移漂移、真实合成active索引snapshot、1048576边界及超bigint金额。

## 未决限制与验收边界

- 无未解决的A内实现阻塞；最终PG为51 passed in 11.85s，零跳过。
- 未运行整个仓库回归或完整 scripts/test_pg_queue.py（它会运行全部integration与queue重启smoke）；本次实际PG结果只覆盖 billing 模块。标准runner天然收集本新增文件，主可运行完整回归。
- 没有调用供应商/下载模型/使用密钥/连接现有库；全部数据合成。未声称真实供应商账单或端到端产品验收。
- 网关、finish hook、安全认证HTTP/CLI、配置、包构建和文档由主接线，本写集不修改这些文件。独立复核尚未进行，不能标整票done。

## 最终验证回读

真实PG最终stdout：

```text
...................................................                      [100%]
51 passed in 11.85s
```

最终ruff format --check：3 files already formatted；ruff check：All checks passed!

最终源码SHA256：

- `packages/core/vka_core/billing.py`: `c67d0b994acf035edc0c3261c59e37d3540aec201945a99d22e2b279f9ccd5b6`
- `packages/core/vka_core/billing_sql/001_billing.sql`: `1777dc5916355643652cff31346ba3b875a3364c84c00568a2da1b339998535f`
- `tests/test_billing.py`: `d9b5077d32b509d31a0cc8429640145008a7be5f9c4045341c49e0856dc7a4da`
- `tests/integration/test_billing_pg.py`: `48a7bd72a91009e9fd9360685543a4af8e612981d178c3060d51525a55ad5cf7`

最终PG执行成功，无跳过；无A内测试待跑。完整仓库回归、主网关集成和独立复核仍由主负责。
