# DEV014 A/B 独立安全与行为复核

日期：2026-11-05。结论：**本次冻结 A/B 不予无条件签收；发现 4 个 P2 可复现缺陷。** 这是对两个作者冻结写集的独立复核，不是作者自验，也不是 DEV014 整票完成声明。未发现本次已测路径中的 SSRF、TLS 校验绕过、秘密输出或正文大小上限绕过；此有界结论不覆盖未测路径。

仓库：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`。分支 `task/DEV-014-bounded-sources`，HEAD `6c32ff60c874444d841ec367a474d2c1e430dbf1`，开始和结束核对一致。复核者为本独立 Codex 上下文；平台未向本上下文提供可核验的调用 ID/模型参数，不编造。

## 范围与只读约束

已读根目录 AGENTS v0.3.0、README、CONTRIBUTING v0.5.0、ARCHITECTURE v0.14.1、DEV-014 v0.2.0，以及 `/private/tmp/vka-dev014-extract/RECEIPT.md`、`/private/tmp/vka-dev014-fetch/RECEIPT.md`。复核范围严格取两回执列出的 **7 文件：3 实现 + 3 测试 + 1 helper**，均已阅读、核对 SHA。

所有新增/修改仅在 `/private/tmp/vka-dev014-review-ab/`。没有改源、依赖、Git 状态/引用/配置、BM、共享文档；没有读取 source_supervisor 或持久队列实现。所有正文、URL、PDF、证书均合成，未访问真实网络/供应商或个人资料文件。运行时只使用已安装解释器/依赖和系统 CA 信任。既有测试在临时目录运行、禁 pytest 缓存；复核 runner 的审计钩子拒绝目录外写入，并给作者测试启动的 Python 子进程追加 `-B`，避免 `-I` 忽略环境变量而产生仓库字节码。未修改作者测试断言或源码。

中途问题已在本聊天 commentary 简报并保存 [BRIEF.md](/private/tmp/vka-dev014-review-ab/BRIEF.md)。尝试用 `send_message_to_thread` 发给主 session 时，工具明确不允许发送到 native ancestor；本环境没有 native collaboration messaging 工具。因此未声称简报消息已送达主聊天，最终由本回执交接。

## 发现

### R1 — P2：合法的 chunked 尾随空格导致原文混入传输帧

定位：[source_fetch.py:294](/Users/zyb/Desktop/mcp/voice-knowledge-assistant/packages/core/vka_core/source_fetch.py:294)，关键行 294–305；关联 `_header` 的第 274 行。

自建真实 TLS 服务返回：

```text
HTTP/1.1 200 OK\r\n
Content-Type: text/plain\r\n
Connection: close\r\n
Transfer-Encoding: chunked \r\n
\r\n
5\r\nhello\r\n0\r\n\r\n
```

`fetch_source(max_bytes=100)` 返回成功，`raw=b'5\r\nhello\r\n0\r\n\r\n'`、length=15，而应返回解块后的 `b'hello'`、length=5。无尾随空格的对照响应正确返回 hello。

原因：封装 `_header` 会 `.strip()`，所以检查认可 chunked；当前安装的 Python 3.11.16 `http.client.HTTPResponse.begin`（stdlib 第 366–371 行）对原值只 `.lower()` 比较，故 `response.chunked=False`。之后直接 `response.read1` 读到 EOF，把传输编码作为资料正文返回。该数据可能继续被纯文本/HTML 提取并入库，原文 hash/引用正文随之错误；没有证明跨请求走私或私网访问。

独立证据：`results-final.json` 的 `chunk_te_trailing_space`，有真实 SNI、请求及数值 pin 事件；`chunk_valid` 对照通过。

修复方向：在开始读取实体前让已经验证的 framing 与实际 decoder 状态保持一致，或在不支持的状态明确静态拒绝；不能在不解码时返回成功。新增 OWS 边界回归。

### R2 — P2：畸形/不完整 chunk framing 被静默接受为成功正文

定位：[source_fetch.py:305](/Users/zyb/Desktop/mcp/voice-knowledge-assistant/packages/core/vka_core/source_fetch.py:305)，关键行 303–317。

使用正常 `Transfer-Encoding: chunked`，以下 **实际 TLS 传输** 均返回成功 raw=hello：

|探针|实体 wire|问题|
|---|---|---|
|`chunk_bad_data_separator`|`5\r\nhelloXX0\r\n\r\n`|块后应为 CRLF，却无条件丢掉 `XX`|
|`chunk_missing_final_blank`|`5\r\nhello\r\n0\r\n` 然后关闭|没有终止 trailer section 的空行，仍报告完成|
|`chunk_nonhex_plus`|`+5\r\nhello\r\n0\r\n\r\n`|非 1*HEXDIG 的带符号 size 被接受|

根因是将 stdlib 的宽松行为当作严格 framing 验证：`_get_chunk_left` 第 595 行丢弃任意两字节；`_read_and_discard_trailer` 第 570–573 行接受 EOF；`_read_next_chunk_size` 使用 `int(...,16)` 接受加号。模块只检查返回正文长度，没有建立合法 chunk 完成状态。

影响是损坏响应被标成成功资料，且部分 wire 字节被无声丢弃。不声称绕过 20MiB、执行内容或发生 request smuggling。正常 chunk、短 chunk payload、CL 截断/超报/少报、重复 CL、TE+CL 冲突、gzip 和超限 chunk 的控制测试均按预期通过。

修复方向：对支持的 chunked 协议实行有界严格解析（size、每块 CRLF、终止块及 trailers），或在当前能力下明确拒绝 chunked；保持每次底层 IO 的剩余 deadline/取消检查。补这三个真实 wire 回归，不能仅用 fake `response.read1`。

### R3 — P2：PDF 活动路径检查遗漏表单字段与 outline 动作

定位：[source_extract.py:170](/Users/zyb/Desktop/mcp/voice-knowledge-assistant/packages/core/vka_core/source_extract.py:170)，catalog 检查 176–183；关联 annotation 检查 192–204。

独立低层 pypdf fixture 构造，未使用作者 helper：

```text
Catalog /AcroForm /Fields [field]
field: /FT /Tx, /AA << /K << /S /JavaScript /JS (SYNTHETIC_SECRET_JS) >> >>,
       /Kids [widget]
