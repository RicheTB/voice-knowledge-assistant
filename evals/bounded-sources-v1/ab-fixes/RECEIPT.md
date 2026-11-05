# DEV014 A/B 返工回执：写集冻结，待主派 Jason 复核

2026-11-05。仓库 `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。本上下文为限定返工实现者，不是独立复核者；未宣告DEV014或四项P2验收关闭。平台未提供可核验的本调用ID/模型参数，不编造，由主登记。未执行任何Git/BM/依赖操作；分支/HEAD只引用原作者回执基线，不声称本次重新查询。

已读AGENTS v0.3.0、README、CONTRIBUTING v0.5.0、ARCHITECTURE v0.14.1、DEV-014 v0.3.0、两原作者回执、Jason `REVIEW.md` 及其原探针/runner。当前用户五文件限制优先于本地规范要求的共享票/文档/BM更新；共享登记交主。未写并行监督/DB/API模块。

## 修复与回归

1. **R1 chunked尾随OWS**：`source_fetch.py` 根据已验证且规范化的TE选择自有chunk解码，不依赖Python HTTPResponse的宽松/未规范化chunked状态。尾空格/HTAB、大小写、单字节底层读取均正确返回实体hello，不把帧纳入raw。TE/CL冲突仍拒绝，公共入口/七字段不变。
2. **R2 畸形/未完整终止chunk**：严格检查纯十六进制size、扩展语法、每块后CRLF、零块、完整trailers及其最终空行。拒绝签名/0x/下划线size、非法分隔符、EOF终止trailers、非法/超长帧和改变framing/媒体语义的trailer字段。每帧行最多8192字节、trailers合计最多65536字节，超限静态fetch_failed；实体仍至多读取max_bytes+1后byte_limit，保留原巨大且截断size的fetch_failed断言。每次底层IO和缓冲帧处理均检查剩余deadline/取消；有合法extension/trailers、0字节及精确上界对照。
3. **R3 PDF字段/outline**：迭代扫描AcroForm/Fields、Kids/Parent、页面widget父字段，以及outline First/Last/Next/Prev/Parent；已见对象按图种类去重，父子/兄弟循环不递归，整个PDF共享10000次字典访问预算，无法安全检查/预算用尽静态invalid_source。拒绝AA及非URI/GoTo动作、动作链；继承父字段即使未列入Fields仍检查。保守拒绝无法由该字典检查覆盖脚本的XFA。普通URI/GoTo仍惰性保留，无任何动作执行。新增真实序列化PDF覆盖字段、孤立widget父字段、兄弟/嵌套outline、循环、坏结构与超预算，真实-I CLI仅返回静态错误JSON/exit2。
4. **R4 HTML非void隐藏标签 `/>`**：非void HTML startendtag按起始标签处理，不立刻取消隐藏状态；script/style显式进入HTMLParser raw-text模式，避免其字面结束其他隐藏容器。区分void和foreign SVG自闭合；六类隐藏标签、空格/大小写变体、raw-text嵌套及SVG/void可见对照均有正文精确断言。无页面脚本执行。

这四项都实现既有“准确原字节/有界解析/忽略隐藏正文/拒绝脚本路径”契约，没有变更规范接口或要求主接受新契约。内部复杂结构/帧限额采取票中允许的保守显式拒绝，不静默裁剪。

## 实际结果与失败记录

环境：macOS26.1 arm64、Python3.11.16、pypdf6.21.4、pytest9.2.0、OpenSSL3.5.8；已有项目venv，无安装。完整真实命令与副本调整见 [COMMANDS.md](COMMANDS.md)。

|轮次|结果|日志/结果|
|---|---|---|
|修复前原作者冻结测试|414 passed in 4.24s，exit0|existing-before.log|
|首次沙箱探针|85项/36通过/49失败，exit1；真实TLS监听受限，不能把这些环境失败判为代码缺陷|probes-before-sandbox.log、results-before-sandbox.json|
|获准loopback后修复前完整原探针副本|85项/72通过/13失败，exit1，稳定复现四项P2全部原失败|probes-before.log、results-before.json|
|修复后首次测试启动|538 setup errors，exit1，测试未执行；原runner复用目录的dir_fd清理审计误报|existing-after-first.log|
|改用新basetemp副本后作者回归|538 passed in 7.64s（原414+新增124），exit0；0失败/0跳过|existing-after-second.log|
|修复后同一完整原探针副本|85/85 passed，exit0，0失败/0跳过|probes-after-first.log、results-after-first.json|
|限定lint/format check|均exit0，All checks passed / 5 files already formatted|lint-final.log、format-final.log|

修复前13个失败为 `chunk_te_trailing_space`、`chunk_bad_data_separator`、`chunk_missing_final_blank`、`chunk_nonhex_plus`、`pdf_field_aa`、`pdf_outline_js`、`cli_pdf_field_aa` 和六个 `html_selfclose_*`；修复后全部通过。没有下调断言、调整mock成功预期或删除原用例。`verification.json`逐个AST确认原fetch测试52个函数/类、extract测试34个函数/类及原synthetic_pdf定义连同decorator和断言未变；原source_parser/其测试逐字节不变。

原 `/private/tmp/vka-dev014-review-ab/probes.py` SHA256仍为 `0a258cde319b9edece96ae7cca52d813704a27fe9566d2542664f53dbb93313a`。新 `probes.py`仅ROOT字面量换成本目录；用例/断言/预期/fixture均相同，修复前后使用相同副本。原review目录所有文件未写。runner补-B和目录内审计保留，后续独立副本仅把临时目录/pytest日志按PID分开。没有放宽文件写审计。

## 冻结写集与SHA256

仅以下五个仓库文件有本作者写入；另写本证据目录。已经停止写入。完整补丁 `changes.patch`、原快照 `baseline/`、冻结快照 `frozen/`、机器可读哈希 `frozen-hashes.json` 可供主/Jason核对。

|仓库相对文件|bytes|SHA256|
|---|---:|---|
|packages/core/vka_core/source_fetch.py|18935|82bb9e6d8cec9d3060410d6c9e1dc6638ef809b76ade9dc6089c5ef3c83cae71|
|packages/core/vka_core/source_extract.py|12731|2990a37445a8e28b6a35d913129b92cff4674f3acf2ea604d3dd32d02f57af65|
|tests/test_source_fetch.py|30120|ecafe83a423c9f7b35a041dc4c4b64cc3e2d44c48809117cd34db2225670c70b|
|tests/test_source_extract.py|16309|1b182a5d9271c4decbf713448fcc69b1a402dfb918747c1d21b17df62eb8667e|
|tests/helpers/dev014_pdf.py|9868|eb65ce80a63bfb54021a6de00ba33bfa6f2dd437eaf1e1bf62d7b189ab55b125|

未写source_parser.py（SHA `73e514008d7b75dc23f251ec23484367ffdd3a6e55c80ee77496c6e0ea325752`）及test_source_parser.py（SHA `5286eaf22d1d583de02e9984b7ceb2a253557fdd97e8343f86344338bd4f657f`）。主可运行 `verify_frozen.py` 只读复查七文件与原probe/runner，日志 `hash-check-final.log`。

## 真实边界、未覆盖与交主

作者原测试的DNS/socket/TLS wire仍为合成替身；独立原探针回放包含真实TCP loopback、真实SSLContext/证书握手、真实HTTP解析与socket IO/timeout。生产DNS验证/pin/SNI未放宽；fixture仅截获已验证数值IP并映射至自建127.0.0.1服务，审计禁止真实DNS/非fixture connect。证书仅本fixture信任，不安装系统信任。全部PDF/正文/环境值合成，无真实外网、供应商或个人资料；未执行PDF动作、JavaScript或网页脚本。

未覆盖：并行父监督器/硬墙钟/RSS/PG持久授权与attempt/DB/API/Redis/索引溯源端到端；真实外网DNS、公有CA及IPv6握手；PDF全活动特性、恶意语料/fuzz/压缩炸弹/视觉/OCR；完整HTML5树构建/CSS可见性；长期资源压力和崩溃恢复。10000次活动字典访问预算、visited和严格framing不构成安全沙箱。同步DNS/可信回调/单次阻塞的硬监督仍由父负责。未执行全仓测试。

本次85通过为**返工实现者回放独立原探针**，不能称Jason已复核。交主：先核对冻结SHA与补丁，再重新派Jason只读复核四项与新增边界，之后由主决定集成/验收；共享DEV014任务票、参与登记、文档与BM留主处理。本作者不自行签收或关闭DEV014。
