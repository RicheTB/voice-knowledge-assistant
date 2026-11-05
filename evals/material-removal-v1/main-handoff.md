# DEV021 主集成验收

2026-11-05，主Codex gpt-6-astra / 01a0c21b-9bf6-70d3-9896-385321ddb39e。运行时0.19.0，base79078dbed83528acedffea5310a00e4f0c54ad3c；任务状态真源docs/tasks/DEV-021.md。普通移除保留审计/原文/备份；不是物理隐私清除。

## 实际验证

|执行者|命令/证据|最终结果和边界|
|---|---|---|
|主|pytest tests/test_material_removal.py tests/test_workspace.py tests/test_workspace_independent.py；main-http-final.log|60通过（22新+38旧）；初58通过为换行校验前，不叠加|
|主|PYTEST_ADDOPTS过滤material_removal/workspace_pg/workspace_independent_pg，scripts/test_pg_queue.py；main-pg-final.log|16通过/424未选；重启稳定事件通过。10新PG包括原文审计保留、剩余重建、last empty、并发、范围、取消、遗留超界、摘要/显式记忆、拒复活|
|主|过滤migration_repeat_and_queue_resources，同一runner；main-migration.log|1通过/439未选，重复迁移及完整SQL列表含005，正常重启通过|
|Ampere|author-frontend.md/log|32新增前端、全273通过，typecheck/build；浏览器合成fetch另验证，非真实API|
|Dirac|reviewer/fix1-report.md|独立7真实PG、3前端探针、15选定HTTP通过；含旧001–004升级/重复005、原F1、采集迟到写回、运行中会话取消；集合与主/作者有重叠|
|主|uv build --wheel --offline；main-build.log/main-package.json|wheel0.19.0与3改动资源字节匹配，SHA1586f0e146b98652987ab3f983f446978ff4589dd27dbd93993ace08380912eb；不是全新安装验证|

主使用Ego技能、TaskSpace14、已存在Node24 dist，自建私有PG17.11 + 真实FastAPI/UI + 合成向量和文本，脚本scripts/chat_fixture.py --removals。流程：两来源检索→核验Redis原文→确认移除Redis→旧query/候选/resolve立即清空→剩余索引queued→fixture index命令从真实PG领取并发布合成向量→原版本GET显示ready→新检索仅synthetic-pg一条→创建空合成会话→确认移除→原history GET404。语义快照browser-rebuilding.txt、browser-ready.txt、browser-remaining.json、browser-conversation-removed.txt保留；截图/private/tmp/vka-dev021-conversation.png已查看无布局问题，临时非耐久产物。主浏览器没有在途收费调用场景，运行中删除另由Dirac真实PG验证。status明确SDK calls=0、spent/reserved/topic_spent/topic_reserved=0、grant=null。空间finish一次并关闭，fixture stdin stop正常退出，私有临时根清理。无真实外站、模型下载、新供应商或正式库。

## 原失败与修复

1. 主初PG8fixture错：误用不存在prepare_encoding，修为payload后14通过，再补2测试后最终16通过；原main-pg-initial.log保留。main-initial.log为原workspace38通过，非新功能证明。
2. Dirac首轮F1：普通导入可占remove候选key，导致墓碑事务回滚；新增SQL005独立映射，已占键时墓碑提交且不认领旧任务。原报告/1失败2通过日志保留；新7通过报告不覆盖旧。独立fix1第一轮6通过/1探针预期错误，按实际迟到finish抛not_found纠正后7通过。
3. Ampere初6前端测试文本匹配歧义修正；Dirac独立Vitest首次import路径不正确、零用例，后3通过；原日志均保留。
4. 主浏览器首次默认沙箱不能连接macOS服务，获准后同任务执行；等待synthetic-pg文本歧义和误把CSS传snapshot root、以及等待1条候选漏空格超时均属主定位错误，未重复发送移除。查看当前页面后按精确控件继续，最终检索为1 条候选证据。浏览器有更新提示，未升级。
5. uv lock --offline缺openai-agents缓存无法重新求解；依赖未变，只将uv.lock中本项目版本与pyproject同调为0.19.0（其他包未改）；离线wheel构建成功。首次ruff发现fixture两行超长，format后通过。

## 冻结与限制

最终38个Dirac fix1输入SHA与主工作树逐一一致，未新增实现变动。源码ruff及非日志diff检查通过；证据可能含原格式空白，不改写日志。新增queue005意味着旧迁移器拒绝未知版本；停API/全部Worker显式升级，回退保留兼容读取/关闭workspace入口并前向修复，不能删迁移或墓碑。前端恢复身份仅页面连接内存，刷新前需记下；不自动重发。

SQL错误仍为未知结果，应GET核对；完整数据库不可用时不可能承诺已提交删除。无全套3000测试、真实语义质量、外部费用、物理擦除或备份恢复完成声明。下一DEV022处理隐私清除/保留与恢复对账，连续计划M1–M9仍active。

最终Dirac已签收本票工程范围，报告reviewer/final-report.md与hash快照。随后仅更新DEV021票done/完整迁移参数与README当前状态，没有源码变化；独立复核者再次核对文档后封版。两成员正常完成后关闭。
