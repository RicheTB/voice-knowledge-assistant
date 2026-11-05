# DEV014 进程监督层独立复核

日期2026-11-05。结论：**解析监督器存在1个P2和1个P3；当前不能无条件签收进程层。** Hubble抓取监督层在本轮已测边界内未发现新增阻断缺陷。A/B四项旧P2的独立复验另见 [AB-RECHECK.md](/private/tmp/vka-dev014-review-process/AB-RECHECK.md)，不能用其通过覆盖本报告的问题。不宣告DEV014整票完成。

## 范围与版本

只读仓库 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`，branch `task/DEV-014-bounded-sources`，HEAD `6c32ff60c874444d841ec367a474d2c1e430dbf1`。读根AGENTS、当前DEV014 v0.3.0、Hubble回执 `/private/tmp/vka-dev014-fetch-supervisor/RECEIPT.md`，沿用已读README/CONTRIBUTING/ARCHITECTURE。独立复核6文件：source_supervisor/source_downloader/fetch_supervisor与各自测试；为确认实际kill/RSS行为，只读了直接依赖local_encoding的对应helper。没有审查或修改主的PG/worker/持久实现，未与Archimedes范围重叠。

全部新增/修改限于 `/private/tmp/vka-dev014-review-process/`。仓库、Git引用/配置、依赖、BM、共享文档均未写；原A/B red报告、原探针和原结果的hash再次验证不变。进程fixture不用真实DNS/网络/供应商，不读取个人资料；全部正文、异常、env与路径标记合成。解释器/已安装依赖/系统工具仅作运行时读取。没有以main作者50通过或Hubble399重叠集合代替独立执行。

Hubble4文件与作者回执SHA完全匹配；解析监督器与其回执依赖快照相同。A/B在初始阅读期间并行返工，初始extract曾读到 `bcb10c72…`；**实际151测试开始和结束均已是最终extract `2990a374…`、fetch `82bb9e6d…`**。以逐次机器可读hash为准，不将WIP读数冒充冻结验收。

|文件（相对仓库）|本轮SHA256|
|---|---|
|`packages/core/vka_core/source_supervisor.py`|`3c297f5b985b534f5de5356c4d56829a81e98763958dd1c669ae5fbad405c731`|
|`tests/test_source_supervisor.py`|`c048d80b5ec5d1954083ba7a5e3ec75a6eb89383b690bb66f26eb1589710b55c`|
|`packages/core/vka_core/source_downloader.py`|`ee1b53b7557b8ab8c2aaa82c85336b7a453de5275fc49389caf9e5055807a697`|
|`tests/test_source_downloader.py`|`229bb3483720c8227ed79e083e96c6562ca96abd19c93c547fe5bae62702db3c`|
|`packages/core/vka_core/fetch_supervisor.py`|`a50f8cf8b2ef7df1300c7fcfbf0e63e83060f0dcea02322eeee5322edb8b2bb4`|
|`tests/test_fetch_supervisor.py`|`c27f0df405751b4c34068b6704755146387bf6617ed864e53ebf3550d7ee4030`|
|`packages/core/vka_core/local_encoding.py`（只读依赖）|`4afb309713fea838f27317121724b37eea30efd3e5bca05eb6973f08cdb0870d`|

完整依赖及前后核对：`existing-hashes.json`、`verification-final.json`。

## P-P1 — P2：重复监控异常使解析watchdog退出，阻塞回调期间失去杀子保障

精确定位：[source_supervisor.py:165](/Users/zyb/Desktop/mcp/voice-knowledge-assistant/packages/core/vka_core/source_supervisor.py:165)，关键165–169行；触发点139行，未到达的failure锁存/kill为170–176行。

`_run` 捕获一次未知监控异常后，为优先报告stop/deadline/lease而再次调用 `remaining()`；这次仅捕获 `SourceProcessError`。若失败原因是持续的 `os.fstat(output_fd)` 异常，第二次仍抛 `OSError`，线程直接异常退出，不锁存monitor_failed，也不执行独立kill/reap。

独立实际复现使用自建真实Python子进程、真实 `/bin/ps`、真实monotonic和信号：

1. 子进程sleep30秒；父heartbeat第二次调用阻塞在测试Event，模拟同步PG等待。
2. 仅对watchdog线程查询该输出FD的fstat注入持久OSError；不替换时钟、RSS、kill或父guard。
3. 父wall设0.4秒，保持callback阻塞越过上限。初次观察在0.612秒：parent仍阻塞、**child仍活着、watchdog已退出**。
4. stderr包含完整 `Exception in thread vka-source-watchdog` traceback以及合成异常标记 `SYNTHETIC_SECRET_STORAGE_PATH`。
5. 释放callback后，父才发现resource_limit并以普通cleanup终止子进程（初次返回码-15）；私有目录最终清理。晚到True未造成成功，但不能补救此前失去独立资源保障。

完全相同的抓取监督器对照：`fetch_supervisor.py:96–109` 捕获回查中的未知异常，锁存monitor_failed，子进程SIGKILL（-9）；即使父仍阻塞，子已结束，stderr为空，父释放后仅静态monitor_failed。

证据：[watchdog_repro.py](/private/tmp/vka-dev014-review-process/watchdog_repro.py)、[watchdog-fstat-results.json](/private/tmp/vka-dev014-review-process/watchdog-fstat-results.json)、`watchdog-fstat.log`；初次值另保留 `watchdog-fstat-initial.json`。该脚本最终以exit1报告未满足保障，不把“观察器运行结束”当通过。

这是监控syscall故障注入，不是证明普通PDF能制造fstat异常，也没有真实密钥泄露事件。**已证明的实质问题是错误路径破坏独立kill保障，并向stderr泄出未受静态协议约束的异常文本。** 不把父函数仍等待DB timeout本身算缺陷。

修复方向：错误回查未知异常时仍维持静态monitor_failed，确保failure锁存与杀子清理路径始终执行；清理失败也只能静态记录。补“监控失败持续发生且父callback被挡住”的真实进程回归，不能只模拟一次 `_sample_rss` 失败后所有其它监控正常。

## P-P2 — P3：解析启动命令中的禁写字节码设置无效

精确定位：[source_supervisor.py:190](/Users/zyb/Desktop/mcp/voice-knowledge-assistant/packages/core/vka_core/source_supervisor.py:190)，关联197行。

`[python,-I,-m,...]` 配置env `PYTHONDONTWRITEBYTECODE=1`，但 `-I` 隐含忽略Python环境变量；实际子解释器 `sys.dont_write_bytecode=False`。本轮保留该启动器的flags/env/FD设置，仅将入口替换为自建诊断程序并导入**复核临时目录中的合成模块**，观察到 `.pyc` 实际生成。没有为证明此问题而写仓库。

抓取启动器已有 `-I -B`，相同对照为 `dont_write_bytecode=True`、不产生pyc。两者的isolated均为1，合成父秘密未继承，额外可继承FD也均已关闭。因此本项是可避免的目录外缓存副作用/配置失效，**不是env秘密泄露或-I隔离失败**。

证据：`process-results.json` 中 `parse_startup_minimal_env_I_closefds`、`fetch_startup_minimal_env_I_closefds` 和红项 `parse_bytecode_setting_effective`。修复为解析命令也显式加 `-B` 并调整启动命令断言。

## 独立实际验证

环境：macOS26.1 arm64、Python3.11.16、pypdf6.21.4、pytest9.2.0，既有项目venv。没有安装依赖。

### 命令与实际结果

均在 `/private/tmp/vka-dev014-review-process` 执行：

```sh
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/run_existing.py \
  > /private/tmp/vka-dev014-review-process/existing.log 2>&1

