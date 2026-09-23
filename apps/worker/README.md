# 后台 Worker

规划为独立Python进程，承载 Planner、Quality、Knowledge Organizer。此目录没有运行代码或依赖。

处理PG持久队列、采集、质量校验、整理及索引。任务领取、租约/fencing、幂等提交、重试、取消与恢复须按主稿逐项实现和测试；尚未实现任务队列。
