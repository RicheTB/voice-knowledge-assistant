# DEV014 A/B 独立复核中途简报

2026-11-05；冻结7文件SHA全部吻合，branch/HEAD匹配。仓库只读；作者已有414测试全部通过（独立执行，不是作者自验）。

已复现、待最终报告归并：

1. B `source_fetch.py:265-305`：真实自建loopback TLS传输 `Transfer-Encoding: chunked `，返回成功raw为 `b'5\r\nhello\r\n0\r\n\r\n'`，没有解chunk；尾随空格在封装层被strip，stdlib判chunked时不strip。正常无空格chunk返回hello。
2. B `source_fetch.py:303-317`：真实TLS传输 `5\r\nhelloXX0\r\n\r\n`、`5\r\nhello\r\n0\r\n`、`+5\r\nhello\r\n0\r\n\r\n` 全被当成功hello；依赖stdlib宽松解析，未验证chunk终止/分隔符。
3. A `source_extract.py:170-206`：独立合成PDF /AcroForm/Fields父字段/AA/K/JavaScript，通过Widget/Parent关联，纯提取和真实-I CLI均成功；outline /A JavaScript也成功。没有代码执行证据，属于拒绝活动PDF策略遗漏。
4. A `source_extract.py:148-150`：HTML `<script/>SYNTHETIC_HIDDEN</script>` 等非void隐藏元素的self-close语法将隐藏状态立刻弹出，隐藏文本进入正文；最终将区分SVG真正self-close及容错HTML的合法行为，避免误报。

真实TLS的固定数值IP、原host SNI、错误host和不可信证书拒绝、无二次DNS、redirect每跳允许列表/准入、混合DNS拒绝、20MiB/20MiB+1、剩余deadline和取消已有通过证据。所有网络实际仅至本fixture loopback，生产地址检查未修改，未放开私网。

证据：`probes.py`、`probes-tls.log`、`results.json`、`fixture-field_aa.pdf`、`fixture-outline_js.pdf`。初次沙箱bind EPERM记录为环境受限，不算实现缺陷；经自动审批允许执行已授权fixture后真实TLS完成。

已尝试send_message_to_thread给主session 01a0c21b-9bf6-70d3-9896-385321ddb39e；工具拒绝native ancestor目标，环境没有native collaboration send_message工具。此文件及本聊天commentary保留中途简报；没有假称消息已送达。继续完成评审，最终REVIEW.md交付。

不评审/修改source_supervisor、PG/持久队列；其未完成不算A/B缺陷。不宣告DEV014整票完成。
