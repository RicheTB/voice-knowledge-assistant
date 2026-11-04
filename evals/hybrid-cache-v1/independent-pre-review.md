# DEV-010 独立预审（非最终签收）

2026-11-04；只读仓库 /Users/zyb/Desktop/mcp/voice-knowledge-assistant；唯一写集 /private/tmp/vka-dev010-review/。
用户指定模型参数 gpt-6-astra/high。当前上下文没有可核验的运行时模型/调用ID回执，故此处只记录指定值，实际调用参数由主协调者根据派发回执登记，不虚称已独立验证。
已读 AGENTS.md v0.3.0、README、CONTRIBUTING v0.4.0、ARCHITECTURE v0.10.0、DEV-010 v0.1.0及DEV-009 v1.0.0。未访问/修改basic-book、未提交Git、未启动PG/Redis/真实大模型。

## 具体预审风险及验收用例

1. **P1 快照竞争/空hit**：缓存不是证据；status→GET→acquire期间delete/update/index ABA/data ABA必须409，不可将旧ID绑到新lease。最终resolve要比较generation/index/data且保持scope锁，空列表也执行；release失败必须失败响应。hit仍占完整search slot，断连不能提早放行。注入各阶段变更及PG失败，断言不编码、不回退至缓存答案、finally释放。
2. **P1 归一化与身份**：DEV009编码输入只NFC/LF/strip，保留大小写。仅词法casefold不意味着dense/hybrid结果cache key可casefold；如ABC/abc仍以不同文本编码，键必须不同。键包括owner/topic/profile/generation/data/index/mode/lexical/fusion/query/k，token轮换派生不同认证身份。列举单字段变化和token变化；payload移植到另一key必miss。
3. **P1 FTS不能混代**：lexical_profile必须属于generation，tsvector在物理代内；不得给全局chunks加单一可覆盖词项。检查显式003只加元数据，旧物理表无词法列仍dense可读；hybrid旧代/未知策略409 lexical_index_not_ready，禁止意外访问不存在列。预检之后切换代也要重新核对实际lease代策略。
4. **P1 PG失效不得缓存掩盖**：Redis错误边界只围绕cache get/set，不应catch整个search/final/release。分别注入status/acquire/FTS/final/release VectorError与Redis错误，静态503仍成立。cache写必须在最终重验及成功release之后，写失败不覆盖有效结果。
5. **P1 固定分词与安全词项**：应用私有Tokenizer，固定词典hash/版本/HMM=False/search模式；既不调用全局jieba.dt也不读写/tmp/jieba.cache。确认启动只建对象。编码不能碰撞或引入tsquery操作符；长词不能被PG词项长度限制静默丢失。词典hash不仅有常量，首次使用必须实核；线程首次初始化与词项确定性需检查。否定/标点/中英/数字/NFC-LF均做实际jieba测试；PG解析保真需真实PG另验，不能用Python断言代替。
6. **P2 RRF语义**：每分支50、常数60、rank从1、等权；跨分支同ID累加，分支内重复ID不能刷分；稳定chunk_id破同分；不能把RRF压到cosine语义或作为置信度。手算+空分支+重复+边界；冷/热排序与score一致。
7. **P1 缓存认证/TTL**：严格JSON拒重复键/NaN/Infinity/布尔score/重复ID/额外字段/超k及超10；HMAC绑定key和全部内容。TTL不可仅相信Redis配置；过期/未来时间/伪造过长寿命必须miss，签名失败前不信任字段。GETRANGE 0..16384只能获取16KiB+1，超限miss；不能GET大值。key/payload不含query、token、正文、向量。
8. **P1 Redis权限与资源**：私有0700目录/0600 Unix socket当前UID，拒symlink/非socket/不安全权限；CONFIG只GET四个允许项，禁止SET/FLUSH；appendonly=no/save空/allkeys-lru/0<maxmemory<=上限每次运行时检查，不能只检查一次后永久信任。pool<=2/protocol2/零重试/有界connect/read timeout；关闭自有pool且幂等。factory、startup和未认证请求无socket stat/connect/分词词典读/模型加载/PG。
9. **P2 完整上线与回滚**：新导入路径必须同时覆盖VectorRepository与ImportRepository事务发布；导入幂等旧key不应悄悄重建旧代词法；新key显式建新代。迁移打包资源及依赖锁版本一致，默认dense/cache off和旧响应字段保持兼容。旧API/Worker停止后迁移；不能混跑宣称同策略。

## DEV009已存在边界与失败证据（静态阅读，非本轮重跑）

- 1317离线前驱首轮1298 PASS/19 FAIL为ps权限；独立旧监督84 PASS/17环境FAIL，随后101 PASS；不能把环境失败删成从未发生。
- 初轮真实PG148 PASS/1 FAIL为旧向量精确响应契约增加字段；通过provenance=True只对新接口投影修复。
- DEV009最终报告1365离线、149真实PG、独立501通过；这些数字是读取历史证据，尚非本轮执行结果。
- BGE-M3无答案门禁FAIL，model_approval=false；不因混合/缓存基础设施通过而改为模型质量通过。
- 当前SearchService单完整操作锁；encode在租约/DB事务外；现有resolve_current_snapshot空ID也锁scope并检查快照及查询后租约；这些保护必须延续到hit。

## 本轮实际环境核对

直接 .venv/bin/python -B 查询distribution版本：jieba 0.42.1、redis 8.1.0、pytest 9.2.0；无uv sync。预审时尚未发现lexical/hybrid/candidate_cache源码，后续测试按出现的真实接口编写，不把未实现当测试通过。初次文件发现命令rg无匹配返回1，不是产品测试失败。

## 增量实际执行（实现出现后）

- DEV009定向回归实际执行：411 passed / 3.88s；命令与完整结果见 dev009-baseline.txt。涵盖真实Python调用/ASGI、小型受控子进程与mock仓储；没有真实PG/大模型。
- 独立新增50项实际执行：50 passed / 0.70s，见 independent-initial.txt；test_dev010_lexical_independent.py实际调用已安装jieba并核固定字典路径，cache测试仅假Redis transport，不能算真实Redis通过。
- 已提供 test_dev010_redis_socket_main_only.py 和 test_dev010_fts_pg_main_only.py；主在自建socket/PG harness集成运行，复核者未亲跑这些服务。当前尚未冻结，不签收。

- 格式化后复跑50 passed / 0.68s；执行前后所记录7份仓库文件hash一致（pre-review-receipt.json），仅为该次动态实现快照，不是主冻结签收。独立用例初次lint发现PG用例两处E501（101/104字符），只拆分相邻SQL字符串修复；保留此失败，不计为产品失败。
