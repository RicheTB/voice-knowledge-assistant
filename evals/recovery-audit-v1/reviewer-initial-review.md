# DEV027 独立复核：需处理校验缺口，尚未最终签收

基线由主提供：`fe760713e7c2f6b6ef551065dcb5c90466928526`，分支 `task/DEV-027-recovery-audit`；未执行 Git 命令核验或修改。读取 AGENTS 0.3.0、CONTRIBUTING 0.6.0、README、ARCHITECTURE、DEV027 0.1.0 与实现/迁移。实际 reviewer 身份/模型以主 actualdispatch 元数据为证，不自报推测值。

## 优先发现

### R1 [P2] 文件校验漏掉两个已投影的唯一身份约束

位置：`packages/core/vka_core/recovery_audit.py:170–179`。`seen` 只检查 KEYS 指定的主身份，未检查 operations.response_id 唯一性及同 owner 删除 request_key 唯一性。数据库契约分别在 `billing_sql/001_billing.sql:31`、`vector_sql/005_topic_privacy.sql:15` 明确规定。

最小反例 A：复制一条 unknown 操作，只更换 operation_id，保持相同 response_id；月账和主题 reserved 同步从50调整到100。反例 B：两个已封存主题各有删除行，但共用同一 request_key。两个反例重新计算文件 SHA 后，`compare(x,x)` 均接受，返回 `equal_projection=true`，两侧 `consistency_issues=[]`。

这不要求识别伪造快照的真实性，也不主张从不可信文件放行业务；这是只凭现有投影就能确定、且数据库不可能合法产生的身份冲突。应在 validate 拒绝重复 response_id/request_key，或明确报身份一致性问题；增加两条独立反例测试。`safe_to_resume=false` 当前仍正确，但不能代替本票的严格行身份校验。

### R2 [P2] 有费用授权的主题缺失 scope 时不报告投影内关联缺口

位置：`packages/core/vka_core/recovery_audit.py:273–283`。检查覆盖 account、receipt→operation、删除标志↔凭据，却遗漏 grants.topic_id→topics.topic_id；该外键见 `billing_sql/001_billing.sql:25`。

最小反例：保留有效账户、月账、grant、unknown 操作及一致的 reserved=50，删除唯一的 `topics` 行，再计算 SHA。报告仍接受、相等且两侧无一致性问题。该关系所有字段已经在投影中，无需扩展到正文/全库；建议增加 `grant_topic_missing` 等静态一致性项（不必一律拒绝，以便保留诊断报告）。这仅适用于投影自身的确定性关联缺口，不声称检测未被参考快照记录的历史。

### R3 [P3，建议项] released 的非零实际费用可被视为账目一致

位置：`recovery_audit.py:180–188,260–265`。把操作设为 `released, actual_microusd=7`、token 均 null，月账/主题 spent=7、reserved=0。校验与汇总均接受且无问题。业务实现 `billing.py:519–521` 的 released 仅来自 `release_proven_unbilled`，actual 固定0。现有数据库 CHECK 本身也未排除此状态，因此此项属于补充业务语义检查，低于上述明确数据库身份/关联约束缺口。可增加一致性项或严格验证；不要求重算价格/读取 spec 明文。

以上四个构造的完整、可复跑输出见 `reviewer-probes-recheck.json`；R1包含两个构造。程序退出0表示探针执行成功，不表示这四个行为符合期望。控制例同时证明 unknown 月预留缺失会被已有 `ledger_totals_mismatch` 检出。

## 已通过的独立检查及主证据复核

