# DEV014 A/B 四项P2返工后的独立追加复验

2026-11-05。**本次独立复验通过原报告R1–R4四项的修复，可在下列冻结hash范围内关闭这四个发现。** 原red报告及探针未修改；不是Gauss作者自验，不是DEV014整票通过。并行进程层新增问题见 [PROCESS-REVIEW.md](/private/tmp/vka-dev014-review-process/PROCESS-REVIEW.md)，仍须处理。

原报告：[REVIEW.md](/private/tmp/vka-dev014-review-ab/REVIEW.md)。返工实现者Gauss回执：`/private/tmp/vka-dev014-ab-fixes/RECEIPT.md`及`frozen-hashes.json`，已实际读取。仓库只读，所有本轮复验产物位于 `/private/tmp/vka-dev014-review-process/`。

## 独立执行结果

|验证|本独立上下文实际结果|证据|
|---|---|---|
|原85探针，仅复制后调整ROOT|**85/85通过，exit0**；原13个失败全绿|`ab-recheck/probes.log`、`ab-recheck/results.json`|
|返工后的A/B三测试文件|**538 passed in 5.94s，exit0**；无skip|`existing-ab.log`|
|受新A/B依赖影响的C与解析监督3测试文件|**151 passed in 15.98s，exit0**；解析50+C101|`existing.log`、`existing-hashes.json`|
|7文件SHA、旧证据原件、旧测试AST|全部匹配/未回退，exit0|`verification-final.json`、`ab-probe-copy.json`|

上述538与151属于不同测试文件、分别执行，不将作者538/399或多轮重复运行累加成独立覆盖数。151运行前后source_extract/source_fetch已与Gauss最终冻结值完全一致，因此其结果确实覆盖返工依赖；不是旧依赖测试结果沿用。

## 复验方式与命令

原 `/private/tmp/vka-dev014-review-ab/probes.py` SHA256为 `0a258cde319b9edece96ae7cca52d813704a27fe9566d2542664f53dbb93313a`，再次验证未变。复制到 `ab-recheck/probes.py`，仅将ROOT绝对路径替换为本次目录；反向替换后逐字节等于原件，断言、输入、fixture均无修改。使用自己的原合成证书副本，只加入fixture SSLContext，不安装到系统或生产。真实loopback TCP/TLS/SNI/HTTP/timeout探针经授权执行，审计仍拒绝真实DNS及非loopback连接。

```sh
/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/ab-recheck/probes.py \
  > /private/tmp/vka-dev014-review-process/ab-recheck/probes.log 2>&1

/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/run_existing_ab.py \
  > /private/tmp/vka-dev014-review-process/existing-ab.log 2>&1

/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/run_existing.py \
  > /private/tmp/vka-dev014-review-process/existing.log 2>&1

/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
  /private/tmp/vka-dev014-review-process/verify_recheck.py \
  > /private/tmp/vka-dev014-review-process/verification-final.log
```

runner使用独立临时目录、禁缓存、给Python孩子补-B，写审计不允许仓库写入；不改变任何测试断言。复验环境与原审查一致：macOS26.1 arm64、Python3.11.16、pypdf6.21.4、pytest9.2.0、OpenSSL3.5.8。未安装依赖。

## 四项修复核对

|原发现|本次代码与实际边界证据|结论|
|---|---|---|
|R1 chunked尾随空格返回帧|已验证TE明确选择自有解块；真实TLS `chunk_te_trailing_space`现在只返回hello，正常chunk对照仍通过|已复验修复|
|R2错误分隔符/未终止/带符号size|`_frame_line`/`_chunked_body`检查CRLF、纯hex、完整终止及有界trailers；原3条异常wire均fetch_failed，正常chunk/短payload/上限/截止/取消无回退|已复验修复|
|R3表单字段与outline脚本漏检|新增有预算/visited的field、Parent/Kids及outline连接遍历，XFA保守拒绝；独立原PDF两条活动图与真实CLI均invalid_source；普通正文、加密、页数/字节边界仍正确|已复验修复|
|R4隐藏HTML `/>`|非void隐藏元素不立即结束，script/style进入raw-text模式；原六类hidden探针全部去除标记，SVG真正自闭合与void可见对照保持正确|已复验修复|

额外静态核对：新增PDF图检查总预算10000次字典访问，迭代/visited避免直接递归循环；chunk帧行8192字节、trailers合计65536字节，超过能力明确静态拒绝。没有发现本轮修改引入公共接口、固定IP/SNI、每跳准入/全部DNS地址检查、错误码或字节上限的回退。上述是本轮有限证据，不声称证明全部恶意语料或无漏洞。

独立核验了Gauss的baseline快照先匹配**本审查原冻结SHA**，再用AST比较原定义：extract测试34个原函数/类、fetch测试52个、helper原synthetic_pdf定义1个均未改变（含decorator/断言）；分别仅新增9、5、1个定义。source_parser及其测试逐字节不变。不是直接信任作者的AST验证结果。

## 本次冻结hash

|仓库相对文件|SHA256|
|---|---|
|`packages/core/vka_core/source_fetch.py`|`82bb9e6d8cec9d3060410d6c9e1dc6638ef809b76ade9dc6089c5ef3c83cae71`|
|`packages/core/vka_core/source_extract.py`|`2990a37445a8e28b6a35d913129b92cff4674f3acf2ea604d3dd32d02f57af65`|
|`tests/test_source_fetch.py`|`ecafe83a423c9f7b35a041dc4c4b64cc3e2d44c48809117cd34db2225670c70b`|
|`tests/test_source_extract.py`|`1b182a5d9271c4decbf713448fcc69b1a402dfb918747c1d21b17df62eb8667e`|
|`tests/helpers/dev014_pdf.py`|`eb65ce80a63bfb54021a6de00ba33bfa6f2dd437eaf1e1bf62d7b189ab55b125`|
|`packages/core/vka_core/source_parser.py`|`73e514008d7b75dc23f251ec23484367ffdd3a6e55c80ee77496c6e0ea325752`|
|`tests/test_source_parser.py`|`5286eaf22d1d583de02e9984b7ceb2a253557fdd97e8343f86344338bd4f657f`|

## 边界与交接

真实数据全为合成：没有真实外网、公有DNS/CA服务、供应商、个人资料、PG/worker发布或端到端索引验收。保留原报告未覆盖范围，包括完整PDF活动特性/压缩炸弹/fuzz、完整HTML5/CSS、真实IPv6握手及长期资源压力。当前没有以严格chunk/PDF遍历冒充安全沙箱。

原A/B四项P2可按上述hash签收；进程层P-P1/P-P2单独返工复验。旧red报告是历史证据，不删除或改成green，也不据本文件关闭整票DEV014。
