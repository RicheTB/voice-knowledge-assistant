# DEV-024 独立复核：限定离线范围

结论：在本次静态和纯替身范围内未发现可复现的实现阻断；不构成真实 PostgreSQL、正常启动停止、实际备份恢复或异常生命周期验收。实现冻结通知后记录输入哈希，参见同目录 input-sha256.txt；如这些输入后续变化，结论须针对变化复核。主将串行执行真实 PG，结果本次尚未读取或验证。

静态核对：FORMAT 3 和七 schema 精确集合；inventory 查询所有七 schema 的普通/分区表、逐表行摘要及 sequence，catalog 单独比较；research 和 privacy 建于已有 queue/vector 迁移并由这两套迁移校验覆盖。初始化调用 PrivacyRepository.migrate。恢复持久设置 hold，replay 仅 hold 且显式确认；隐私子进程固定 local owner、隔离 Python、显式禁用 dotenv、仅基础环境与自有 DSN；失败转换为未知结果提示，不自动再次调用。隐私 CLI 使用原 key 的 get，新输出独占创建；确认与清单校验落在既有 PrivacyRepository 中。此为静态路径分析，不能证明真实 PG 语义、锁竞争或完整数据恢复。

实际命令（仓库根目录；无 PG 或供应商连接）：

```
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python evals/local-delivery-current-v1/reviewer-offline/probe.py
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=evals/local-delivery-current-v1/reviewer-offline/pytest-tmp tests/test_privacy_cli.py
```

最终结果：自有纯替身探针通过，验证非 hold 提前拒绝、未知结果一次调用、固定 owner/环境、原 key get、schema 缺失/新增拒绝、research/privacy 四个合成表行摘要、owner/instance/topic/ack 确认拒绝、禁止 cwd dotenv、私有新输出与不覆盖；现有隐私 CLI 测试 16 passed。探针预期测试既有输出路径被拒时 CLI 打印通用失败提示。替身不是 PG，未验证实际行锁、事务回滚、表枚举或数据完整性。没有执行旧 DEV015 信号/phase/stack_smoke 动态探针。

失败记录：自有探针初版构造 PrivacyRepository 使用 `synthetic`，报 QueueError invalid database connection configuration；改为 `postgresql://localhost/synthetic` 后缺用户报 ValueError explicit database host, dbname and user required；最后改为包含用户的合法合成 DSN 后通过；构造器未连接数据库。这是探针输入错误，不是实现回归。主报告其旧离线测试 format2 fixture 首次失败、更新为 format3 后 49 通过，此为主报告而非本复核实测。

模型派发：当前可用工具没有多 Agent 派发能力，无法调用或验证指定 gpt-6.1-terra high，未猜测平台身份。仅本人在此独立上下文执行复核；未改实现、作者测试、任务票、Basic Memory 或 Git。pytest 目录均在 reviewer-offline 内。

## 主执行的正常 PG 首轮证据：只读核对

读取 `evals/local-delivery-current-v1/main-normal-restore.py`、`main-normal-restore-initial.json` 和 `.log`；JSON 与日志中的报告一致，显示六阶段成功，两个自有 PG 的 pid 文件在脚本收尾时均不存在。脚本确实在还原前后执行断言：原快照含 research 政策/运行和 privacy 实例/删除事实；恢复后保留 research run、source artifact 和 unknown 20；导出备份后发生的目标删除并对 hold 恢复根重放，检查目标 research/source 清除、两个删除事实、其他主题一个 source、unknown 20 不变，回执由原 key 查询并与重放结果相等，hold 仍为 true。首次与恢复均调用实际 launcher 路径；这些是主执行的正常路径证据，非复核者独立运行。

另以只读方式读取该次实际备份 manifest、dump、两个回执和恢复配置：manifest 为 FORMAT 3、包 0.22.0，七个项目 schema 共 39 张有行摘要的表、零条 sequence，四个指定 privacy/research 表各一行；dump 字节数及 SHA-256 与 manifest 一致；两个回执 JSON 相等；当前恢复配置 hold=true。此读取没有连接 PG；未独立核实 PG 内实时数据或进程状态。`provider_calls`/`external_fetches` 为脚本报告中写死的计数，不能单靠该字段证明全局网络行为；脚本构造的来源正文和向量为合成数据。脚本及回执没有密码学绑定执行时源码，以下哈希固定本次读到的文件。

