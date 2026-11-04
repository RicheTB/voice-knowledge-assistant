# 共享模块

v0.3.0（2026-11-04，Codex）：core/vka_core提供显式配置、noop QueueRepository、版本化SQL资源与vka-queue管理入口。导入包不读.env或发起网络；只有load_settings显式加载。

领域规则、契约、受控工具、Agent编排、检索、存储和评测仍待实现。共享接口由主Codex串行整合；不得并发修改同一范围。

DEV-002的队列Repository和SQL由Chandrasekhar子Agent实现，CLI/config由主Codex集成；精确调用ID/测试证据见任务票与basic-book开发参与记录。

DEV-003（v0.4.0）：text_import提供有界UTF-8/NFC导入及来源隔离ID；retrieval_eval/eval_cli提供版本化证据排名评分和词法smoke。不接PG/模型，不执行资料里的指令。

DEV-004（v0.5.0，2026-11-04，Codex）：model_assets提供有界本地文件验证（Linnaeus实现）；embedding_eval提供显式BGE-M3固定profile编码/排名/测量（主Codex实现）。NumPy/ONNX/tokenizers仅在显式创建编码器时导入，使用可选embedding依赖组。不是API默认模型接入或正式索引，真实成绩以DEV-004票为准。
