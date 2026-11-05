# DEV-028 独立初审与 Fix1 回执（保留原始发现）

基线由派发方给定：`22bb9794f4daaee0b28cfcb60159804e0994c60d`，分支 `task/DEV-028-trial-launcher`。未调用 Git 验证或修改。复核上下文实际继承 gpt-6-astra high，由主登记，不自建子 Agent。已读取 AGENTS 0.3、CONTRIBUTING 0.6、DEV-028、README、ARCHITECTURE 及相关实现。

仅写本目录 `reviewer-*`。未写实现、共享文档、Git 或 BM；未运行 PG/initdb、浏览器、网络、新安装或任何信号。未重试、改名或委派 DEV015 被拒探针。只运行本票 21 项和新独立离线探针。所有构造文件位于 `reviewer-work`，均为合成内容；不读取真实 .env/供应商配置。

初审启动器 SHA-256：`86a6f6425194a4409f2d88576e0fd0d4b62aa6d8461dfc09bec5295a6f788436`。完整源码标识见 `reviewer-source-initial.json`；原有 21 项首次 `21 passed in 0.05s`，见 `reviewer-ticket21-initial.txt`。

## 原始有效反例

| ID | 严重度 | 触发、后果与修复方向 | 初审源码位置 |
|---|---|---|---|
| R1 | P2 | 存在的 `/app/main.js`、`/app/assets/main.min.js`、`/app/assets/nested/main.js` 均被 web_ready 接受，但 API `_ASSET` 白名单拒绝。应按真实服务路由核验，不能仅核对本地存在。 | scripts/try_mvp.py:55–64 |
| R2 | P2 | 引用内部软链接、HTML 使用 `<body class='app'>`、513 个文件三种构建均预检通过，但既有 prepare_web 确定拒绝。chat_fixture 在 initdb/PG 启动后才调用 prepare_web，错误未在预检阶段发现。应对齐已知静态限制。 | scripts/try_mvp.py:38–64；scripts/trial_support.py:83–95；scripts/chat_fixture.py:159 |
| R3 | P2 | 引用自循环软链接，在 Python 3.11 产生未捕获 RuntimeError，main 的 --check --json 失去结构化结果并暴露原异常路径。应返回静态失败。 | scripts/try_mvp.py:61,65 |
| R4 | P3 | 合法 TOML 但错误类型的 lock 行 `name=123` 导致 AttributeError，dependencies_ready 未按失败契约返回 False。应验证类型或静态捕获。 | scripts/try_mvp.py:77–91 |

`reviewer-probes.py` 初次结果 **8 failed, 12 passed in 1.23s**，完整输出见 `reviewer-probes-initial.txt`。这 8 个失败均是被测实现不符合预期，不是测试守卫误拦。没有修改原反例让它们迁就实现。

其余 12 个独立通过项覆盖：完整真实 preflight 配 PG 只读命令 stub、禁止进程/网络/信号及应用配置导入/文件写入、直接依赖不扩大到 dev/embedding、异仓库包拒绝、持久/fixture/缩写参数拒绝、exec OSError 静态输出，以及两个真实 `/bin/sh` 到打印 stub 的中文/空格/字面特殊字符/空参数/缺解释器探针。shell 探针没有执行 Python 启动器或 fixture。prepare_web 反例只 AST 提取原纯函数执行，未导入或启动应用；路由反例读取既有 `_ASSET` AST 作判据。

作者 Godel 首次 `1 failed,9 passed` 属其 Popen 守卫误拦只读 PG version，已由作者修正并记录在 `author-receipt.md`；不是本复核发生的错误。初始读取也有无害文件不存在回执：上级 AGENTS 与 requirements.lock 不存在，随后按真实 pyproject.toml/uv.lock 读取；未安装或修改环境。

## Fix1 原反例复验

主修改启动器与本票 preflight 的有效 HTML fixture 后，独立运行本票 21 项加原 20 个探针：**41 passed in 1.20s**，见 `reviewer-fix1-retest.txt`。源码测试前后 hash 相同，详见 `reviewer-source-fix1.json`。原 R1–R4 的具体反例均已关闭。该轮没有修改 `reviewer-probes.py`。

新增 R5（P2，R1 同一资源映射问题的遗漏）：合法 HTML 包含 `<base href="/">` 与相对 `assets/main.js` 时，Fix1 仍返回 True；从 `/app/` 打开的页面将请求 `/assets/main.js`，既有 API 不提供该资源。`reviewer-base-probe.py` 使用纯 URL 运算与本地文件复现，初次 **1 failed in 0.03s**，见 `reviewer-base-initial.txt`。建议拒绝 href-bearing base 或正确处理其解析规则；截至此初审记录，尚未复验该项修复。

## 主证据只读核对与范围

`reviewer-main-evidence.json` 保存所读主回执及其 hash。当前 dist 的 3 个文件 hash 与主 `main-build-final.json` 和 DEV026 `frontend-build-fix1` 最终归档完全一致；主正常启动获取的 JS hash 同样吻合。

主 `main-normal-launch.json` 记录：`.command` 正常启动，HTML/JS/鉴权 topics HTTP200，模拟 banner 存在，status 的 calls/spent/reserved 为 0、worker_failed 为 false，stdin stop 退出 0，自有根消失。**这些是主实际执行的 Fix1 前正常启动证据，本复核只读核对，并未独立重启或请求服务。** Exec 参数与既有生命周期实现没有因预检修复改变，因此未重复 PG。

主 `main-package.json` 记录版本 0.26、70 个外部依赖与直接依赖不变、wheel 构建通过；正常启动是版本标记更改前的 0.25，已安装项目元数据仍 0.22，未重新安装。本启动器属于仓库脚本，不是 wheel 入口；直接依赖锁校验不以根发行包版本作为健康证明。

`--check ready` 只证明当前静态准备条件，不证明 PG 可启动、扩展可实际加载、业务服务健康、浏览器流程或语义质量。首次试用说明现已明确这一点，并保留 M1–M9 待用户填写、正式持久交付、真实质量、权威尾账、跨版本升级与最终用户验收边界。任何最终通过仅限 DEV028 本票发布范围。
