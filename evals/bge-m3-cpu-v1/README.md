# BGE-M3 本机CPU评测 v1

版本v0.2.0，2026-11-04，Codex。任务状态见[DEV-004](../../docs/tasks/DEV-004.md)。本目录保存跑分前冻结的计划、公开资产清单及已独立复算的真实结果；**无答案门禁仍FAIL，model_approval=false**。

## 真实结果与证据

`result.json`为本机真实推理；`resource-watch.json`绑定其SHA；`provenance.json`关联运行代码7a61864、7项文件hash和依赖锁；`recovery.json`记录同SHA权重分发恢复。旧`transfer-status.json`是失败历史，不代表当前资产状态。

15道有答案题Recall@5/@10均1.0，MRR均0.922222；5子集Recall均1.0，2道无答案题空结果率0。暖查询p95=0.14088975秒（17样本的最大值，不作总体统计推断），18段编码2.389119秒，峰值RSS1.593GiB、外部墙钟14.462074秒；资源门禁通过。主Codex运行，Averroes独立复算17题/170条score排序、hash/依赖/资源及全部7资产；未独立重跑推理或重算未保存的全量向量。

q10相关证据排名3、q15排名2；q03/q08/q12旧/新两段均召回，但旧记录排前，不保证生成答案的时效判断。纯dense固定top-k不拒答，q16/q17各返回10候选，整体预筛未通过。下一步隔离评测范围向量入库另验，真实主题和完整问答未验收。

## 固定输入与运行配置

| 项目 | 固定值 |
|---|---|
| 官方模型 | BAAI/bge-m3，revision `5617a9f61b028005a4858fdac845db406aefb181` |
| Profile | `bge-m3-5617a9f-onnx-fp32-cpu-v1` |
| 资产 | `assets.json`，SHA256 `f4579bbdb7975ed00c129827e5c7377d5678b1b088a50c79b14453cb2219de0b`，7文件共2,284,696,739字节 |
| 数据 | `../chinese-smoke-v3/dataset.json`，SHA256 `5d5dec6d1c9489eb9633785e419f86b4e8d059092f0212088f7790b099002e36`；3文档18证据17题 |
| 推理 | 官方ONNX FP32 dense；仅CPUExecutionProvider，batch=1，线程2/1；CLS+L2、1024维 |
| 内存选项 | ORT_ENABLE_BASIC；关闭prepacking、CPU arena和memory pattern；首次推理前确定 |
| 文本 | NFC/LF、不加query instruction、最多512tokens含特殊token、不截断；不测8192token能力 |
| 候选 | 每条证据独立编码；余弦排序取10，平分按证据ID；不加阈值或reranker |

原始官方LFS SHA256/Git blob SHA1记录在`download.json`；下载器验证后再由运行器按`assets.json`逐文件SHA256验证。不从文件名猜模型身份。缓存不可由其他进程并发改写；校验是当时字节验证，不保证模型后续加载期间的文件不可变。

## 复现命令

从仓库根运行。首次安装下载开源依赖，只有显式下载命令联网取模型；推理命令不联网、不外发合成题目、不读API key。模型缓存由使用者维护，下载器不覆盖已有文件、不自动接续来历不明的partial。

```sh
uv sync --locked --group embedding
uv run --locked --group embedding python scripts/download_bge_m3.py
# 只有全部资产通过校验后再执行；两输出必须是新文件
uv run --locked --group embedding python scripts/benchmark_bge_m3.py \
  --output evals/bge-m3-cpu-v1/result.json \
  --watch-output evals/bge-m3-cpu-v1/resource-watch.json
```

macOS watchdog使用本机`ps`及`sysctl vm.swapusage`；ps监控不可用则停止子进程并写失败回执，swap/disk观测异常仅记入`observation_errors`。直接调用`vka-embedding-eval`只有推理间隙预算检查，正式资源验收必须使用外部watchdog。采样间隔0.25秒，可能存在短暂超限，不承诺操作系统级硬配额。host swap是全机观察，不归因于模型进程。

下载器固定20分钟墙钟、8GiB剩余空间，失败不产生已验证模型。不要无限重试或改模型revision隐藏失败。原输出已存在，复跑需选择新的result/watch文件名，不覆盖历史。

本机下载解决记录：CLI未继承系统现有HTTP(S)代理，显式代理后HF持续吞吐仍慢。ModelScope的公开BAAI/bge-m3固定分发快照`e44369c5623cc146f016da906583db4ee0e3488d`提供同大小/同SHA的`onnx/model.onnx_data`；取得字节后仍以本目录冻结HF清单验证。下载源为`https://modelscope.cn/models/BAAI/bge-m3/resolve/e44369c5623cc146f016da906583db4ee0e3488d/onnx/model.onnx_data`。8路4MiB Range、20分钟总限、8GiB保留，完整恢复/组装/验证34.6908秒。标准下载器不自动切镜像；该路径是本次明确执行的同字节资产恢复，不是更换推理供应商。其他环境不要照抄本机代理端口，先核实自己的设置；不得以副本元数据替代本地完整SHA验证。

## 首次评分前的门禁

| 维度 | 通过条件 |
|---|---|
| 总体 | Recall@5 ≥0.90、MRR@5 ≥0.80、Recall@10 ≥0.95 |
| 子集 | single_hop/multi_evidence/negation/entity/mixed_language各Recall@5 ≥0.80，报告样本数 |
| 无答案 | 2题空结果率1.0；纯dense top-k没有拒答策略，预计不能通过，禁止在同题集上事后调阈值 |
| 资源 | 单进程RSS ≤4GiB、全流程 ≤600秒；18证据编码 ≤60秒且 ≥0.3段/秒；暖查询p95 ≤3秒 |
| 正式选型 | `model_approval=false`；另需真实主题评测，不能以合成smoke关闭C9/D1 |

子集有重叠，不能把各组计数相加当总题数。假编码器测试仅验证指标与回执逻辑；模型加载/推理若失败，只保存失败证据，不生成假Recall。历史结果不覆盖；修改题集或推理配置必须新建版本。默认API/Worker不加载模型，此票不建立PG业务索引，不评INT8、reranker、答案真实性或电费。

## 官方依据与版本

- [官方模型卡](https://huggingface.co/BAAI/bge-m3)、[固定版本资产](https://huggingface.co/BAAI/bge-m3/tree/5617a9f61b028005a4858fdac845db406aefb181)、[CLS pooling配置](https://huggingface.co/BAAI/bge-m3/blob/5617a9f61b028005a4858fdac845db406aefb181/1_Pooling/config.json)。
- [ONNX Runtime Python API](https://onnxruntime.ai/docs/api/python/api_summary.html)、[session配置键](https://github.com/microsoft/onnxruntime/blob/main/include/onnxruntime/core/session/onnxruntime_session_options_config_keys.h)。
- v0.1.0：首次记录固定profile、质量/资源门禁、复现与证据边界；真实运行仍待权重。
- v0.2.0：登记真实模型/资源结果、独立签收、同字节分发恢复及无答案缺口，保留冻结门槛与失败历史。
