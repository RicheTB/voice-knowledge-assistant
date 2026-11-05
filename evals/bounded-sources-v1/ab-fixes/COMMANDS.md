# 实际命令与环境调整

本目录为返工证据目录。Python/pytest/Ruff 全部使用已有项目 `.venv`；没有 Git/BM/安装依赖命令。所有代码写入限用户列出的五文件，其他写入只在本目录。初始只读 `rg`、`cat`、`sed`、`ls` 用于读取 AGENTS/任务/作者回执/报告及相关源码；未读取个人资料。

以下命令均已实际执行。仓库根目录为 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`，证据目录为 `/private/tmp/vka-dev014-ab-fixes`。`require_escalated` 两轮只为自建 loopback listener，自动审批获准；不存在自动审批拒绝遗留。

## 原探针与 runner 的副本

通过一次 `.venv/bin/python -B - <<'PY'` 内联脚本：

- 将五文件和未改动的 source_parser/其测试只读快照写入 `baseline/`，保存原 SHA/字节数至 `baseline-manifest.json`。
- 将 `/private/tmp/vka-dev014-review-ab/probes.py` 与 `run_existing.py` 复制到本目录，仅替换唯一的 ROOT 字面量。原文件没有写入。`tls.cnf` 原样复制。
- `probes.py` 的用例、85项选择、fixture、断言和预期均未改；`verification.json`、`verify_frozen.py` 核对原 SHA及唯一ROOT替换。

## 修复前

在仓库根运行：

```sh
.venv/bin/python -B /private/tmp/vka-dev014-ab-fixes/run_existing.py > /private/tmp/vka-dev014-ab-fixes/existing-before.log 2>&1
```

exit0，414 passed in 4.24s。

在证据目录运行：

```sh
/usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -config /private/tmp/vka-dev014-ab-fixes/tls.cnf -days 1 -keyout /private/tmp/vka-dev014-ab-fixes/fixture.key -out /private/tmp/vka-dev014-ab-fixes/fixture.crt > /private/tmp/vka-dev014-ab-fixes/cert.log 2>&1
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B /private/tmp/vka-dev014-ab-fixes/probes.py > /private/tmp/vka-dev014-ab-fixes/probes-before-sandbox.log 2>&1
```

证书exit0；探针exit1，沙箱监听被拒绝，85项/36通过/49失败，不把不能执行的TLS结果当实现缺陷。`cp results.json results-before-sandbox.json` 保存结果。

同目录获准本机监听后运行：

```sh
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B probes.py > probes-before.log 2>&1
```

exit1，85项/72通过/13失败；`cp results.json results-before.json` 保存结果。13项精确对应 Jason 四项P2。

## 编辑及作者回归

只对允许的五个代码/测试文件使用 apply_patch。仓库根实际运行：

```sh
.venv/bin/ruff format --no-cache packages/core/vka_core/source_fetch.py packages/core/vka_core/source_extract.py tests/test_source_fetch.py tests/test_source_extract.py tests/helpers/dev014_pdf.py > /private/tmp/vka-dev014-ab-fixes/format-write.log 2>&1
.venv/bin/python -B /private/tmp/vka-dev014-ab-fixes/run_existing.py > /private/tmp/vka-dev014-ab-fixes/existing-after-first.log 2>&1
.venv/bin/ruff check --no-cache packages/core/vka_core/source_fetch.py packages/core/vka_core/source_extract.py tests/test_source_fetch.py tests/test_source_extract.py tests/helpers/dev014_pdf.py > /private/tmp/vka-dev014-ab-fixes/lint-first.log 2>&1
```

format exit0，4格式化/1不变；lint exit0。测试exit1：538 setup errors，没有实际执行测试。原runner复用 `existing-tmp` 时，审计钩子按cwd解析pytest清理的dir_fd相对路径，误报越界。未放宽审计或改测试。

通过另一次内联Python脚本把本目录的 `run_existing.py` 生成 `run_regression.py`：仅把 basetemp 改为 `existing-tmp-<pid>`、pytest log 改为 `pytest-existing-<pid>.log`，避免清理旧目录。保留旧runner、错误日志和残留自建临时目录。原review目录runner不变，测试断言不变。

```sh
.venv/bin/python -B /private/tmp/vka-dev014-ab-fixes/run_regression.py > /private/tmp/vka-dev014-ab-fixes/existing-after-second.log 2>&1
```

exit0，538 passed in 7.64s，0失败/0跳过；原414+新增124。原test函数/类/decorator AST与baseline逐个相同，见 `verification.json`。

在证据目录获准本机监听后运行：

```sh
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B /private/tmp/vka-dev014-ab-fixes/probes.py > /private/tmp/vka-dev014-ab-fixes/probes-after-first.log 2>&1
cp results.json results-after-first.json
```

exit0，85/85通过；与修复前运行完全同一副本。审计钩子仍拒绝真实DNS与非127.0.0.1连接。

## 限定静态检查与冻结

仓库根实际运行：

```sh
.venv/bin/ruff check --no-cache packages/core/vka_core/source_fetch.py packages/core/vka_core/source_extract.py tests/test_source_fetch.py tests/test_source_extract.py tests/helpers/dev014_pdf.py > /private/tmp/vka-dev014-ab-fixes/lint-final.log 2>&1
.venv/bin/ruff format --no-cache --check packages/core/vka_core/source_fetch.py packages/core/vka_core/source_extract.py tests/test_source_fetch.py tests/test_source_extract.py tests/helpers/dev014_pdf.py > /private/tmp/vka-dev014-ab-fixes/format-final.log 2>&1
```

均exit0。随后内联 `.venv/bin/python -B - <<'PY'` 核对：五文件公共入口签名不变、原测试/fixture定义AST不变、未写source_parser及其测试、原review probe/runner哈希不变；保存 `verification.json`、`frozen-hashes.json`、`changes.patch`、`environment.json` 和五文件 `frozen/` 快照。上述检查不是独立复核/验收。

```sh
.venv/bin/python -B /private/tmp/vka-dev014-ab-fixes/verify_frozen.py > /private/tmp/vka-dev014-ab-fixes/hash-check-final.log 2>&1
```

此命令只读七个仓库文件与原review脚本并断言冻结hash，执行结果见日志。
