# DEV027 恢复状态核对证据

版本v1.0.0；2026-11-06；任务真源../../docs/tasks/DEV-027.md。只验证受限财务/删除投影，不证明完整尾账、RPO或允许解除hold。

|入口|用途与边界|
|---|---|
|main-final-receipt.json|最终四源码hash、三成员ID/模型、主129/独立37/作者7、wheel与安装边界|
|reviewer-final-review.md|独立反例关闭、四文件Ruff、真实快照只读重算；不是独立启动PG|
|main-normal-pg.py/json|主正常停写备份/同版恢复/删除重放；Fix1前运行，Fix1只改校验与一致性，最终投影重算相同|
|synthetic-projections/|五份原字节合成快照/比较，可移植；不含dump、数据库、私有配置|
|main-portable-check.py/json|用当前core重算归档投影；无PG、网络或服务|
|main-cleanup.json|仅自有临时根的pid/socket缺席及删除确认|
|author-* / reviewer-initial-* / main-receipt.json|初始执行、发现和失败，保留原时点；不能当最终签收|
|ARTIFACTS.json|归档证据与源码的SHA-256索引，不是数字签名|

在仓库根用 `.venv/bin/python -I evals/recovery-audit-v1/main-portable-check.py` 可重算。旧reviewer-pg-evidence-check.py记录原现场路径；根已清理，不再直接执行。原独立回执保持不变。main-normal-pg.py仅在具备独立PG/pgvector及已准备模型资产的环境按任务授权运行；无须为核验归档而重复运行。

主core初次Ruff导入问题已修；125→129是新增四个反例后的重叠集合，不相加。原四个反例发现次级身份重复、授权关联缺主题和released非零费用；最终拒绝畸形身份或明确报告问题，不擅自修账。正常PG恢复侧两笔unknown各20保留，删除重放后费用差异仍可见。所有比较safe_to_resume=false；真实供应商调用0。

## 版本记录

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-06|Codex|冻结只读投影比较的真实证据、失败/返工、可移植重算及边界|