Page /Annots [widget]
widget: /Subtype /Widget, /Parent field
```

独立 `PdfReader(strict=True)` 重读确认 `/Parent` 正确指向字段，字段动作真实存在（`pdf_field_graph_validated` 通过）。纯提取器返回成功正文 `--- Page 1 ---\nfixture body`；真实 `python -B -I -m vka_core.source_parser` 同样 exit=0、stderr 为空。另外 `Catalog /Outlines /First /A /S /JavaScript` 的合成 PDF 也被接受。

当前扫描只检查 catalog 的少数直接键和 page/annotation 的直接 `/AA`、`/A` 等键；既不遍历 form fields/父字段，也不检查 outline actions。任务票要求拒绝脚本路径，故这是 A 本身的拒绝策略缺口，不归因于外层 supervisor。**没有任何 JavaScript 被本探针执行，也没有执行、外联或文件读取漏洞证据。** 级别取 P2，避免把“活动 PDF 被接受”夸大成代码执行。

证据：`pdf_field_aa`、`pdf_outline_js`、`cli_pdf_field_aa`；保存了 [fixture-field_aa.pdf](/private/tmp/vka-dev014-review-ab/fixture-field_aa.pdf) 和 [fixture-outline_js.pdf](/private/tmp/vka-dev014-review-ab/fixture-outline_js.pdf)。OpenAction、附件、空口令加密对照均被正确拒绝。

修复方向：明确支持的 PDF 对象图/活动路径范围；补有界、带 visited/cycle 防护的 field/outline 路径检查，或保守拒绝无法安全检查的结构。保持现有 URI/GoTo 惰性链接政策；不应把本模块描述成 PDF 净化器。

### R4 — P2：非 void 隐藏 HTML 元素的 `/>` 形式提前取消隐藏状态

定位：[source_extract.py:148](/Users/zyb/Desktop/mcp/voice-knowledge-assistant/packages/core/vka_core/source_extract.py:148)，关键行 148–150。

实际输入（自闭合写法是紧邻的 `/>`）：

```html
<p>before</p><script/>SYNTHETIC_HIDDEN</script><p>after</p>
```

实际正文为 `before\nSYNTHETIC_HIDDEN\nafter`，而约定忽略的 script 内容应被移除或对不能可靠判断的输入静态拒绝。style、iframe、object、template、noscript 得到同样结果，共 6 个独立失败用例。

`handle_startendtag` 无条件先 start 再 end，将 `_HIDDEN` 状态立即弹出。HTML 非 void 元素上的斜杠并不构成真正的结束标签；此路径让脚本/隐藏容器中的文本进入知识正文。没有脚本执行证据；影响为提取正确性和隐藏材料污染，不把一般提示注入本身认定为本模块漏洞。

修复方向：区分 void、非 void 隐藏元素与 foreign SVG 元素，不能对所有 startendtag 统一取消隐藏。**SVG 真正自闭合后跟随的文本位于元素外，已作为通过对照，不计缺陷。** 对可容错的 bogus declaration 也未要求一律报错。

## 实际验证与复现

环境实际核对：Python 3.11.16、pypdf 6.21.4、OpenSSL 3.5.8（25 Aug 2026），已有项目 `.venv`，未安装依赖。

工作目录统一为 `/private/tmp/vka-dev014-review-ab`（只读文件核对在仓库根）。核心命令如下，所有路径均为绝对路径：

```sh
# 既有冻结测试：runner 仅提供禁写/临时目录隔离，向 Python 子进程补 -B
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-ab/run_existing.py \
  > /private/tmp/vka-dev014-review-ab/existing-final.log 2>&1

