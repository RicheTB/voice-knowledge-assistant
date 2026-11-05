# DEV-028 离线 CLI 测试作者回执

范围：仅新增 `tests/test_trial_launcher.py` 和本回执；依据 DEV-028 冻结的 `main` / `preflight` 契约。主实现负责 `scripts/try_mvp.py`。测试包含 10 个参数展开用例：空仓库 preflight 结构与失败、检查模式成功、JSON 成功与失败、默认启动缺条件、成功时固定 execv 参数、相对路径/JSON 模式冲突/fixture 参数拒绝、`main(None)` 读取 `sys.argv`。preflight 的 CLI 结果和 execv 使用 stub；空仓库调用真实 preflight 并指向不存在的 PG 工具目录。进程与网络操作由测试拦截，未验证真实服务、数据库或浏览器；未运行旧测试或全回归。

环境：仓库 `.venv/bin/python`，Python 3.11.16。工作目录为仓库根目录。

首次测试命令：

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_trial_launcher.py --basetemp=/private/tmp/dev028-author-pytest
```

结果：退出 1，`1 failed, 9 passed in 0.08s`。失败在 `test_empty_repository_preflight_is_structured_and_not_ready`：测试的 `subprocess.Popen` 守卫拦截了主实现尝试进行的 `postgres --version` 只读探测，抛出 `Failed: unexpected process or network operation`；没有实际创建进程。这是测试隔离遗漏，不是启动器契约失败。随后将测试中的 `PG_BIN` 指向临时空目录，保留全局进程守卫。首次运行时的测试文件 hash 未采集。

另外，`python3 -m py_compile tests/test_trial_launcher.py` 首次语法检查退出 1：系统 Python 3.9 试图创建 `/Users/zyb/Library/Caches/com.apple.python/Users`，被权限拒绝；随后用 `python3 -c 'import ast,pathlib; ast.parse(pathlib.Path("tests/test_trial_launcher.py").read_text()); print("syntax OK")'` 成功做无写入语法解析。主脚本出现之前 `ls -l scripts/try_mvp.py` 返回不存在，随后主实现落盘。

最终命令：

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_trial_launcher.py --basetemp=/private/tmp/dev028-author-pytest-final
```

结果：退出 0，`10 passed in 0.04s`。测试运行时文件 SHA-256（随后由 `shasum -a 256 tests/test_trial_launcher.py scripts/try_mvp.py` 获取）：

- `tests/test_trial_launcher.py`: `77cbfda17c6602a703f947ec7ec3f0dcbf76d6df21f44446748a8b5a7a56b465`
- `scripts/try_mvp.py`: `1c42da2627632b6b04abe97ed6c0b62a5306eb21de3dca3ca9350bfe068ff1e2`

这是作者离线测试证据，不是独立复核或真实服务验收。主实现可能在本回执后继续变化，需以集成时文件 hash 和复测结果为准。