```
eeec5df66a6420f46c398ccff636b00b917d0c6e5b0881e6744abab74a090b8e  evals/local-delivery-current-v1/main-normal-restore.py
e9c26b433d0ae10d58d068bf913da36512ba2cc815378475839bae6b0b71c8b0  evals/local-delivery-current-v1/main-normal-restore-initial.json
f83874a261af07b7fb549a3c810609968224410761658a21de02420c93e3d051  evals/local-delivery-current-v1/main-normal-restore-initial.log
8ddead3629f16ff480d86699b16bc2df2e05ab8a3f3be54b7321b1d83fb358e7  /private/tmp/vka-dev024-c1l33_e8/backup/manifest.json
279227b7a23e6c2a1bcdf02f63067e48d52001ca3d043fae14b7acd257d7d5a1  /private/tmp/vka-dev024-c1l33_e8/backup/database.dump
```

本次读取时 launcher 与 privacy CLI 的 SHA-256 与此前独立输入清单一致。此首轮脚本没有演练子命令结果未知时的恢复、真实异常信号、普通 run 或 review-only HTTP；后两项主正在另行验证。测试不证明异常生命周期或跨版本升级。报告初段“尚未读取”的状态由本节更新。

## 最终整合证据意见：只读核对

未发现本复核范围内可复现的实现阻断。主的正常 PG dump/恢复与删除重放证据见上一节；主另外提供的正常 HTTP 回执显示 synthetic 上传完成、sources/imports 流程成功、BGE-M3 CPU profile 索引成功且两次检索响应相同。HTTP 脚本对 `/app/`、topics、上传和两次相同结果有断言；返回 profile 与检索结果支持主提供的本地 BGE 正常路径，但不构成模型质量评测或独立复测。`external_requests` 与 `provider_calls` 是脚本直接赋零的报告字段，并非全局网络监测；collection 的 request_count=0 是该作业结果字段。

恢复 review-only 的脚本检查 `/app/` 和 topics GET、创建主题 POST 和研究策略 PUT 的 409/restore_review_only，以及目标 privacy-preview 的 purged=true；仅覆盖这些具体路由，不能推广为所有端点均已动态验证。`main-normal-stop.json` 记录主在 ready 和 HTTP 后对两套前台 PTY 正常 Ctrl-C，均退出 0、返回 stopped/data_retained，且当时 pidfile/socket 不存在；这是主的观察回执，本复核未操作进程或独立观察，不能证明异常信号/任意中断生命周期。

主提供的 `main-reviewed-source.json` 对五个文件标记一致；本次重新计算 launcher、helper、privacy CLI、pyproject 和 uv.lock 哈希，均与 `input-sha256.txt` 相同。脚本与回执本身没有对执行时源码的密码学绑定；以下哈希仅标识本次只读文件。作者交接回执与 JUnit 记录其最终离线 108 通过（新 92、旧 16），作者此前一次因误断言 chat003 存在出现 1 失败/106 通过，修正后通过；任务票当前已写 chat002。作者结果与本人独立运行的隐私 CLI 16 项重叠，不应叠加计算。本人没有重跑作者新测试。

只读检查 `docs/LOCAL-RUNBOOK.md` 和 `docs/topic-privacy.md`：命令及说明覆盖 FORMAT3 同版恢复、hold/review-only、原 key 回执、`--no-env-file`、不自动重试、外部备份和 unknown 尾账等边界；文档明确真实异常信号路径未独立动态签收和跨版本升级未提供。以上为相关章节的一致性核对，不代表逐条操作演练。

