# DEV012 canonical endpoint / thinking disabled 独立复核

结论：本次已落盘SDK增量未发现新增P1/P2，定向复测 **156 passed in 1.63s，exit 0，无skip**。待主提供最终冻结hash后核对是否仍为本次受测版本。

本复核者只读仓库；所有输出在`/private/tmp/vka-dev012-review`。没有Git、BM、浏览器、外网、收费或已有数据库访问；没有重复整套PG。下列结果均为本复核者实际执行，不借用作者自测计数。

## 测试与断言

|范围|项数|结果|
|仓库tests/test_agent_runtime.py|132|通过|
|独立test_independent_sdk.py|12|通过|
|独立test_independent_cli.py|5|通过|
|仓库tests/test_chat_cli.py|7|通过|

执行真实Agent → Runner → OpenAIChatCompletionsModel → AsyncOpenAI → httpx链路；仅最末端显式MockTransport返回合成响应，不替换Runner为fake。

- 实际wire严格等于POST `https://api.deepseek.com/chat/completions`，调用数恰为1。base_url根地址和单尾斜杠形式均走同一canonical路径。
- 请求顶层thinking严格等于`{"type":"disabled"}`；reasoning_effort、response_format均不存在；原有工具/流式禁止断言保留。
- 旧`/v1`和`/v1/`配置直接invalid_runtime_config，transport进入次数为0，没有映射或回退。
- 顶层payload伪造thinking/reasoning_effort返回invalid_payload，transport进入次数为0；question中的同名合成指令保持JSON数据，不能覆盖wire配置。
- 保留并通过已有ambient trace环境也无新增span、SDK错误因果链/日志脱敏、断连/503/缺usage后相同key不再调用、重试计数0及准确model_id等独立断言。
- CLI仍验证umask000下0600、现存/悬空symlink拒绝覆盖、两写者仅一成功、输出不可用时不读取配置或触碰DB。

临时旧探针已先备份到`canonical-before/test_independent_sdk.py`。本次只将旧端点精确断言更新为新canonical端点，并增加thinking/负向覆盖检查；没有放宽断言。

## 精确复现与回执

```sh
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev012-review/run_canonical_review.py
```

运行器记录完整pytest argv、cwd、清理后的环境、exit_code，以及7个仓库源文件和3个探针依赖文件的运行前后SHA256。使用`-B`、关闭pytest cache，basetemp/TMPDIR仅本目录。SDK测试fixture禁止socket.connect、DNS和默认HTTP传输，只有显式MockTransport可进入。

原始输出：`canonical-review.txt`。完整命令和前后hash：`canonical-receipt.json`。调整探针前的仓库hash：`canonical-initial-sha256.json`。所有受测文件运行前后hash一致。

关键源码SHA256：

|文件|受测SHA256（before=after）|
|agent_runtime.py|76f3f1bd0c661878632008df1c94d2f6b99e1e6d0b77800d08596465436749d3|
|test_agent_runtime.py|825c1ffdd79a17fb6d05c887efe04abc3e847ca18650576f73e891453f697f5c|
|docs/agents-runtime.md|0cd446c992b26d2401ad1b533984cfd16f22be0bb88b46288007f3e86464fa86|

## 结论边界

静态审查确认端点构造和传输前allowlist保持一致，ModelSettings.extra_body固定thinking；实际请求捕获验证SDK确实把它序列化到请求顶层。不是仅根据配置对象或作者文档推断。
按本次禁止网络的约束，没有另行访问官方网页，端点/字段验证针对已指定的canonical/nonthinking契约。没有真实DeepSeek外呼、远端兼容性或回答质量验收。
未知结果、缺usage、截断、取消或本地丢弃仍不表示费用为0；下一票的持久授权/费用准入和unknown恢复边界未改变。R1/R2/R3修复PASS及初轮失败回执保持原样，本报告不覆盖它们。
