# DEV-029 纯策略作者验证记录

冻结口径：仅已发布源版本 0.22.0–0.26.0 的五个明确版本；目标为更高的 0.x 正式三段版本。资源映射严格校验包根、相对 POSIX 路径、扩展名和 SHA-256；非空 SQL 子集必须一致，Python 资源允许增删及修改。允许变化使用 artifact 键名和 `python_resources`，按字典序返回。资源与环境均为合成输入；本记录不是独立验收，也不是实际 PG 或 wheel 升级验证。

离线命令（仓库根目录，本仓库 `.venv`）：

- `.venv/bin/python -m pytest -q tests/test_upgrade_policy.py`：首次 58 passed in 0.09s；格式调整后最终 58 passed in 0.07s。
- `.venv/bin/ruff check packages/core/vka_core/upgrade_policy.py tests/test_upgrade_policy.py`：首次失败，I001 1 项、E501 3 项；运行 `ruff check --fix` 自动修复 I001 后仍有 E501 3 项，随后对两个指定文件运行 `.venv/bin/ruff format packages/core/vka_core/upgrade_policy.py tests/test_upgrade_policy.py`，最终重新执行 check，All checks passed。
- `shasum -a 256 packages/core/vka_core/upgrade_policy.py tests/test_upgrade_policy.py`：
  - `1a517b00e03abd20d14dc2187f955fe92f7936a94a6a46961ef4781f2b37bdb6` `packages/core/vka_core/upgrade_policy.py`
  - `6353933f372f4d2770fbf19929c2673232a192b6e4fa43576ad53d2948025322` `tests/test_upgrade_policy.py`

拒绝用例覆盖版本、哈希结构与 bool 字节数、未知键、Web 路径/限额、安装包增删及版本、不可变 artifact、非法资源路径/摘要及 SQL 增删改。正常和异常信号的真实 PG 行为不在本次作者验证范围。
