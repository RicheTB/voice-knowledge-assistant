# DEV014-B URL connector implementation receipt

状态：实现/作者验证完成，已冻结指定两个文件；等待主流程安排独立复核。不是整票 DEV014 验收或独立安全签收。

- 写入者：本聊天 Codex 编码代理；任务 DEV014-B。调用 ID/模型参数未由运行环境暴露，未臆造；由主协调者补入其参与记录。
- 完成时间 UTC：2026-11-05T05:03:28.548679+00:00
- 仓库：`/Users/zyb/Desktop/mcp/voice-knowledge-assistant`
- 分支：`task/DEV-014-bounded-sources`
- 开始及结束 HEAD：`6c32ff60c874444d841ec367a474d2c1e430dbf1`
- 读取：AGENTS v0.3.0、README、CONTRIBUTING v0.5.0、ARCHITECTURE v0.14.1、docs/tasks/DEV-014.md v0.1.0、pyproject.toml、tests/README.md、tests/conftest.py、既有错误封装示例及本机标准库 HTTP 实现。

## 写入范围与冻结 SHA-256

仅新建以下仓库文件；另写本回执。未修改 Git 状态/引用/配置、BM、依赖、个人配置、共享任务票或其他作者文件；未安装包、提交或联网。

- `packages/core/vka_core/source_fetch.py`: `a8ee276f2c538b2b2c6399f9d731e30e83d17e29ce0b754b7f969b01208a93e8`
- `tests/test_source_fetch.py`: `53a8c0e30d44ffbd013df3cecf0a02eb981fa6e3e9d5f64cdd1ca3ad0a6ae951`

初始已有工作区改动：pyproject.toml、uv.lock、docs/tasks/DEV-014.md。结束观察到并行作者新增 source_extract.py、source_parser.py、source_supervisor.py、tests/helpers/、test_source_extract.py、test_source_parser.py，均未写入。读取 Git 时末次使用 GIT_OPTIONAL_LOCKS=0；没有 checkout/add/commit/reset 等操作。

## 实现及集成约定

- 公共接口精确为任务规定的 fetch_source 参数；仅标准库。成功精确七字段 raw/media_type/original_uri/resolved_uri/fetched_at/attempts/redirects。original_uri 为输入的规范 URL，resolved_uri 为最终规范 URL，fetched_at 为 UTC ISO8601 Z。
- 仅隐式 HTTPS 443；显式端口（包括 :443）、IP literal、localhost、userinfo、fragment、控制字符、反斜杠、畸形 percent encoding 拒绝。IDNA+小写规范，精确 host allowlist，不放开子域。
- 核对所有 A/AAAA 后才选择首个地址；混合私有地址拒绝；固定数值 IP 直接 socket.connect，证书校验和 SNI 保持域名，不调用第二次 DNS，不尝试备用 IP。
- 除 stdlib is_global 等检查外，保守拒绝 Python 3.11 分类存在版本差异的 IPv4 192.0.0.0/24、192.88.99.0/24，以及 IPv6 特殊/转换地址（仅考虑 2000::/3，排除 2001::/23、2002::/16）。这些保守拒绝没有私网放行配置。
- 每个 redirect 重新 URL/host/DNS 校验并重新 on_attempt；仅接受 200 或显式 301/302/303/307/308；无自动 retry。attempt<=20、redirect<=5、max_bytes<=20MiB，调用者可调低，超上限显式拒绝。
- on_attempt(canonical_url) 在 DNS 全地址验证后、connection 工厂/实际连接/GET 之前运行，可抛静态 FetchError；返回 False 视为 attempt_limit。拒绝准入时零连接。它是主进程/PG 持久准入集成点，本模块无 DB、全局 Run 计数或授权事实存储。
- 准入可能已持久计数而连接失败/取消导致 GET 未发送，故必须保守保留未知 attempt，不能自动退款/重放。attempts 仅在成功返回中给出。
- 固定匿名 GET 头、identity 编码；无 cookie/proxy/credential 读取或转发。显式构造 SSLContext，保留 CA/hostname 校验并避开 create_default_context 对 SSLKEYLOGFILE 的写入副作用。
- MIME 白名单、gzip/br 拒绝、Content-Length 预检与实际 body 字节上限（至多读取上限+1 后拒绝），长度不符/重复冲突/TE+CL 拒绝。20MiB 恰好成功，20MiB+1 拒绝，不截断成功。非 chunked 使用 Connection: close 并读至 EOF 验证真实长度；不遵守关闭请求的服务器会按剩余 deadline 失败。
- 每步 connect/handshake/send/recv（包括 HTTP headers 和 chunk framing）刷新剩余 monotonic deadline；partial read/write 也刷新。stop 为 true 取消，返回前再次检查。同步 DNS/可信回调及单次阻塞调用的硬等待仍由父监督进程终止；本模块不宣称独自达成全局 60s/10min 硬时限。
- 全部公开 FetchError 仅静态 code，未知异常重封装且清除异常链，不日志输出 URL、正文或凭据。HTTP 关闭路径保留 reader 引用直至 body/response 关闭，正常与失败路径清理自建 socket。
- 私有注入点仅 _resolver/_connection_factory（测试另替换 TLS context/socket）；用户接口不暴露私网开关。

