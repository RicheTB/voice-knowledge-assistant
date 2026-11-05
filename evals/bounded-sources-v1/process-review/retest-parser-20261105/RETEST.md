# DEV014 解析监督器两项问题独立复验

2026-11-05。**本次独立复验通过：原进程报告P-P1（P2）与P-P2（P3）可按下列冻结hash关闭。** 未修改仓库；原red报告、探针、结果及manifest保持逐字节不变。本轮不重跑已签收A/B，不代表DEV014整票或PG/worker集成验收。

原报告：[PROCESS-REVIEW.md](/private/tmp/vka-dev014-review-process/PROCESS-REVIEW.md)。本次所有产物独立保存在 `/private/tmp/vka-dev014-review-process/retest-parser-20261105/`。

## 冻结核验

|文件（仓库相对）|用户给定且本次开始/结束均匹配的SHA256|
|---|---|
|`packages/core/vka_core/source_supervisor.py`|`8cdfe86327b5803de0b8124a1fc9c5601caccc3377e116471211e57e21273945`|
|`tests/test_source_supervisor.py`|`2f87fee0adad2304998889b429dcae3c6e08b8a694346bbd78d3e5ac10797eb8`|

其余8个已记录进程/解析/抓取依赖和测试文件与上轮快照一致；包括Hubble冻结4文件以及已签收A/B实现。没有扩大代码搜索或审查PG/worker。完整前后hash见 `verification-before.json`、`verification-after.json`、`existing-hashes.json`。

静态检查确认：监控错误回查新增未知异常捕获，仍锁存monitor_failed并进入reap；reap未知异常映射静态monitor_failed；解析实际命令新增显式 `-I -B`。后两项原问题的实际行为由下列独立进程证据验证。

## 实际命令与结果

在本次独立目录执行，使用项目既有Python3.11.16，无依赖安装：

```sh
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/retest-parser-20261105/probes.py \
  > /private/tmp/vka-dev014-review-process/retest-parser-20261105/process-probes.log 2>&1

/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/retest-parser-20261105/watchdog_repro.py \
  > /private/tmp/vka-dev014-review-process/retest-parser-20261105/watchdog-fstat.log 2>&1

/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/retest-parser-20261105/run_existing.py \
  > /private/tmp/vka-dev014-review-process/retest-parser-20261105/existing.log 2>&1
```

|验证|本次独立结果|证据|
|---|---|---|
|原63项实际进程探针|**63/63通过，exit0**|`process-results.json`、`process-probes.log`|
|原持续fstat异常/阻塞heartbeat专用探针|**解析与抓取对照均通过，exit0**|`watchdog-fstat-results.json`、`watchdog-fstat.log`|
|更新后的三测试文件|**153 passed in 16.60s，exit0**；解析52+C101，无失败/skip|`existing.log`|
|冻结hash、原证据不变、退出与目录清理核验|通过|`verification-after.json`|

这三个脚本和child fixture均从原冻结复核目录复制，只替换ROOT绝对路径；反向替换后逐字节等于原件。没有修改输入、断言、时限、预期或故障注入。原件SHA和副本SHA及替换次数记录于 `verification-before.json`。原件manifest中的每个文件于复验前后均核对一致，未把旧red结果改写为green。

本次使用真实自有子进程、真实 `/bin/ps` RSS采样、实际信号/回收与文件IO，经批准的进程观察权限运行。进程网络仍为离线合成fixture；不访问真实DNS、外网、供应商或个人文件。runner禁pytest缓存、限制写入目录，并为测试启动的Python孩子补-B；**验证生产启动flags的独立探针直接保留生产flags，不依赖runner补-B**。

## 原失败变绿的证据

### P-P1：持续监控错误不再使watchdog逃逸

同一原探针仍令父第二次heartbeat阻塞，wall=0.4秒，并仅对watchdog查询输出FD的fstat持续注入OSError。

- 解析侧观察点约0.616秒：父仍阻塞，子已退出，returncode=-9；watchdog没有未捕获异常输出。
- 释放父callback后，结果精确为 `monitor_failed`，stderr为空，合成异常标记未泄出，私有目录已清理。
- 抓取对照约0.619秒得到相同关闭行为，无回退。

对照原red：解析侧在相同条件下子仍存活，stderr包含线程traceback，父callback返回后才清理。本次已经排除“只在父恢复后最终杀掉孩子”被误算通过：探针明确在父仍阻塞时观察child已-9。

### P-P2：实际解释器禁写字节码生效

原 `parse_bytecode_setting_effective` 现在通过：生产flags为 `-I -B`，`sys.flags.isolated=1`，`sys.dont_write_bytecode=True`，导入自建模块后 `bytecode_created=False`。同时合成父秘密未继承、额外可继承FD关闭。原red中的False/产生pyc已消失，没有为探针写仓库缓存。

## 清理与保留边界

63探针所有记录的自有孩子均已有退出码，所有生产私有目录均已移除；watchdog专用探针解析/抓取两侧也都确认reap及目录清理。原killpg失败回退、文件close/remove错误、超限、晚到heartbeat/取消、协议及成功回执重验路径继续通过。没有测试结束时的紧急回收掩盖生产泄漏。

原结论边界保留：RSS仍是采样而非硬内存额度；父同步调用返回/最终清理仍受DB callback自身timeout约束；ACK针对HTTP/TLS连接与GET，允许已授权精确host的DNS先发生；本轮不验收持久授权、PG发布、整Run预算、任意恶意程序后代隔离或断电恢复。

本次未出现需修正预期的失败、未重复A/B测试。建议主按上述hash登记P-P1/P-P2独立复验通过，并继续其余集成门禁。
