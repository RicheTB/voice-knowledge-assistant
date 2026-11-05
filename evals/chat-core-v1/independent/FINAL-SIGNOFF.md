# DEV012 最终独立冻结签收

结论：**可发布 DEV012 / 0.13.0 的限定交付范围**。已发现的R1/P1、R2/P2、R3/P1及工具R4/P2均已关闭；当前审查范围没有未关闭P1/P2。
本签收覆盖证据问答核心、PG对话/显式记忆、真实SDK适配器及本机管理CLI，不代表完整夜间MVP、网页外发准入/费用账本/流恢复，或真实DeepSeek回答质量已经验收。

## 冻结对象（本复核者实际读取和计算）

- `evals/chat-core-v1/final-source-sha256.json`：**126/126逐项匹配**，检查期间清单不变。
- 清单SHA256：`7bed77828a099aab10a05a7d8bd358a81cdf991d267c7a1a23474b31ec16e372`。
- 与上一冻结比较，仅`scripts/verify_chat_package.py`改变，其余125项不变；产品代码无漂移。
- 校验脚本新SHA256：`8c8262426e1d2fa72264c2ec5832f95d11f82d2b2ee466dc0ad3befbc7d17f64`。
- wheel SHA256：`bafdebb15ea2ce323c7c88a474412084d863e5bdfd41e3c85a28e51b49033d0c`。
- 本复核者直接读取wheel ZIP、未导入源码：**41项Python/SQL资源**与冻结源码及新安装回执完全一致。
- SDK源码/SDK测试hash与独立canonical 156通过时一致；问答/存储/契约/迁移hash与独立R123真实PG45通过时一致。
- 冻结核对回执：`final-freeze-receipt.json`。可复现只读核验命令：

```sh
env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 \
 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B \
 /private/tmp/vka-dev012-review/verify_final_freeze.py
```

## 本复核者亲自执行的测试（分阶段，不能相加当作独立总数）

|阶段|实际结果|说明|
|初轮核心及PG竞态|离线274通过/3失败；PG41通过/4失败|原始失败保留，分别确认R1、R2、R3|
|R123修复后原集合|277 passed；45 passed|原断言未放宽；PG为自建Unix-socket-only集群，实际SDK+MockTransport、合成向量，含聊天真实重启|
|新增取消清理语义|2 passed|重复取消期间保留slot；不清理其他写者的幂等响应|
|最终canonical/nonthinking SDK+CLI|156 passed|132仓库SDK+12独立SDK+5独立CLI+7仓库CLI，真实SDK链路，网络与默认传输被禁止|
|纳入仓库后的离线探针|13 passed in 0.25s|核实新模块导入/收集可执行|

阶段原始日志、执行命令、前后SHA均保存在相应`*-receipt.json`和`*-review.txt`；见`REVIEW-FIX-R123.md`、`REVIEW-SDK-CANONICAL.md`。修复前失败未被覆盖。

## 导入探针未弱化

`tests/test_chat_independent_core.py`、`tests/test_chat_cancel_settle.py`、`tests/integration/test_chat_independent_pg.py`与原件分别做AST比较：去掉顶层import后**三个AST完全相同**。导入差异只有模块重命名、排序和fixture显式再导出，已人工核对。
因此13项离线和4项PG的断言、参数、Event同步栅栏、取消处理顺序及finally清理均保持原意。主PG helper仍使用真实SearchService/SDK，wire精确断言更新为canonical路径并新增thinking disabled；没有替换成fake Runner。
证据：`imported-probe-comparison.json`、`imported-offline-review.txt`。本轮未重复执行导入后的4项PG；此前原件已独立通过，当前AST一致且主最终PG实际通过。

## R4工具问题及关闭归属

原`scripts/verify_chat_package.py`继承PYTHONPATH而未断言模块根目录，资源哈希可误比较仓库源码。此项是静态P2；另实际运行了无网络的解释器导入解析演示，三个模块确实会从指定源码路径载入。没有声称亲自运行过损坏wheel的全脚本假阳性。
原演示与命令：`package-path-isolation-receipt.json`。

修复后静态确认：子进程只继承PATH/SYSTEMROOT；明确禁用用户site与字节码，UV_OFFLINE=1；资源检查子解释器使用-I；三个模块路径均resolve并检查属于本次sys.prefix，之后才比较全部资源hash。原污染路径被关闭。
主在故意设置PYTHONPATH为三源码根的环境亲跑修复工具，`package-isolated.txt`与`package-verification-isolated.json`为passed、isolated_import_origins_verified=true；本复核者已读取核对，且其41资源hash与直接读wheel得到的hash相同。
新安装回执SHA256：`561dcc51833ae1415446be253c56a905d875731caaceb0da9610cd2a1fce60c0`。
**R4关闭依据是独立静态复核 + 主作者污染环境实测 + 独立wheel字节核对；不冒称本复核者亲跑包安装脚本。**

## 已读取但未由本复核者重跑

- 主最终全离线：`offline-final.txt`，2067 passed in22.76s。
- 主最终整套PG：`pg-final.txt`，209 passed / 4 skipped in57.32s；4项是专用Redis socket显式skip，不记为通过。
- 主额外聊天重启：`pg-chat-restart.txt`，1 passed / 35 deselected。
- 修复后的隔离wheel安装、9 CLI帮助、API loopback与关闭、恶意PYTHONPATH环境：主实际执行，本复核者只静态审脚本、读取回执并直接校验wheel41资源。
- 未做真实DeepSeek请求、远端端点兼容性/模型质量验收、未访问已有DB、未执行本票之外的业务授权或完整MVP验收。

最终签收不扩展本票边界。后票仍须持久化dispatch admission与授权/预算/unknown账本；已修复的后置重读不冒称原子外发撤权。若产品/测试/脚本冻结清单再变化，应重新绑定相关验证；仅追加任务/文档/回执不改变本次代码冻结结论。