/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/probes.py \
  > /private/tmp/vka-dev014-review-process/process-probes.log 2>&1

/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/watchdog_repro.py \
  > /private/tmp/vka-dev014-review-process/watchdog-fstat.log 2>&1

/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/verify_recheck.py \
  > /private/tmp/vka-dev014-review-process/verification-final.log
```

|执行|结果|含义|
|---|---|---|
|现有3测试文件|**151 passed in 15.98s**，exit0|解析50+C101；不重复算Hubble399中的fetch248|
|独立实际进程/协议/清理/启动探针|**63执行，62通过，1失败**，exit1|失败为P-P2；详细每项输入/事件/PID/退出码/目录清理见`process-results.json`|
|持续fstat故障的独立进程比较|解析侧保障失败、抓取侧通过，最终exit1|P-P1；与上述63项分列，不混成全绿|
|版本/原件/旧测试AST核验|exit0|`verification-final.json`；未改原A/B证据|

原63探针的初轮为61项/60通过/1失败；随后追加两个真实文件关闭异常探针，最终63项，初轮日志与JSON以`*-initial`保留。两个watchdog观察初轮脚本只输出观察，exit0不代表通过；后补判定退出状态再跑，同一问题仍为红，初次结果保留。未修复仓库源码。

沙箱内 `/bin/ps -o rss= -p $$` 初次exit127、operation not permitted；随后经自动审批允许观察自有进程的执行，使用真实RSS，不替换为假采样值。没有把环境限制计成实现缺陷，也没有未解决自动审批拒绝。既有测试runner向Python孩子补 `-B`、禁pytest缓存、固定临时目录，并审计禁止目录外持久写入；`/dev/null`仅用于丢弃IO。启动flag缺陷用单独临时模块探针保留真实flags验证。

### 通过路径及其证据范围

- **blocked DNS**：真正运行 `source_downloader.main` 与当前 `source_fetch` 的子进程；仅resolver替换为记录后sleep的离线fixture。父deadline约0.35秒杀子，零on_attempt/HTTP连接/GET。这不依赖DNS服务或公网。
- **ACK边界**：实际下载器每跳先记录DNS、发attempt并等stdin ACK；两次redirect准入逐次核对已发生GET数，第二次拒绝只留下第一次GET。父准入阻塞时，wall/lease/stop均导致子-9，事件日志中无connect/GET；晚到True不能恢复。保留的是主明确授权的“ACK控制HTTP/TLS与GET”，没有声称无ACK零DNS，也没有将DNS算作HTTP请求。
- **父callback独立性**：解析和抓取的heartbeat阻塞、抓取的准入阻塞，分别以wall/lease/stop触发真实kill。观察时父线程仍在callback、child已-9；释放后仅resource_limit/lease_lost/stopped。这里的callback是Event模拟PG阻塞，不是实际PG事务。
- **最终成功重验**：child已exit0后，最终heartbeat再阻塞至wall/lease或收到stop，均拒绝成功；最终明确False、抛含合成秘密的异常或在heartbeat中取消也失败关闭。解析watchdog在child退出后会停止，但父在heartbeat返回后仍检查未更新的旧时限，因此测试中没有晚到复活。
- **输出与协议**：实际子写control>512KiB或raw ftruncate至20MiB+1被拒绝；原件0/20MiB完整成功。部分attempt分段、流水attempt、跳号、越域attempt、重复JSON键、done后尾随记录、退出前篡改raw、size/hash/MIME/URI/计数/日期谎报均按预期处理。解析侧重复键/尾随JSON/非法NFC/元数据不符拒绝。尺寸采样不是瞬时硬磁盘额度承诺。
- **kill/reap异常**：对自有进程注入killpg失败，真实helper回退直接kill并reap，返回monitor_failed，日志仅固定文案；没有合成异常标记泄露。真实文件close完成后抛错、目录删除完成后抛错均返回静态monitor_failed，仍尝试其余资源，目录清理完成；没有把测试最后的紧急回收算生产成功。
- **env与FD**：使用生产启动器flags/env/FD配置的实际子解释器诊断；没有继承合成秘密/PYTHONPATH，isolated=1，额外FD关闭。子stderr含合成秘密的恶意协议fixture也未进入父结果/日志。P-P1的线程stderr泄露是单独已报告例外。
- **RSS**：真实ps采样，把测试阈值降到1MiB以验证终止路径；没有分配512MiB，也没有宣称“每次分配前必拦截”。

## 外层前置、未覆盖与交接

**RSS是采样，不是OS硬内存额度；墙钟watchdog约束子进程，父同步返回与最终目录清理仍受PG/可信callback自己的DB timeout约束。** 初始heartbeat确认policy后才启动子；已授权精确host的DNS可先于每次HTTP ACK发生。持久policy revision、20次全Run请求、未知准入不退款/不重放、撤权/取消与最终PG发布原子性由主和PG独立复核负责；本轮不声称这些已经实现或验收。

没有真实PG/worker/供应商、真实外网DNS/TLS、Windows/Linux平台矩阵、完整60s/30s/512MiB压力、内核极端内存/文件耗尽或SIGKILL/断电恢复试验；没有验证任意恶意代码及脱离进程组后代的OS沙箱隔离。两个生产子入口本身不创建后代；本轮只使用明确拥有的子进程，结束均reap，无常驻fixture。对子进程文本内容正确性的保证依赖已复核解析器；父协议重验不等同对任意受攻陷程序的语义认证。

建议由解析监督器写入负责人修复P-P1并顺带P-P2，冻结新hash后重跑本报告相关红探针及解析50/C101回归。保持本报告对应旧hash不变，后续追加复验；A/B原报告同样保留。
