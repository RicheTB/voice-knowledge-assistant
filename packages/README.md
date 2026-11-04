# 共享模块

v0.2.0（2026-11-04，Codex）：core/vka_core提供API/Worker共用的显式配置加载。导入包不读.env或发起网络；只有load_settings显式加载。

领域规则、契约、受控工具、Agent编排、检索、存储和评测仍待实现。共享接口由主Codex串行整合；不得并发修改同一范围。
