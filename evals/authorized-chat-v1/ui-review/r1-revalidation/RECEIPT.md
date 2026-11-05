# DEV013-C UI-R1 增量独立签收

**结论：UI-R1/P1 关闭；本人的前端复核工作完成。** 仅针对下列冻结源码及本次合成/jsdom独立回归范围签收，不代替整个DEV013验收或Meitner的后端R4/PG复核。

## 前后冻结版本

已从仓库重新独立复制源码到本目录 client/，核对用户给定hash与Tesla更新manifest全匹配。与本人上轮冻结快照相比，整个client源码仅有这两文件变化；其他client文件、package.json和package-lock.json均未变。测试后源码hash再次核对，零漂移。

| 文件 | 修复前 SHA256 | 本次签收 SHA256 |
|---|---|---|
| apps/client/src/chat.test.tsx | `5532757b3a1f30c275bcbcb720b8a1558d4eb1cb5ec7c8c5530401329f753d76` | `3807fb0d3d042d941e7bca916869e488c8ff9f2a2dd19ea735f49e4d7b29cddf` |
| apps/client/src/ChatPanel.tsx | `22d3d1c737329d8c6bde921f26303b574b01f7e8379073467795dfb446060855` | `bc1c1f34ca3192cb40a7f18698af8b0ea148651b0e3bbc685b3429946e20476a` |

修复把关联从单独response_id改成{key,responseId}。建立新POST key、按key恢复和编辑恢复目标时清掉旧关联；回执使用请求捕获的key，已换key的迟到结果忽略。只有匹配当前key和response_id的关联能够更新pending/remember，核验旧历史回答不再解锁另一笔未知提交。未发现通过禁用全部正常恢复来绕过问题；按原B key核验后仍可正常解锁。

## 本人实际重跑

| 项目 | Pass | Fail | Skip |
|---|---:|---:|---:|
| 原UI-R1严格探针，原样复制并按名称筛选 | 1 | 0 | 20（仅筛选未执行） |
| 完整当前作者前端测试 | 71 | 0 | 0 |
| **完整原独立前端集** | **23** | **0** | **0** |
| 上述两集同次组合运行 | 94 | 0 | 0 |
| 新R4真实路由序列化对照（ASGI+合成存储） | 3 | 0 | 0 |

组合运行覆盖全部12个测试文件；不将单例重复运行叠加为新增覆盖。TypeScript检查及npm run build实际通过；Vite8.3.5、32模块，产物index-Yqg7DzO9.js / index-FStC1zw1.css，与作者冻结构建名一致，产物仅在临时副本。

原失败探针本体没有修改，复制前后SHA256一致（probe-copy-hashes.json）。修复前观测wronglyUnlocked=true / POST=3 / uniqueKey=3；**本次原严格探针观测wronglyUnlocked=false / POST=2 / uniqueKey=2**，见original-r1.txt、r1-observation.json。严格断言依旧是false与2，未改成宽松结果。

完整独立集23项包括：原连续成功A→未知B→核验A；终态GET等待期间切topic/logout/cancel/recover的迟到正文隔离；snapshot过期409清除回答与审计正文；SSE重复、序列/批次缺口、缺尾、虚拟30秒关闭及不自动重POST/重连；逐字节中文/emoji；已有profile_memory授权仍默认不勾选/预算空；Storage私有数据零读写；个人记忆写入迟到时切范围/退出隔离；unknown不伪退款和精确金额。当前作者71项也包括本轮新增的跨视图B锁保留、只读原key、直接form submit阻止第三POST、只有原B key恢复后才解锁，以及手动换恢复key→404→旧A不解锁的回归。

## R4新路由的窄范围序列化对照

用户补充后，另建test_api_wire_r4.py，没有覆盖原test_api_wire.py或任何旧wire夹具。当前真实chat_routes SHA256：

`48b19d16ccf2196e3a37ade3fd18edd9d48bae88add87e135cbc787aef1c489b`

合成存储显式接受最后positional limit，并断言limit==1，每次至多返回一条，不忽略limit、不继续返回整页。实际路由经ASGI/StreamingResponse输出，断言：
- 存储读取游标/limit严格为(0,1)、(0,1)、(1,1)、(2,1)，验证预检不复用、后续逐条读取。
- 输出事件id恰好1、2、3，全部事件字典与持久序列逐项相等，连续、无重复、无缺口，保留并加强gapless断言。
- 成功SSE字节与原夹具**逐字节完全相同**，snapshot JSON相同；原前端字节消费测试继续适用于此成功输出。
- comment-only有界EOF仍无伪terminal，非法cursor仍在SSE响应头之前返回409。断言默认STREAM_SECONDS=30，测试将墙钟窗口临时缩短为.025秒；前端30秒用虚拟时钟，不声称真实等待30秒。

准确新旧路由hash、wire hash及对照在r4-wire-comparison.json。没有重做/签收真实PG、网络背压下撤权或Meitner权限复核；此处只证明新路由单条读取下的序列化与前端协议兼容。

## 证据保全与边界

上轮REVIEW.md、失败日志、JSON、原探针等34个已记录旧证据逐个SHA256比较无变化，见original-evidence-before/after.json。SDK两文件hash仍为旧冻结值，仅核对hash，未改动、未重跑SDK。未改仓库源码、Git/BM/config/dependencies；无安装、外网或真实provider。副本node_modules顶层自有、现有包逐项链接，Vite缓存和构建都落本临时目录。

所有精确命令、cwd、退出码、前后hash、探针复制hash见execution-receipt.json；原件仍在父目录，新增回执全部在r1-revalidation/。未跑浏览器/CSP/窄屏/辅助技术、真实PG/API端到端、SDK或真实账单。后端R4余项由主与Meitner负责；本人的UI-R1已闭环。
