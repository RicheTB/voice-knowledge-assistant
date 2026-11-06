# DEV039 冻结前独立复核记录

依据 AGENTS v0.3.0、CONTRIBUTING、ARCHITECTURE、README、DEV-039 v0.1.0。票载基线 415d01f1789f1e0b2591c3d3cd00206432179282；依用户约束，未用 Git 核验。主作者持有服务、公共契约和主测写集，前端作者持有 UI 解码与显示写集；本复核只写本目录 reviewer-*。

已核对设计：两条来自不同 source_id、不同 chunk_id 的当次原文，归一化后引文有别，和引用精确位置是可机械核验的条件。possible_conflict 表示模型提出候选。题集 q08 的三、四月公告可同时为真；即使两个引用完全有效，服务也只能提示对照。资料更新会使原快照失效。保存结果须保留模型和实际用量，结果有效性也要在回放时复查；缺少 assessment 的历史状态另行兼容。

待作者冻结后，使用原 run-03 的 q08 行。不加载 SDK、PG、浏览器或旧套件。计划挑战同源换块、NFC/空白等价、两种无 assessment 的旧状态、新记录缺少 assessment/快照/模型/用量。回放用内存行驱动生产 snapshot、events 仓储和 SSE 处理器，尝试在两个 text 事件之间推进资料版本。SQL 写历史取 result["answer"]，事件触发器按 UTF-8 字节数分段；二者仅静读，不能代表实际事务验收。

冻结前静读发现当时的 possible_conflict 保存分支没有检查 model_id 和 usage，前端解码也允许空值。此项待冻结后以同一正常结果逐项置空验证。尚未执行探针。
