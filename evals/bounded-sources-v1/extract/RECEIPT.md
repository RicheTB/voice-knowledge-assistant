# DEV014-A 实现回执（写集冻结）

仓库：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。分支：`task/DEV-014-bounded-sources`。开工/结束HEAD：`6c32ff60c874444d841ec367a474d2c1e430dbf1`，等于授权基线。日期2026-11-05。当前作者：本DEV014-A Codex编码上下文（平台未向本上下文提供可核验的子调用ID/模型参数，不编造；由主登记）。状态：实现与作者测试完成，以下5个源码/测试文件停止写入，交主独立复核/集成；不宣称DEV014总票验收。

已读仓库AGENTS v0.3.0、README、CONTRIBUTING v0.5.0、ARCHITECTURE v0.14.1、docs/tasks/DEV-014.md A冻结契约，以及现有text_import/测试隔离惯例。主后续消息固定CLI协议/父验证，已对齐。Git、BM、依赖、共享规范均由主维护，本作者未安装包、未改任务票/依赖/旧模块、未commit/stage。

## 实际写集和最终SHA256

|文件（仓库相对）|bytes|SHA256|
|---|---:|---|
| `packages/core/vka_core/source_extract.py` | 9498 | `8e8e43ff1e1b2200ad6dcb4f20d80728c1445d47bf895d3d157d7e8589a9bd43` |
| `packages/core/vka_core/source_parser.py` | 2982 | `73e514008d7b75dc23f251ec23484367ffdd3a6e55c80ee77496c6e0ea325752` |
| `tests/test_source_extract.py` | 11282 | `82057669f1992f0ef22f92dd4da77b8e8e95bcd5722bafe864d7914b431ddf9d` |
| `tests/test_source_parser.py` | 10265 | `5286eaf22d1d583de02e9984b7ceb2a253557fdd97e8343f86344338bd4f657f` |
| `tests/helpers/dev014_pdf.py` | 6066 | `e34f21c7e917427f98d284b7d30738fb6fd1211ae9ad55c724475319aa686cb0` |

`tests/helpers/`先创建、未创建`tests/__init__.py`或`tests/helpers/__init__.py`，既有pytest导入方式未改。全部资料在内存/自建测试临时目录合成，无真实外网、供应商或个人文件。

## 具体行为与主接线约定

- `extract_source(raw:bytes, media_type:str)`只接受票中四个精确枚举；输入最多20971520字节，严格UTF8（文本支持初始BOM），输出正文NFC/LF、UTF8最多65536字节。NUL、surrogate、除tab/LF外的Cc控制字符拒绝；正文不截断。所有失败只通过SourceExtractionError静态code暴露。超输入/正文限额为content_limit；无效UTF8/type/header为invalid_source；损坏PDF为parse_failed。
- 返回精确`text,title,page_count,media_type,parser_version`。非PDF page_count=null，PDF有文本时1..200；缺失标题为空字符串，标题NFC且折叠空白后最多200字符（仅展示标题裁剪）。版本`vka-source-v1/pypdf-6.21.4`（非空ASCII<128字符）。
- HTML使用HTMLParser：移除script/style/noscript/template/head非title/iframe/object/svg内容，提取title、实体/块换行/表格tab；保留正文内空白，去外缘HTML空白。对畸形标签保守处理；未闭合title遵循当前标准库RCDATA语义，不把其中字面`<body>`强行当正文。HTML不是浏览器CSS渲染器，输出仍是不可信纯文本。
- PDF使用主锁定且已安装的pypdf6.21.4，BytesIO与strict=True；拒绝加密（包括空口令）、超过200页，无实际文本时no_text。每页正文为`--- Page N ---`+LF+页文本，页间两个LF，空白页仍保留位置；分隔符计入64KiB，全部空白页不会因分隔符产生虚假成功。严格PDF header需从`%PDF-`起始。目录OpenAction/AA/AF、Names JavaScript/EmbeddedFiles、页面AA/AF、附件注释/活动注释动作/动作链拒绝为invalid_source；普通URI/GoTo注释仅忽略，不访问链接/附件。
- CLI调用：`[sys.executable,'-I','-m','vka_core.source_parser','--media-type',media]`。stdin读取最多20971521字节后判定超限；stdout成功精确A dict，失败`{"error":{"code":"静态码"}}`，JSON单行ASCII编码；错误固定exit2，成功exit0。stderr失败仅同一静态码+LF，成功为空；未知参数与错误媒体枚举返回invalid_source，不输出usage/参数值。父必须继续验证形状/值，不能单凭exitcode判断成功。
- 主入口解析前清空继承环境，无.env/settings/密钥/浏览器读取。父仍必须以最小env启动并用-I隔离Python启动路径（进程启动前继承行为不属于CLI能够追溯消除的范围）。第三方stdout/stderr采用无缓存discard sink，warnings抑制，异常文案不向协议泄漏。
- CLI RLIMIT_CPU软60秒/硬61秒，保留更严格的继承限制，SIGXCPU映射parse_failed。macOS26.1 arm64实际测试生效；CPU仅限制CPU时间，不能限制等待/墙钟或内存，不是沙箱。未设置RLIMIT_AS/FSIZE，未将AS声称为RSS硬限。主source_supervisor负责60秒墙钟、512MiB采样RSS、stop/lease/取消、stdout文件512KiB上限及清理；本作者未改监督器。

