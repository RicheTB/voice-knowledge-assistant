# DEV009 独立最终复核：PASS，无阻断项

复核者 Wegener；调用 ID `01a1a6b8-d102-7b60-a966-6fba7b642cbd`；模型参数按主任务票登记为 gpt-6-astra/high。
基线 `90edb383591cd59cdf7a01a03af2371f5f7fb96c`，分支 `task/DEV-009-local-search-http`。
签收只对应 FINAL_SIGNOFF.json 中的 33 个产品源文件/构建输入 hash；文档、任务票、basic-book 后续登记由主统一完成。

## 实跑、静态检查与主执行证据

| 类型 | 结果与范围 |
|---|---|
| 复核者实跑，冻结版本 | **501 passed / 0 failed，2.82s**；含新写48项独立故障/ASGI用例及相关既有配置、路由、服务、生命周期和HTTP测试。运行前后core/API/tests源hash一致。日志 `final-frozen-1793799213215261000/pytest.log` |
| 复核者实跑，可纳仓单文件 | **48 passed / 0 failed，0.69s**；lint/format通过。`test_search_review_independent.py` 已由主纳仓，复核者确认仓库副本 byte-exact，SHA256 `20ddf3576c8fd0729d621be177ddcaf5be49c8617a91cde47fc0503171106732` |
| 复核者实跑，既有监督/HTTP回归 | **101 passed**；真实轻量合成子进程、真实允许的RSS观测，无真实模型。初次沙箱 **84 passed / 17 failed** 完整保留，原因为 `/bin/ps` 被禁止，后续未更改产品代码来绕过监督 |
| 主执行，复核者核读 | **149 PG passed，45.47s**；包含复核者写的13项真实PG故障测试，其所有函数/class AST与原稿完全相同。复核者没有另开PG集群 |
| 主执行，复核者核读 | 真loopback HTTP上传→固定模型Worker→中文query→resolve→两次PG/API重启→删除后409，PASS。Worker4.036s、采样树RSS1660289024 bytes；query2.724s、top source postgres、score0.7291340728447265。复核者没有并行加载模型 |
| 包：主实跑、复核者独立hash核验 | 主回执记录0.10.0无dev/embedding环境的工厂/OpenAPI、8CLI、Worker与API启停通过。复核者实际读取wheel，核对28个Python/SQL资源与当前源码、installed_resource_hashes三方一致；wheel SHA256见下 |
| 静态检查 | final scope锁中active generation/index/data比较、查询前后lease校验、跨owner/topic/profile过滤；encode前无reader lease/事务；固定本地模型与manifest、无自动下载、2线程/30秒/4GiB采样边界；工厂无PG/模型I/O；静态错误/白名单投影及旧接口provenance兼容 |

## 独立攻击测试覆盖

- status→encode→acquire→search→final resolve→release顺序；编码期间切换读取最新代；无active或错误profile不编码。
- generation切换、index A→B→A、data更新/删除及正文A→B→A、无候选仍验版本；跨owner/topic/profile、未知块missing、租约查询中到期。
- 获取/查询/最终校验/释放失败均失败关闭；释放失败不返回成功，已知租约finally释放，未知获取结果只依赖TTL而不擅自重试。
- 实际FastAPI/LocalHTTP/SearchService组合：第2search为429；1search+7resolve占满8名额；取消全部外层ASGI请求后仍占8名额，第9业务请求503，健康接口可响应；结束后容量归零、无迟到发送。成功与失败结束均覆盖。
- 工厂/启动/未认证请求对PG、Popen、模型构造、资产验证及配置资产路径open/stat的禁用探针；严格JSON/UTF8/重复键/非有限值/额外owner或profile/query参数；错误中的合成私密标记不出现在响应、stdout/stderr和捕获日志。
- 关闭时真实轻量编码子进程被回收、watchdog结束、临时目录清除、查询锁释放且后续搜索被拒。该关闭用例RSS观察器为合成；真实RSS监督另有101项回归证据。

## 失败保留与修复核验

1. 复核者初始17项沙箱RSS失败保留于 `baseline-1793798653910454000/`，成功复验单列，未改写失败结果。
2. 主首轮PG 148通过/1失败为 `_visible_query` 新增字段破坏旧精确返回结构。已修为默认旧结构、仅新最终重验使用 `provenance=True`；149项PG复验通过，原始失败保留于 `pg-initial-failure.*`。
3. 复核辅助签收脚本首次假定运行回执含Worker哈希而触发KeyError；未发现产品或wheel不一致。修正为运行期间core/API哈希比较、Worker/SQL另做源码-wheel核对，完整说明保留 `SIGNOFF_VERIFIER_ATTEMPTS.txt`。单文件测试整理的初次lint问题也记录其中，最终lint和48项测试均通过。

## Hash签收与交付

- 签收清单：`FINAL_SIGNOFF.json`，SHA256 **`9cf3da9b1cd13e59f3a3b44e28a774a5b232dd389dd73a9d62c0d803b427335f`**。
- wheel SHA256 **`b9d50d8401c8ba55218d02895af7ba15627971fc210e09dac4de540550571e5d`**。
- 主已复制的 `evals/http-search-v1/independent-final-signoff.json` 与 `.sha256` 经复核者确认byte-exact；33个签收源hash在最终检查时均未改变。
- 推荐纳仓的单文件已确认位于 `tests/test_search_review_independent.py`，无需再复制三份原始拆分测试。
- **阻断项：无。** 任一签收源文件继续修改均需重新核对相应hash和受影响验证；文档/任务/共享记忆登记不在该产品源码冻结范围内。

本结论仅批准本票有界候选检索及证据重验行为。`model_approval=false`、无答案门禁FAIL保持；没有生产库部署或真实用户数据/质量验收。验证点后发生的变更不能撤回已发送字节，未知租约可能持续至TTL，SIGKILL可能残留私有临时文件，均已按契约披露。

复核过程未修改仓库或basic-book、未提交Git、未读取密钥；所有复核者自写测试、日志、报告仅在 `/private/tmp/vka-dev009-review/`，纳仓由主执行。