# 只生成本fixture证书，不安装信任、不改系统设置
/usr/bin/openssl req -x509 -newkey rsa:2048 -nodes \
  -config /private/tmp/vka-dev014-review-ab/tls.cnf -days 1 \
  -keyout /private/tmp/vka-dev014-review-ab/fixture.key \
  -out /private/tmp/vka-dev014-review-ab/fixture.crt \
  > /private/tmp/vka-dev014-review-ab/cert.log 2>&1

# 完整独立探针；含真实loopback TLS，需执行环境允许本机监听
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-ab/probes.py \
  > /private/tmp/vka-dev014-review-ab/probes-final.log 2>&1

# 结束冻结核验；只读git并设置GIT_OPTIONAL_LOCKS=0
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-ab/verify_hashes.py \
  > /private/tmp/vka-dev014-review-ab/hash-check.log
```

结果：

|执行|实际结果|证据|
|---|---|---|
|作者冻结 A/B 的现有测试，由本独立上下文执行|**414 passed in 4.59s**，exit0|`existing-final.log`|
|自有 TLS 证书生成|exit0|`cert.log`、`tls.cnf`|
|最终独立探针|**85 executed，72 passed，13 failed，exit1**；失败归并为上述4问题，没有skip|`probes-final.log`、`results-final.json`|
|结束 hash/分支/HEAD 核对|exit0，7/7精确匹配作者SHA|`frozen-hashes.json`、`hash-check.log`|

本次没有将 red 探针当作通过。脚本逐项记录实际返回/异常；最终非零退出表示已复现问题。最终结果已复制为 `results-final.json`，不受后续选择性复现覆盖 `results.json` 影响。

单独复现可在上面的 `probes.py` 后追加任意用例名，例如 `chunk_te_trailing_space`、`chunk_bad_data_separator`、`pdf_field_aa`、`cli_pdf_field_aa`、`html_selfclose_script`。含网络的用例仍只访问自建 fixture；新日期复现可重新运行证书生成命令。

### 实际 TLS 与模拟边界

使用真实 TCP loopback、真实 SSLContext/证书握手、真实 http.client 解析、真实 socket 读写/超时；不是作者的 WireSocket 测试替身。fixture 私有 socket 子类截获**生产 connect 传入的已校验数值 `(93.184.216.34,443)`**并断言，只在测试中将实际连接映射到本 fixture 的 `127.0.0.1:临时端口`。生产 `_addresses` 和 `_PinnedHTTPSConnection.connect` 未修改。自有证书只加入此 fixture 的 SSLContext，不进入系统/生产信任库。

DNS 返回是合成值；真实 `getaddrinfo` 被禁止，Python audit hook 另拒绝所有真实 DNS 和非 `127.0.0.1` connect。验证顺序实际为 `dns → admit → pin → sni → request`。证书正确时成功；不可信证书和错误 hostname 都 `fetch_failed`，零 GET。跨 host 跳转仅在新 host 明确允许并经新准入后发第二次 GET；拒绝 host 时无第二 DNS；第二准入拒绝及同 host 重绑定混合私网时均无第二连接/GET。不存在生产私网放行参数。

### 通过证据的具体边界

- 真实 TLS 20MiB 正文完整返回，20MiB+1 返回 `byte_limit`；CL 少报/多报/重复、TE+CL 冲突、gzip 拒绝；chunk 正常/超限/短payload对照通过。没有把网络缓冲预读量声称为恰好 `max_bytes+1`：已证明的是返回正文有界与超限拒绝。
- 真实慢 header、慢 body、慢 chunk framing，220ms 绝对 deadline 分别约 **221.8ms/221.6ms/222.0ms** 返回 timeout；真实正文读取中的 stop 返回 cancelled（约4.4ms）。本机调度误差不作为严格实时证明。
- 独立混合 DNS：public+loopback、RFC1918、metadata link-local、IPv6 loopback、IPv4-mapped、6to4、multicast 均在准入/连接前拒绝。既有测试另覆盖更多 IPv4/IPv6 分类及 IPv6 pin；本独立真实握手路径为 IPv4 loopback。
- Unicode/NFC 扩张及收缩、UTF8 65536字节恰好/超1、surrogate非法UTF8、NUL/C1、BOM/LF、HTML实体扩张均正确；HTML原始20MiB隐藏注释+正文恰好成功、超1拒绝；真实压缩PDF正文含分隔符恰好65536成功、超1拒绝；200/201页分别成功/page_limit。
- 真实 CLI 对损坏/活动/加密PDF、页数、空文本、过长正文、非法UTF8、HTML控制字节、未知含合成秘密的参数都仅输出静态协议；Unicode成功JSON不泄漏环境。fetch 可信回调抛含合成秘密异常时清除异常链且stdout/stderr为空。生产 `_tls_context` 在合成 SSLKEYLOGFILE 环境下保持 CERT_REQUIRED/check_hostname，未创建keylog。

### 失败尝试及不计缺陷的情况

1. 最初既有测试 runner 审计钩子禁止 pytest 默认打开 `/dev/null`，pytest INTERNALERROR/exit3，未执行测试；日志 `existing.log`。把 pytest log-file 显式指定到本临时目录后完成414项；没有放宽仓库写限制。
2. 首轮独立探针在沙箱下 listener.bind 被 EPERM 拒绝，63项中32个TLS相关用例不能执行，不能算实现失败；`probes-sandbox.log`、`results-sandbox.json`保留。提升执行获自动审批后仅运行已授权fixture，真实TLS完成；无自动审批拒绝遗留。
3. 首次真实TLS轮63项：47通过/16失败，`probes-tls.log`、`results-tls-initial.json`。其中 SVG 自闭合及两项 bogus declaration 初始预期过严，经核对修正3项，不算模块问题；其余13项在最终85项中仍稳定复现。
4. 为核对 HTML 容错，曾执行独立 `python -B -c` 连续输入4种 bogus declaration 与1个正文控制字符；前4成功、最后 `SourceExtractionError: invalid_source` 导致命令exit1，符合实际控制字符拒绝，不计新增故障。最终用例分别准确断言此行为。
5. hash脚本的最小环境下 Git 发出 DARWIN_USER_TEMP_DIR/`confstr()` 警告，但三个只读查询和7文件hash断言均成功，不影响核验；未执行任何Git mutation。

## 冻结哈希

以下为作者回执值，开始、测试后及结束均一致。后续返工若任何文件改变，应重新记录 hash 并复核；本报告不为变化后的实现背书。

|文件（相对仓库）|SHA256|
|---|---|
|`packages/core/vka_core/source_extract.py`|`8e8e43ff1e1b2200ad6dcb4f20d80728c1445d47bf895d3d157d7e8589a9bd43`|
|`packages/core/vka_core/source_parser.py`|`73e514008d7b75dc23f251ec23484367ffdd3a6e55c80ee77496c6e0ea325752`|
|`packages/core/vka_core/source_fetch.py`|`a8ee276f2c538b2b2c6399f9d731e30e83d17e29ce0b754b7f969b01208a93e8`|
|`tests/test_source_extract.py`|`82057669f1992f0ef22f92dd4da77b8e8e95bcd5722bafe864d7914b431ddf9d`|
|`tests/test_source_parser.py`|`5286eaf22d1d583de02e9984b7ceb2a253557fdd97e8343f86344338bd4f657f`|
|`tests/helpers/dev014_pdf.py`|`e34f21c7e917427f98d284b7d30738fb6fd1211ae9ad55c724475319aa686cb0`|
|`tests/test_source_fetch.py`|`53a8c0e30d44ffbd013df3cecf0a02eb981fa6e3e9d5f64cdd1ca3ad0a6ae951`|

## 外层前置与未覆盖范围

本模块提供静态协议、输入/结果字节限制、每次请求前准入调用、每跳URL/全DNS地址检查及pin、正常IO的剩余deadline。**持久授权/Run累计attempt/成功来源数、未知attempt不重放、租约/撤权/停止事实、硬墙钟/RSS/stdout文件上限及强杀清理是父进程与持久层前置。** 当前没有其集成，未将其缺失算作A/B缺陷。

未覆盖：父supervisor及PG/Redis/索引/原文持久化/API/浏览器闭环；真实外网DNS、公有CA服务端、供应商；真实IPv6 TCP握手；无限阻塞DNS/可信回调、stop打断正在阻塞的单次IO及独立watchdog；PDF压缩炸弹/极端对象图/循环图的大规模fuzz、全部活动PDF特性或视觉渲染/OCR；全面HTML5树构建/CSS可见性；持续FD/RSS泄漏压力、SIGKILL/断电恢复。CLI已有CPU信号测试由本次414测试独立重跑，但没有把它当作墙钟/内存证明。

fixture线程在每项结束join，listener/连接关闭，无常驻服务器或生产私网例外。证书、合成PDF和日志保留在本授权临时目录以便复现。

交接建议：主按上述4点安排原写入负责人返工，冻结新SHA后独立复跑对应探针；之后再由主验收外层集成。当前只交付A/B复核证据，不关闭DEV014。