## 实际命令与结果

环境：macOS26.1 arm64，Python3.11.16，pypdf6.21.4；使用既有`.venv/bin/*`，未运行uv sync/pip install，不联网。

1. `git status --short; git branch --show-current; git rev-parse HEAD`：核实授权分支/基线与主已有依赖/任务票修改。
2. `.venv/bin/python -c 'import sys; print(sys.version); import pypdf; print(pypdf.__version__)'`：3.11.16 / 6.21.4已可用。
3. `.venv/bin/python -m pytest tests/test_source_extract.py tests/test_source_parser.py -q` 首次：collection ERROR，测试代码多一个右括号；已修复，无测试被声称通过。该次原始输出在当前对话工具记录，摘要保留于本回执。
4. 修复括号后同命令（重定向`test-initial.log`）：154 passed / 2 failed / 3 warnings。失败为未闭合title的测试预期与HTMLParser RCDATA语义不符、非法数字实体被标准库丢弃；修正用例并增加真实非法输出控制校验。warnings为fixture使用废弃add_js与故意模拟library warning；helper改用add_open_action，CLI明确抑制第三方warnings。
5. 首次ruff check：2处E501；format --check：3文件需格式化。仅格式化允许写集后已消除。
6. 修复后相同targeted命令（`test-targeted.log`）：157 passed in 2.96s。此后为未覆盖的实际图像无文本PDF、注释动作与实际CPU信号新增测试并做最终回归。
7. **最终** `.venv/bin/python -m pytest tests/test_source_extract.py tests/test_source_parser.py tests/test_text_import.py tests/test_worker.py -q > /private/tmp/vka-dev014-extract/test-final.log 2>&1`：**214 passed in 6.77s**，exit0，无skip/失败/warning。新A测试166项+既有TXT/Worker回归48项；不是全仓回归。
8. `.venv/bin/python -m pytest tests/test_source_extract.py tests/test_source_parser.py --collect-only -q > /private/tmp/vka-dev014-extract/collection-final.log`：166 tests collected in 0.13s；仅核对收集，不另算执行通过数。
9. `.venv/bin/ruff check packages/core/vka_core/source_extract.py packages/core/vka_core/source_parser.py tests/test_source_extract.py tests/test_source_parser.py tests/helpers/dev014_pdf.py`：All checks passed，exit0（lint-final.log）。
10. `.venv/bin/ruff format --check packages/core/vka_core/source_extract.py packages/core/vka_core/source_parser.py tests/test_source_extract.py tests/test_source_parser.py tests/helpers/dev014_pdf.py`：5 files already formatted，exit0（format-final.log）。
11. `git diff --check`：exit0。新文件未跟踪，该命令本身不检查新文件，已有ruff验证所有新增文件。

关键覆盖：非法输入/枚举/UTF8/控制字符、BOM/NFC扩缩/中文/emoji、HTML隐藏脚本/实体/畸形标签/展示标题、输入和正文精确字节上界、加密/空口令、真实图像无文本/空PDF、真实中文ToUnicode CMap PDF、200/201页、跨页总正文/压缩与未压缩正文上界、附件和脚本/注释拒绝、静态错误七码、异常MemoryError/RecursionError/OSError文案消除、实际-I CLI/0600普通文件协议/超输入/最大JSON转义容量、stdin明确有界、无配置读取、CPU继承约束与实际SIGXCPU静态JSON。CPU实际用例只在一次性子进程将上限降为1秒，pytest主进程CPU限制不变。

## 未覆盖与交接

- 未实施独立复核，不自行验收本实现；主后续签收。
- 未测试父监督器的真实RSS/60秒墙钟/独立watchdog/lease/stop/杀死清理/输出文件超限；由主实现和验收，CPU测试不能替代它们。
- 未跑全仓、PG/Redis/向量模型、HTTP/浏览器/URL抓取到索引引用闭环，不声称端到端完成。
- 无OCR、真实公开/个人PDF、真实网络/供应商、PDF视觉渲染、完整PDF恶意语料/fuzz/压缩炸弹或极端对象图验证。合成中文PDF用ToUnicode映射测试真实解析，不含字体嵌入，不作为视觉渲染验收。
- strict PDF与活动功能检测会保守拒绝部分可阅读的复杂PDF，静态失败而非截断成功。HTMLParser不会按CSS渲染可见性，不执行页面脚本。pypdf不作为安全沙箱。
- 未发现需要修改冻结接口的实质契约矛盾。其他主/分片文件的并行变化仅观察，不归本作者、不回退。

最终工作区状态（用于区分并行修改，不是本作者写集）：

```text
 M pyproject.toml
 M uv.lock
?? docs/tasks/DEV-014.md
?? packages/core/vka_core/source_extract.py
?? packages/core/vka_core/source_fetch.py
?? packages/core/vka_core/source_parser.py
?? packages/core/vka_core/source_supervisor.py
?? tests/helpers/
?? tests/test_source_extract.py
?? tests/test_source_fetch.py
?? tests/test_source_parser.py
```

本回执与日志位于授权临时目录；五个代码文件已冻结，主可按SHA256核对再复核/接管。
