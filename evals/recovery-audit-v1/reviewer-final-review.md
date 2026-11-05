# DEV027 fix1 独立复核签收

结论：本次冻结的受限财务/主题删除投影实现通过独立复核。初审 R1、R2、R3 均已验证关闭；当前审查范围内无未解决 finding。原 `reviewer-initial-review.md`、初次反例及主正常 PG 证据保持原样，本回执追加修复后结论，不改写历史。

签收仅针对下列源码 hash 的实现及已记录的离线/正常恢复证据。不等于参考快照权威、完整尾账、完整 RPO、DEV015 异常信号门禁通过或允许上线；最终共享文档、任务票和发布由主负责，文档正在编辑的部分不在本次冻结源码声明内。实际调用身份/模型以主 actualdispatch 元数据为证。

## 发现关闭证据

未修改原独立 `reviewer-probes.py`，直接复跑；见 `reviewer-probes-fix1.json`：

|原发现|修复后实际行为|结论|
|---|---|---|
|R1：两个 operation 共用 response_id|ValueError 拒绝|关闭|
|R1：两个 topic 删除共用 request_key|ValueError 拒绝|关闭|
|R2：grant 的 topic 不在 topics|两侧均返回且仅返回 grant_topic_missing，保留数据供诊断|关闭|
|R3/P3：released 且 actual=7|两侧均返回且仅返回 released_operation_has_charge，保留数据供诊断|关闭|

有效 unknown 控制例无误报；unknown 月预留缺口仍报 ledger_totals_mismatch；所有成功生成的比较报告 safe_to_resume=false。文件0600往返、读取中实际文件变化拒绝、父目录替换后固定原FD输出的独立探针再次通过。

源码检查确认 secondary_seen 在每个表重新建立，按已验证的 response_id/request_key 检查唯一性；另外两项进入 consistency_issues，不丢弃异常事实、不更改金额或解 hold。新增四个业务用例均在本次独立定向测试内执行。

## 本次执行与结果

工作目录 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`；所有命令退出0，无本轮失败或跳过。

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B evals/recovery-audit-v1/reviewer-probes.py > evals/recovery-audit-v1/reviewer-probes-fix1.json
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B evals/recovery-audit-v1/reviewer-pg-evidence-check.py > evals/recovery-audit-v1/reviewer-pg-evidence-fix1.json
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -B -m pytest -p no:cacheprovider tests/test_recovery_audit.py tests/test_local_recovery_audit.py --basetemp=evals/recovery-audit-v1/reviewer-fix1-pytest-tmp -q > evals/recovery-audit-v1/reviewer-offline-fix1.txt 2>&1
.venv/bin/ruff check --no-cache packages/core/vka_core/recovery_audit.py tests/test_recovery_audit.py scripts/local_mvp.py tests/test_local_recovery_audit.py
.venv/bin/ruff format --check --no-cache packages/core/vka_core/recovery_audit.py tests/test_recovery_audit.py scripts/local_mvp.py tests/test_local_recovery_audit.py
```

独立定向测试：**37 passed in 0.23s**（core30＋CLI7）；Ruff：All checks passed，4 files already formatted。已读取主 `main-offline-fix1.txt`，记录主联合 **129 passed in 0.62s**，不冒称 reviewer 独立重跑全部129项。读源码及回执使用 sed/rg/cat；使用 `python3 -B` 标准库生成起止 hash 清单并断言：四个反例结果准确、有效控制例干净、主原证据字节未改变、冻结文件在复跑期间未改变。

## 既有正常 PG 证据的只读复核

未执行 `main-normal-pg.py`，未启动 PG。原 `reviewer-pg-evidence-check.py` 仅读取 `/private/tmp/vka-dev027-ln9l7i4v` 下三个实际快照、两个比较文件及恢复配置，使用修复后的 core 校验并重算。

两份重算结果与主 JSON 中报告、实际比较文件逐对象完全一致；这五个文件及主正常 PG 脚本/JSON 的字节 SHA 均与初审相同。重放前缺少 target 删除；重放后删除/封存差异消失，但账务仍是 reference settled实际4、restored unknown实际null。恢复侧两笔 unknown 各20，总reserved40、spent0，重放前后金额不变，hold=true。safe_to_resume=false、modifies_restore_hold=false、external_verification_required=true，正常投影未出现新增一致性误报。

五个实际投影/比较文件仍0600，指定 SYNTHETIC_PRIVATE、dispatch_token、endpoint/model 明文标记均不存在；两个根 postmaster.pid 文件不存在。此为既有主正常运行证据的独立只读核对，不是 reviewer 新运行的真实 PG 测试或进程探测。主0外呼的证据边界沿用初审说明。

## 最终源码 SHA-256

起止一致，完整清单见 `reviewer-fix1-start-hashes.json` 和 `reviewer-final-hashes.json`：

|文件|SHA-256|
|---|---|
|packages/core/vka_core/recovery_audit.py|772fa454413c6983c9c60b8f11cdbcd2e04d5197b93d850bc370d16ff2d206ea|
|tests/test_recovery_audit.py|963626d2b3aa1288cb2aea1697fcbbd8a7702d605d58f4a2fbe380be33c362a7|
|scripts/local_mvp.py|be89bef925f53dd94ba13cca06486af6fb054837212db7d0748d52b929c4b5f1|
|tests/test_local_recovery_audit.py|97753b959626702a432a07bdf03332c398db657495bc649fcc84ae2d1d016f4a|

本轮仍只写 evals/recovery-audit-v1/reviewer-*；未修改实现、共享文档、Git、BM，未联网、安装、访问模型、启动服务/浏览器、运行任何信号或 DEV015 被拒探针。受限投影比较的独立签收完成，恢复 hold 和人工外部核对要求保持。
