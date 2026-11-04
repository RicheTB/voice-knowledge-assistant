# 共享模块

v0.3.0（2026-11-04，Codex）：core/vka_core提供显式配置、noop QueueRepository、版本化SQL资源与vka-queue管理入口。导入包不读.env或发起网络；只有load_settings显式加载。

领域规则、契约、受控工具、Agent编排、检索、存储和评测仍待实现。共享接口由主Codex串行整合；不得并发修改同一范围。

DEV-002的队列Repository和SQL由Chandrasekhar子Agent实现，CLI/config由主Codex集成；精确调用ID/测试证据见任务票与basic-book开发参与记录。

DEV-003（v0.4.0）：text_import提供有界UTF-8/NFC导入及来源隔离ID；retrieval_eval/eval_cli提供版本化证据排名评分和词法smoke。不接PG/模型，不执行资料里的指令。

DEV-004（v0.5.0，2026-11-04，Codex）：model_assets提供有界本地文件验证（Linnaeus实现）；embedding_eval提供显式BGE-M3固定profile编码/排名/测量（主Codex实现）。NumPy/ONNX/tokenizers仅在显式创建编码器时导入，使用可选embedding依赖组。不是API默认模型接入或正式索引，真实成绩以DEV-004票为准。

DEV-005（v0.6.0，2026-11-04，Codex）：vector_store及独立vector_sql资源提供ready代次、facts/派生分离、profile/owner/scope/版本校验、CAS更新和软删除；Banach实现核心，主Codex实现vector_cli及实际向量闭环，Averroes独立复核。包不自动连接数据库，migrate与encode-eval都须显式执行。存储输入模型位于vector_store.py，EncodedCorpus交换格式位于vector_cli.py；当前没有HTTP/TS向量接口，不虚构Schema生成或业务active索引已完成。

DEV-006（v0.7.0，2026-11-04，Codex）：index_lifecycle/002迁移提供原子active指针、单调事实/索引版本及有界读者租约；index_cli由Sartre实现，主集成并由Mencius独立复核。vector_store增加代次快照、激活后幂等回执兼容及ready读锁；原001资源不改。无新增运行依赖，API/Worker仍未接业务索引。

DEV007 / v0.8.0（2026-11-04，Codex）：core增加import_jobs/import_cli/local_encoding及queue002；发行包带全部SQL资源，模型依赖仍独立embedding组。只在显式imports模式加载本地模型。bound IndexRepository仅复用本次ImportRepository连接，不全局替换连接或嵌套提交；业务正文/active/队列成功同事务。
