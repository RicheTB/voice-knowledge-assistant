# DEV-028 独立复核最终签收

**结论：当前冻结源码在 DEV028 模拟试用启动器发布范围内通过独立复核，无未关闭的本票阻断项。** R1–R5 的有效反例均已由主修复，原反例未改写，最终 **42 passed in 1.48s**。这不是完整 MVP、真实模型质量、持久工作区或异常恢复的验收结论。

复核者：Zeno，派发记录 `01a1ad50-18a8-79a1-b0f1-8ab00097115a`，实际继承 gpt-6-astra high，由主记录。用户提供基线 `22bb9794f4daaee0b28cfcb60159804e0994c60d`、分支 `task/DEV-028-trial-launcher`；未调用 Git。时间：2026-11-06 Asia/Shanghai。

## 发现、修复与证据

| 阶段 | 独立结果 | 保留证据 |
|---|---|---|
| 冻结初审，本票原测试 | 21 passed | reviewer-ticket21-initial.txt；reviewer-source-initial.json |
| 新独立探针初次 | 8 failed / 12 passed：不可服务资源误放行、prepare_web 约束未前置、链接环异常泄露、畸形 lock 类型异常 | reviewer-probes-initial.txt；reviewer-probes.py；reviewer-initial.md |
| Fix1 原反例复验 | 41 passed；R1–R4 已关闭 | reviewer-fix1-retest.txt；reviewer-source-fix1.json |
| 追加资源解析反例 R5 | 1 failed：base href 改写相对资源挂载路径，预检未识别 | reviewer-base-initial.txt；reviewer-base-probe.py |
| R5 修复后的最终集合 | 42 passed；R1–R5 全部关闭；测试前后源码 hash 一致 | reviewer-final-tests.txt；reviewer-source-final.json |

最终运行只包含 `tests/test_trial_preflight.py`、`tests/test_trial_launcher.py`、`reviewer-probes.py`、`reviewer-base-probe.py`。原 20 个独立探针 hash 保持不变；base 原反例亦未修改。完整命令、环境变量与退出码见测试日志。未广泛重跑旧测试，未将失败改为 xfail 或删除反例。

资源检查现在与 API 的 assets JS/CSS 白名单和 trial 构建复制约束一致；带 href 的 base 被拒绝。已知模板、文件数/大小、软链接及静态异常反例关闭。预检只用标准库读取项目/lock、包元数据、包位置和构建；PG 检查仅具有既定版本/共享目录读取调用。独立完整 preflight 探针使用这两个命令的 stub，守卫禁止真实进程、网络、信号、应用配置导入及文件写入。

成功启动只用同一 Python `-I scripts/chat_fixture.py --trial --web-dist ABS` 替换进程；检查失败与 --check 均不 exec。不开放持久模式、其他 fixture 模式或参数缩写。静态 exec 错误不包含异常文本。真实 `/bin/sh` 到打印 stub 的测试验证中文/空格目录、字面特殊字符、空参数和缺解释器错误；没有执行服务入口。

## 冻结标识

| 文件 | SHA-256 |
|---|---|
| scripts/try_mvp.py | `32e98ec22cbe08f74667480c031e0b6cd5e2f5544d425d9a425b4fb8558ed9d7` |
| 启动模拟试用.command | `be70e09c7f90c6c0e5dbc7b91e024401e077ef95cc0d3af059c5b00733254cc7` |
| tests/test_trial_preflight.py | `655204ca5e7683b9ecf49c2a39ca0944ad3f3f665e7c680bc70a695cc1f26d97` |
| tests/test_trial_launcher.py | `f95a3e807ab13dd35114ec5f05999901e04086af9725e10c0b3b99a10b228df6` |

完整测试前后清单见 `reviewer-source-final.json`，含最终 pyproject/uv.lock、API 版本标记、既有 fixture/API 路由与首次试用说明。`chat_fixture.py`、`trial_support.py`、`web_routes.py` 和 `.command` 与初审 hash 相同。最终发布若修改启动器行为，需要对改动重新复核。

## 正常启动证据的归属和限制

只读核对主的 `main-normal-launch.json`、`main-build-final.json`、`main-package.json`，原内容和 hash 留在 `reviewer-main-evidence.json`。当前 dist 的三个文件与主构建报告、DEV026 最终归档完全相同；正常启动获取的 JS hash 一致。

主实际正常入口记录 HTML/JS/鉴权 topics 均 HTTP200，模拟提示存在，status calls/spent/reserved=0、worker_failed=false，stdin stop 退出 0，自有根消失。**该真实服务执行发生在 Fix1 前、项目版本标记更新前；复核者未重复 PG/HTTP/浏览器，也未将此回执描述为最终代码完整重启。** 后续仅收紧预检与更新版本标记，exec 契约和原 fixture/生命周期未变，因此本轮不要求重复唯一 SHM 槽上的正常启动。

主提供最终实际 --check ready 的回执；本复核的动态 preflight 使用 PG stub，实际服务健康依据上述主证据单列。`ready` 不是 PG/扩展加载/业务服务健康保证，更不证明真实检索或答案质量。70 个外部依赖不变、0.26 wheel 构建通过属于主打包证据，未执行 fresh install；启动器是仓库入口，已安装根发行包元数据版本不充当直接依赖或健康证明。

FIRST-TRIAL 已提供双击/check 和 M1–M9 待用户填写的操作映射，明确临时数据删除和正式持久工作区区别。真实生成质量、权威费用/删除尾账、跨版本升级、用户最终签收及 DEV015 异常信号边界均未解除。

复核全过程仅写 `evals/trial-launcher-v1/reviewer-*`；没有改实现/共享文档/Git/BM，没有 PG/initdb/browser/network/新安装/任何信号，也没有重试、改名或委派被拒异常探针。临时合成测试目录可清除，原始失败、修复复验、源码 hash 和可复现探针均保留在 reviewer 文件中。