## 实际验证

运行环境：macOS-26.1-arm64-arm-64bit；Python 3.11.16；OpenSSL 3.5.8 (25 Aug 2026)；pytest 9.2.0；ruff 0.17.3。直接使用已有 .venv；Python -B 和 pytest no:cacheprovider、Ruff --no-cache，避免生成仓库缓存。

最终命令（均仓库根目录）：

```sh
.venv/bin/python -B -m pytest -p no:cacheprovider tests/test_source_fetch.py -q
.venv/bin/ruff check --no-cache packages/core/vka_core/source_fetch.py tests/test_source_fetch.py
.venv/bin/ruff format --no-cache --check packages/core/vka_core/source_fetch.py tests/test_source_fetch.py
```

最终结果：`248 passed in 0.91s`（exit 0；0 failed/0 skipped）；Ruff `All checks passed!`；format `2 files already formatted`。

范围：真实 http.client HTTP/1.1 parser、真实 SSLContext 验证配置，合成 resolver/数值 socket/TLS wire；无真实 DNS、外网、TLS 服务端或证书握手，无供应商调用。未运行 PG/全库/真实外网测试；本模块独立且未更改其他集成模块，不将本结果称为 PG/父监督/端到端签收。没有创建 TLS/server/certificate 临时产物，无此类清理遗留。

核心覆盖：全量及混合 A/AAAA 私有地址、IPv4-mapped、重绑定后不二次解析、IPv6 数值连接/SNI、跨 host 拒绝与显式双 host 重新准入、同 host DNS 改变、每跳 attempt/redirect、scope 拒绝零 factory/连接、固定头与 cookie/proxy/SSLKEYLOGFILE、原始 bytes 与精确结构、媒体/gzip、真实大小/Content-Length/冲突/chunked/20MiB、慢 header 和 partial IO 的剩余 deadline、各阶段取消/timeout/证书失败/无备用 IP retry、静态异常与无输出泄漏。

## 失败尝试（均已修复）

1. 首轮：232 passed / 2 failed。SSLKEYLOGFILE 测试揭示 create_default_context 尝试写环境指定文件；路径不存在，未创建文件，改为显式 SSLContext。含 NUL 的 Location 经通用 header 检查返回 fetch_failed，改为 invalid_url。随后 234 passed。
2. 首轮 lint/format：测试 import 排序 1 项，2 文件格式待整理。按限定范围 Ruff --fix/format 修复；扩展时一行 E501 亦由格式化处理。
3. 扩展后：247 passed / 1 failed。畸形绝对 redirect `https://[::1` 在 urlsplit 分支被泛化成 fetch_failed；改为 invalid_url，并确保 https:x/https:///x 不被 urljoin 静默修复。最终 248 passed，静态检查及格式均通过。
4. 只读检查 `ls` 曾发现两个目标文件和回执目录尚不存在（正常首次创建）；无未解决执行/测试失败。

## 后续

停止写入已哈希文件。主流程依据以上 SHA-256 进行独立复核，并负责共享任务票/BM 登记、持久授权和 attempt 准入、进程/DNS 硬监督及最终集成；本实现者不自行验收关闭 DEV014。
