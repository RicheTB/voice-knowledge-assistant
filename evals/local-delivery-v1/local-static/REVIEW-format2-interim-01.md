# DEV015 B FORMAT2 静态预审发现 01（未冻结，非最终结论）

日期：2026-11-05。仅本地文本静态审查；未执行或改写 probe、项目代码、测试，未操作进程、信号、网络或数据库。未审 pg_snapshot helper SQL。原 REVIEW.md 保留不变。用户尚未提供最终冻结 SHA，本文件只记录当前确定性遗漏，不关闭 R3/R4/R5，不签收整个 B 或真实 OS 中断。

## 当前文本身份

仓库：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。

| 文件 | SHA256 |
|---|---|
| scripts/local_mvp.py | `3de95a3c4d7b329df855cc432cccada23cdade913b911258dfed101b8baed17b` |
| pyproject.toml | `33ac0b64b833acedf64e6dee008188aa1b246f489debfcf6a40d64abdbdf1b3c` |
| uv.lock | `7a8fb2d125bb85af15b82c502c15d9279c8a67c97adb0dc446941a39ae9b4d15` |

## [P2] R5：实际安装版本清单遗漏直接运行依赖

定位：`scripts/local_mvp.py:219–235 artifact_state.installed`，关联 `:240–245`、`:694–695 serve`、`:859–860 backup`、`:968–969 restore`。

`artifact_state` 仅对硬编码的包名列表调用 `version(name)`，其中没有 `pydantic-settings`、`python-dotenv`。二者是 `pyproject.toml:12–13` 声明的直接运行依赖；`packages/core/vka_core/config.py:7–9` 在配置模块中直接导入它们。项目 Python 资源摘要只覆盖自身三个包，不包含这两个第三方发行包。

因此，保持模型/Web/launcher/helper/项目源码/pyproject/uv.lock 及已列包版本相同，仅改变这两个遗漏包的实际安装版本，`artifact_state` 返回值仍相同。相关 run / backup / restore 的 artifact map 比较不能发现该漂移。uv.lock 的字节 hash 只证明锁文件没有改变，不能证明当前安装环境符合锁文件；代码此处也未读取安装版本并与锁文件核对。

这是从字段构造与比较调用可直接确定的覆盖缺口，不是本次做过环境修改或运行复现的声明。它不会推翻新增 model manifest / Web 字节绑定的修复方向，但目前不能接受“实际运行依赖版本均已绑定”的完整表述。

建议：至少补齐全部直接运行依赖与 embedding 依赖的实际版本；若契约要求完整运行环境身份，应按运行依赖闭包记录并核对实际版本，包含 Pydantic、Starlette 等实际参与配置/HTTP 的传递依赖，避免手写清单漏项。新增函数级回归应能够证明遗漏包版本变化会改变 artifact map；本复核者不编写或执行该回归。

## 其余预审进度（不构成最终通过）

- R3 接线：`database:356–387` 将四份配置 hash、实际路径/副作用设置及默认 verify 路径的 pg_controldata system ID 检查置于 `pg(...start)` 之前。新建根的 init/restore 使用 verify=False；启动后再取得新 system ID。当前未发现原 R3 两个配置偏移反例仍可直接走到 start 的确定性路径。
- R4 接线：`serve:691–692` 在 run_dir 创建和依赖启动前调用 private(root/runs)、private(root/redis)，覆盖原报告的既存子目录别名路径；不据此声称可防御同 UID 并发替换的所有竞态。
- R5 其他接线：`artifact_state:204–217,242–245` 记录固定 manifest、Web 文件和 launcher/helper/锁文件；`restore:967–969` 在 create_root 前验证真实模型资产并比较 artifact map。helper 尚在协作落盘阶段，其缺失不作为已完成版本缺陷；最终还需按用户提供的冻结版本核对主 B 调用契约和错误传播。
- 上一份报告的 R1/R2 限定结论及未签收边界仍按旧冻结源码保留，不能自动移植为 FORMAT2 最终结论。旧 42 项日志和 stack-fourth.json 也不能替代 FORMAT2 的主执行证据。

状态：等待最终冻结 SHA 及主执行的新证据；未出具 FORMAT2 最终静态结论。