```
98029f2a5ff32dbc7afe58225b6e5477b4851595b47849cb01e8531dd43f563d  evals/local-delivery-current-v1/main-normal-http.py
6b298233d4c4f09ef6da929ebbfd07e4f2ff03e67ff23f8f0e3e9eac7a61fdf2  evals/local-delivery-current-v1/main-normal-http-final.json
48aa3cd95e4ff805dbbb627af8aed2f2f956c50d147f7346ab348878916f7a78  evals/local-delivery-current-v1/main-normal-http-final.log
0ed4b67a9d1ffdf8780651907a99056bed705fa3fcee3398259209c8d01c9f0a  evals/local-delivery-current-v1/main-review-http.json
c52045aae318e3a7d50deb9c8be8c8ffc22c43e04ec4af57bfd4dee2b40039b3  evals/local-delivery-current-v1/main-review-http.log
a4ced06fa7067b6136dd9ef697a6818994e102bcd9e41ac7344e807477578139  evals/local-delivery-current-v1/main-normal-stop.json
a4c5014f42220596994d23e27eb3630ac129e574034a80cac5c14e5f45565d07  evals/local-delivery-current-v1/main-reviewed-source.json
679fbf4e734f124843991433688f3e775245878d8181f6126ff116c4e3bce0e9  docs/LOCAL-RUNBOOK.md
0e5124a2f87120a5b7edd0b3758c4a387ef63d2e027b71b253806dc06418ed5f  docs/topic-privacy.md
```

最终意见限定于上述静态、离线和对主正常路径证据的只读核对；不能据此声称独立动态异常生命周期、跨版本恢复、所有删除尾账完备或完整产品/答案质量验收。主的平台记录提供本次复核派发模型参数与调用 ID；本人运行环境不直接暴露可独立验证的身份信息。本轮未执行测试、PG、信号探针，也未更改实现或共享票据。

## 主的全新 Python 环境安装证据：只读补充

主的 `main-clean-install-final.json` 报告 Python 3.11.16 新 venv、按锁文件导出并核验哈希的依赖安装、0.22.0 wheel 导入及新自有空数据库初始化后停止通过。对应日志显示 66 个包安装、一个本地 0.22.0 wheel 安装、导入版本 0.22.0 和 `initialized_stopped`；主报告亦涵盖 queue006 资源核验。日志本身没有展开成功同步命令或资源断言细节，因此锁文件导出、成功安装时强制 hash 和 queue006 资源核验属于主回执/说明，不作为本复核独立重做的事实。安装使用已有 OS 的 PG/Redis、模型等前置条件，不是全新操作系统配置，也不证明模型下载或供应商调用。

失败历史已只读核对：首次离线使用临时缓存，日志因 attrs 26.1.0 缺缓存失败；第二次默认缓存因 onnxruntime 1.31.1 缺缓存失败。后续成功日志显示联网下载公开 Python 包，最终回执标记未下载模型权重；不能描述为全程离线安装。本人未执行安装、初始化或额外测试。

```
e34aa04f40b2de5e1906fbb03d45a91e66cf9a38bf60447dcf180f267ef2ad62  evals/local-delivery-current-v1/main-clean-install-final.json
f6d8eb6652f7c3723766b1f267c1eeb8a48dbf47ef05ac2edc389266abf38c8a  evals/local-delivery-current-v1/main-clean-locked-install.log
7c683a8288ca738ad461674dc688b4c0d22dab4830a987c7d34b86f2110d13a2  evals/local-delivery-current-v1/main-clean-wheel-install.log
464863ee696ca862f6ae2bfee9728ebbd84463597825442efc62838d945b00fb  evals/local-delivery-current-v1/main-clean-import.log
67785405ba2462b241c559718cbfff4ec32081678f4296977667f8c91b1b30da  evals/local-delivery-current-v1/main-clean-init.log
ba052417b3d8d14c91997fa3289487a8e565f3fd4c775af8707166c1565a0c26  evals/local-delivery-current-v1/main-clean-install.json
a59b9a7b0963ae1c158735ead97b99741a58db12c9273454882a34fc12b1301c  evals/local-delivery-current-v1/main-clean-install-2.log
ba1a5be27371d55a6064805cb4630b7dec412beb6de0671bcfc2ca7d6efebe0f  evals/local-delivery-current-v1/main-clean-default-cache.log
5df7c5d429aab3b00a091b68b712787e2493e23a184e7d6a08d6f3c67d2be0be  /private/tmp/vka-dev024-clean-install/requirements.txt
```

本补充完成后复核报告停写；最终意见及前述独立验证范围不变。
