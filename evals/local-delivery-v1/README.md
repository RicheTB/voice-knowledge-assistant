# DEV015 本机交付与备份恢复证据

版本v1.0.0，2026-11-05。任务状态真源是[DEV015](../../docs/tasks/DEV-015.md)；使用入口为[本机手册](../../docs/LOCAL-RUNBOOK.md)与[MVP验收表](../../docs/MVP-ACCEPTANCE.md)。这是可追溯的试运行证据，不表示完整MVP或真实供应商质量已验收。

## 先读这些

|范围|入口|含义|
|---|---|---|
|最终主集成|[MAIN-FINAL](main/MAIN-FINAL.md)|最终源码上的85项定向测试、第七轮真实本机全链、真实BGE恢复重建；原SHA/失败与限制分列|
|A实现/两次返工|[F1/F2作者回执](backup-fixes/RECEIPT.md)、[F3作者回执](backup-f3/RECEIPT.md)|精确数值/catalog、内部约束trigger；正例通过、故障注入必须原生非零|
|A独立复验|[原独立报告](backup-review/REVIEW.md)、[F1/F2复验与F3发现](backup-review/REVIEW-final.md)|原失败保留；[F3最终复验](backup-review/REVIEW-final-f3.md)已通过，A/helper复核关闭|
|B原独立运行|[原报告](local-review/REVIEW.md)、[72终止失败](local-review/72-term-dump.json)|平台中断前的真实结果；不是最终源码通过报告，不重派被中断探针|
|B限定静态复核|[事务修复](local-static/REVIEW-format2-supplement-3d33dc7b.md)、[终止修复](local-static/REVIEW-termination-static.md)|独立只读源码/原件；未执行测试或控制进程；不签收所有动态中断窗口|
|源与原件身份|source-sha256.json、artifact-sha256.json|前者绑定当前代码输入，后者逐文件绑定原临时文件、字节数与SHA；每份历史报告仍只适用于其原源码|

## 验证边界

所有语料均为合成；PG/Redis/API均自有新建本机实例；BGE使用已有固定资产。没有用户真实数据、录音、外站抓取、DeepSeek调用或费用质量测量。恢复不抹平unknown预留，不自动外呼或解除hold；review-only是业务查询限制，不是PG只读事务。

主第七轮使用launcher95a4a0f7…、helper35522a14…；完整SHA见MAIN-FINAL。第五轮后纯格式变化有AST等价证明，第六轮终止处理改动和第七轮内部trigger改动均另起新根运行，禁止把旧通过挪到新源。原失败/原作者与复核者区别保留。源清单中的旧业务代码未重跑全量3393测试；本票针对新运维脚本执行85项及实际闭环。

主正常SIGTERM关停通过；旧dump期单次SIGTERM失败已修并通过确定性回归/独立静态复核，最终真实异常信号没有独立动态签收，重复取消/全部后代与异常时序也不声称保证。任务因此保持未完全关闭，不能因为正常路径通过改称所有恢复/生命周期门禁完成。

## 归档与复验

archive-policy.json记载精确白名单规则：只复制顶层报告/脚本、指定冻结源码和合成PG日志；排除PG数据、dump、api-token、text-model/local配置、passfile、模型/Web二进制与pytest工作目录。原件不同字节时归档脚本拒绝覆写。旧临时路径仅为溯源，不要求接任者拥有它们；共享原件在本目录。

模型/PG可执行依赖由本机手册另行准备。恢复演练脚本只接受新私有临时环境；报告路径必须未存在。不要对任何用户库套用故障注入，不把静态复核脚本当生产运维脚本。

在仓库根核验所有归档原件：

```sh
.venv/bin/python - <<'PY'
from pathlib import Path
import hashlib, json
base = Path('evals/local-delivery-v1')
for name, record in json.loads((base/'artifact-sha256.json').read_text()).items():
    data = (base/name).read_bytes()
    assert len(data) == record['bytes']
    assert hashlib.sha256(data).hexdigest() == record['sha256'], name
for name, record in json.loads((base/'source-sha256.json').read_text()).items():
    assert hashlib.sha256(Path(name).read_bytes()).hexdigest() == record['sha256'], name
print('artifact and source hashes verified')
PY
```

开发者完整调用ID、实际模型、角色/写集/返工/关闭见任务票及basic-book《开发者与任务参与记录》。GitHub引用写入已恢复：DEV012–014已合并，DEV015草稿PR13；main/github-publication-final.json保存发布时快照，后续头由PR13核验，不把草稿称已合并。

|版本|日期|作者|内容|
|---|---|---|---|
|v1.0.0|2026-11-05|Codex|归档DEV015实现/失败/返工/独立复核与主集成，绑定来源hash并保留试运行和动态中断限制|