- 独立 core 定向离线：26 passed；CLI 定向离线：7 passed。CLI main 测试将 cancellation_signals 替换为 nullcontext；未执行实际信号路径。
- 独立文件实验：0600往返通过；读取途中真实追加字节被拒绝；输出父目录改名并替换为另一目录链接后，文件仍写入原 FD 指定目录，另一目录没有输出。
- capture 为固定列、参数化 owner、单 RR READ ONLY 前置检查；正文、dispatch_token、payload、reason/actor 不直接导出，spec/event/receipt key 仅摘要。未发现正常 capture 的明文字段泄漏。摘要不是签名，也不声称不可猜测。
- 已读取作者边界回执及主 `main-offline-initial.txt`：后者记录125 passed。这是主的联合测试结果，不冒称 reviewer 独立跑了125项；该原始文件仅含 pytest 输出，不含完整调用命令或 Ruff 输出。
- 已读取主正常 PG 脚本及 JSON，并只读访问 `/private/tmp/vka-dev027-ln9l7i4v` 下的三个实际导出及两个比较文件。用当前 core 重新校验快照和计算两份比较，与主 JSON 中的对应报告、实际比较文件逐对象完全一致。验证脚本/证据为 `reviewer-pg-evidence-check.py/json`。
- 主正常路径：原库结算 target 为4后清除；旧备份恢复侧两笔 unknown 各20，总月预留40。仅重放删除后删除/封存差异消失，但结算差异和两笔 unknown 保留，月账仍spent=0/reserved=40；hold配置仍true；safe_to_resume=false/modifies_restore_hold=false。五个投影/报告文件均0600且指定隐私标记不存在。只读确认两个根 postmaster.pid 均不存在；未启动或探测进程。
- 主脚本无模型/来源调用路径，报告记录provider_calls/source_calls=0；这些计数是脚本声明值，不是独立网络抓包或调用拦截结果。本复核全程未联网。

## 实际执行命令与失败

目录均为 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。读取使用 `rg --files`、`rg -n`、`cat`、`sed -n`、`nl -ba`、`ls`；未执行文档所列服务/安装/PG命令。

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B evals/recovery-audit-v1/reviewer-probes.py > evals/recovery-audit-v1/reviewer-probes-initial.json
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -B -m pytest -p no:cacheprovider tests/test_recovery_audit.py --basetemp=evals/recovery-audit-v1/reviewer-pytest-tmp -q > evals/recovery-audit-v1/reviewer-core-pytest.log 2>&1
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -B -m pytest -p no:cacheprovider tests/test_local_recovery_audit.py --basetemp=evals/recovery-audit-v1/reviewer-cli-pytest-tmp -q > evals/recovery-audit-v1/reviewer-cli-pytest.log 2>&1
.venv/bin/ruff check --no-cache --fix evals/recovery-audit-v1/reviewer-probes.py
.venv/bin/ruff format --no-cache evals/recovery-audit-v1/reviewer-probes.py
.venv/bin/ruff check --no-cache evals/recovery-audit-v1/reviewer-probes.py
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B evals/recovery-audit-v1/reviewer-probes.py > evals/recovery-audit-v1/reviewer-probes-recheck.json
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B evals/recovery-audit-v1/reviewer-pg-evidence-check.py > evals/recovery-audit-v1/reviewer-pg-evidence-check.json
```

除首次 reviewer-probes Ruff check 因 E701/E501 退出1外，上列均退出0；格式化后 Ruff 通过、探针重新执行成功。该失败仅涉及 reviewer 自有脚本格式，不是产品代码失败。未安装任何依赖。

## 读入版本与范围限制

初始及独立离线复跑结束时读取的源码/契约 SHA-256 见 `reviewer-initial-hashes.json`、`reviewer-end-hashes.json`，两时点清单内文件无变更。主要值：

- core：`6db47ab34a4c5e4d24ed5fab547d6cab28af51197d5d77f4ecb1e8ef8152e7a7`
- core tests：`15a82f4a9a97e2eae880e743fa4b2c94d80165436f8e1446ee107e3aa17c0d9c`
- CLI：`be89bef925f53dd94ba13cca06486af6fb054837212db7d0748d52b929c4b5f1`
- CLI tests：`97753b959626702a432a07bdf03332c398db657495bc649fcc84ae2d1d016f4a`
- DEV027票初读：`790b33c80664b5a6f8aa14ce332d3639edc09687013c26e1ff6dffb461332b3c`

PG脚本/回执和实际五个文件的字节 SHA（区别于快照内 canonical SHA）见 `reviewer-pg-evidence-check.json`。主后续说明更新不包含在上述初读版本声明内。

仅写 `evals/recovery-audit-v1/reviewer-*`，包括自有临时测试目录；未改实现、共享文档、Git、BM。未访问网络/外部模型/安装/浏览器/运行服务/发送信号；未运行旧全套或DEV015被拒探针，也未改名、重试或委派该探针。

结论：正常受限比较与hold保留证据成立；R1/R2需主处理并冻结新版本后定向复核，R3为建议项。当前尚不作最终独立签收，不声称尾账权威、完整RPO或MVP上线许可。
