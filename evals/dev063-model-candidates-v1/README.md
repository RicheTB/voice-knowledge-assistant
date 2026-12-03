# DEV-063：检索候选模型对照

版本 v0.6.5；2026-11-28。**状态：v3历史对照与DEV-079的v4 BGE-small/reranker诊断均已运行；候选拒答门禁未通过，生产模型仍未审批。** 仅用冻结合成题集，不触碰生产模型默认值。

## 目的与输入

比较以下本机 CPU 路径，避免把模型体积、粗排漏召回、精排效果与无答案判断混为一谈：

1. 已完成的 BGE-M3 FP32 历史基线 `evals/bge-m3-cpu-v1/result.json`，只读取，不重复推理。
2. 同一 BGE-M3 固定revision动态 per-channel QInt8 ONNX 派生版本。
3. `bge-small-zh-v1.5` CLS/L2粗排取Top-10，再用 `bge-reranker-base` ONNX只重排这10条。

题集固定为 `evals/chinese-smoke-v3/dataset.json`，SHA256 `5d5dec6d1c9489eb9633785e419f86b4e8d059092f0212088f7790b099002e36`。不覆盖FP32历史结果；各候选拥有独立profile及向量空间。模型权重不提交。

## 资产来源与授权边界

候选权重使用既有授权下载的 Hugging Face 固定revision资产；本次评测环境另从PyPI下载锁定的推理依赖wheel。不把题集、查询、用户资料或任何回答发送到外部。推理子进程强制离线、无供应商调用、无费用；未做系统级网络抓包，不能据此声称机器层零网络。下载器固定模型清单SHA、仓库、revision、文件白名单、官方size及Git/LFS hash；下载前预留5GiB加本轮全部文件体积，执行期间每0.25秒监控磁盘、进程RSS与15分钟总时限。候选文件总量不得超过2GiB。

固定资产清单见 [`model-assets.json`](model-assets.json)。小模型查询instruction按官方模型卡建议，只加在query、不加在passage；若需要比较有/无instruction，必须另开冻结评测，不得混合该结果。

大权重由 `scripts/download_dev063_models.py` 以固定revision的1 MiB HTTP Range分块下载，最多32并发；逐块核对HTTP 206、精确`Content-Range`及长度，完成后核对每个文件的size、SHA-256与Git blob SHA。非权重配置/tokenizer文件仍通过固定revision的Hugging Face snapshot接口获取。监督器保留900秒、RSS 2 GiB和至少5 GiB剩余空间门禁；本轮两个模型资产共1,231,006,038 bytes。权重残片使用flock和归属标记，只有归属与固定manifest/revision/path完全相符时才允许重试清理；标记先完整写入临时文件再原子发布。下载失败不会覆盖未知或不属于本任务的文件。

watchdog对已存在的缓存目录采样其实际所在卷；仅在目标目录尚不存在时回退采样其父目录。已存在的Hugging Face权重符号链接只在目标文件size、SHA-256及Git blob SHA都符合固定manifest时复用；错误或断链保留原样并拒绝覆盖。

DEV-079在冻结v4上使用这些固定资产完成了BGE-small与reranker的额外诊断，收据、分组原始分数范围和拒答门槛结论见[v4评测记录](../chinese-smoke-v4/README.md)。它没有改动此处的v3历史结果，也没有批准生产使用。

选择 `bge-reranker-base` 是受磁盘预算约束的轻量首候选：其官方模型卡标注中英；更大的v2-m3约2.27GB，且标为多语言，当前不下载。该决定不等于生产选型或其质量优于/劣于v2-m3。

## 已完成的实测与未完成项

| 路径 | Recall@5 | Recall@10 | MRR@5 | 无答案空结果 | 状态 |
|---|---:|---:|---:|---:|---|
| BGE-M3 FP32历史基线 | 1.0000 | 1.0000 | 0.9222 | 0/2 | 复用既有报告，未重跑 |
| BGE-small粗排 | 1.0000 | 1.0000 | 0.9556 | 0/2 | 本机权重实测 |
| BGE-small + reranker-base | 1.0000 | 1.0000 | 1.0000 | 0/2 | 本机权重实测 |
| BGE-M3 INT8 | 1.0000 | 1.0000 | 0.8889 | 0/2 | 实际本机ONNX CPU推理；no-answer门禁失败，未批准生产使用 |

small + reranker在Apple M4 arm64 CPU上耗时17.08秒，watchdog采样峰值RSS为2,335,686,656 bytes（约2.18 GiB）。粗排evidence/query编码总计0.282秒，17个query的rerank总计2.436秒、p95为0.196秒。small与reranker加载分别约10.44秒和2.35秒。完整ID排序和模型收据见`small-reranker-result.json`与`small-reranker-watch.json`；watchdog回执绑定结果SHA256 `d99c6c19ce70ecd736aa6d1e8f6c36a3cd0d0561a7512e4b38207c4a96d837f2`。

这次实测时下载器已逐文件校验固定manifest，但评测器尚未在加载前再次校验全部tokenizer/config文件，结果也只记录两个权重文件的hash。现有指标保留为当时实际跑出的原始收据，不补写成新版本格式；当前评测代码已改为每次离线加载前复核完整快照并将全部文件hash写入新结果。要获得符合新收据格式的重跑结果，需等磁盘满足门槛后再跑small+reranker；本轮未重复加载模型。

17条冻结合成题不能说明真实主题表现。三条可运行路径的两条无答案题都返回候选，所以T-031继续未通过；reranker不是拒答阈值。结果没有批准模型，也没有切换生产默认，当前BGE-M3 FP32仍为生产基线。

INT8转换报告`bge-m3-int8-quantization.json`记录了源与派生manifest SHA、资产体积及转换资源。原转换得到587,023,534 bytes（约缩小74.3%），但采样RSS到7,193,755,648 bytes，之后系统出现明显swap/磁盘压力；该历史转换只做了5GiB预检，未连续监控磁盘，RSS门限为8GiB。量化器后来修正为4GiB采样RSS上限、启动前需至少9GiB余量、每0.1秒检查且始终保留5GiB、聚合产物上限2GiB；本轮没有重跑量化器，而是复用已存在候选。候选六个文件的size/SHA均匹配manifest，并在2026-11-27 05:16 UTC通过9GiB预检后完成实际INT8推理。watchdog运行4.256秒、采样峰值RSS 1,689,976,832 bytes，运行前/后磁盘余量分别为10,997,776,384/10,996,584,448 bytes。该次结果提供了INT8质量与延迟指标；此前5.6GiB门槛不足是历史停点，不再是当前推理评测状态。FP32/INT8 profile ID、精度与资产manifest SHA仍固定配对，不能把FP32文件标成INT8。

模型文件来自此前固定revision的公开Hugging Face资产；本次为环境安装从PyPI下载锁定运行依赖。推理进程强制离线、本机CPU执行且provider_inference_calls=0。无系统级网络审计，故不宣称系统层零网络请求；未向模型provider发送合成查询、答案或用户资料，不访问真实研究网站，不产生费用。

## 本机运行

INT8-only复现使用 [`requirements-int8.txt`](requirements-int8.txt) 中的锁定运行依赖子集，避免安装small/reranker路径不需要的PyTorch。该次安装从PyPI下载锁定wheel；推理子进程设置HF_HUB_OFFLINE/TRANSFORMERS_OFFLINE并调用本机ONNX CPU，provider_inference_calls=0。未进行系统级抓包/网络审计，不据此声称系统层零网络；没有把题集/查询/用户内容发送给模型provider。

从仓库根目录执行；模型环境放在仓库外，避免改变产品运行依赖：

```sh
uv venv --python 3.11 /private/tmp/dev063-model-env
uv pip install --no-cache --python /private/tmp/dev063-model-env/bin/python \
  -r evals/dev063-model-candidates-v1/requirements.txt
PYTHONPATH="$PWD/packages/core" /private/tmp/dev063-model-env/bin/python \
  scripts/download_dev063_models.py --cache-dir /private/tmp/dev063-hf-cache
```

下载校验通过后，使用外部watchdog运行small+reranker（它禁止网络、最多600秒、每0.1秒采样RSS并检查磁盘；进程峰值RSS不得超过4GiB，磁盘至少保留5GiB）：

```sh
/private/tmp/dev063-model-env/bin/python scripts/watch_dev063_candidate.py \
  --cache-dir /private/tmp/dev063-hf-cache \
  --output evals/dev063-model-candidates-v1/small-reranker-result.json \
  --watch-output evals/dev063-model-candidates-v1/small-reranker-watch.json
```

INT8量化输入必须指向此前按既有资产manifest校验的本地BGE-M3 FP32权重；输出根目录与manifest必须是新路径。若ONNX外部数据有多个硬链接，先在APFS上建立独立的copy-on-write克隆，避免量化器把合法共享文件误判为危险外部权重：

```sh
mkdir -p /private/tmp/dev063-m3-source/onnx
VKA_DEV063_FP32_ROOT=/path/to/models/bge-m3-5617a9f
cp -c "$VKA_DEV063_FP32_ROOT"/onnx/Constant_7_attr__value \
  "$VKA_DEV063_FP32_ROOT"/onnx/config.json \
  "$VKA_DEV063_FP32_ROOT"/onnx/model.onnx \
  "$VKA_DEV063_FP32_ROOT"/onnx/model.onnx_data \
  "$VKA_DEV063_FP32_ROOT"/onnx/special_tokens_map.json \
  "$VKA_DEV063_FP32_ROOT"/onnx/tokenizer.json \
  "$VKA_DEV063_FP32_ROOT"/onnx/tokenizer_config.json \
  /private/tmp/dev063-m3-source/onnx
```

使用新克隆根目录运行 `scripts/quantize_bge_m3_int8.py`。量化器要求启动前至少9GiB可用空间（5GiB保留+4GiB RSS峰值缓冲），执行中每0.1秒检查并在剩余空间低于5GiB或采样RSS超过4GiB时停止，单个及聚合产物都不能超过2GiB。完成后将manifest SHA与回执填入报告。仅运行INT8时，可新建Python 3.11环境并安装精简锁定依赖：

```sh
uv venv --python 3.11 /private/tmp/dev063-int8-env
uv pip install --no-cache --python /private/tmp/dev063-int8-env/bin/python \
  -r evals/dev063-model-candidates-v1/requirements-int8.txt
```

INT8推理需由专用模式启动：

```sh
PYTHONPATH="$PWD/packages/core" /path/to/python scripts/watch_dev063_candidate.py \
  --bge-m3-int8 \
  --model-root /private/tmp/dev063-bge-m3-int8 \
  --assets evals/dev063-model-candidates-v1/bge-m3-int8-assets.json \
  --output evals/dev063-model-candidates-v1/bge-m3-int8-result.json \
  --watch-output evals/dev063-model-candidates-v1/bge-m3-int8-watch.json
```

该模式要求至少9GiB可用磁盘空间，固定使用INT8 profile ID/精度/manifest SHA，强制离线，且由watchdog持续监控RSS、磁盘和600秒总时限。未生成watchdog回执前不得记录INT8评测指标。

## 指标与结论限制

- 粗排、精排分别报告 Recall@5/10、MRR@5、无答案空结果率、权重字节、冷加载、暖编码/精排延迟与进程RSS。查询数仅17，延迟样本不作总体统计推断。
- Reranker只重排粗排已返回的候选；它无法找回粗排Top-10之外的gold证据。
- reranker分数只用于候选相对排序，不是概率或可答性分数。无答案题依然返回候选时，不能声称T-031通过。
- synthetic-scenarios和chinese-smoke-v3只能用于工程比较；不证明真实主题泛化、答案忠实性、引用正确性或用户验收。`model_approval`恒为`false`。
- 无论候选结果如何，FP32仍为生产基线；升级需新的实施任务与评审。

## 版本记录

|版本|日期|修改者|内容|
|---|---|---|---|
|v0.1.0|2026-11-27|Codex|建立候选模型离线评测说明、固定数据/权重边界、资源限制与复现命令；真实评测待执行。|
|v0.2.0|2026-11-27|Codex · gpt-6-luna；Popper · gpt-6.2-sol；Boole · gpt-6-luna（独立复核回执待补）|记录small+reranker真实本机实测、INT8转换与资源压力；加强量化资源门禁。INT8推理、模型审批和T-031仍未完成。|
|v0.3.0|2026-11-27|Codex · gpt-6-luna；Boole · GPT-6 (Codex，独立复核)|修复FP32/INT8 profile错标、补齐推理前全文件hash复核与下载超时/磁盘守卫，量化器限9GiB预检/4GiB RSS/2GiB聚合输出，watchdog校验高水位。真实模型运行不重复；新格式报告与INT8推理仍待资源满足。|
|v0.4.0|2026-11-27|Codex · gpt-6-luna；Boole · GPT-6 (Codex，第四轮复核)|直接INT8评测入口执行9GiB预检和推理期间磁盘检查；旧入口拒绝INT8；修复量化器预检异常时子进程泄漏；拒绝布尔RSS高水位。56项唯一定向回归、Ruff/compileall/diff通过；当前约5.6GiB空间、约6.15GiB下载预检与9GiB INT8门槛一致。|
|v0.5.0|2026-11-27|Codex · gpt-6-luna；Boole · GPT-6 (Codex，第四轮终审)|P0–P3=0，无回归；56项唯一相关回归和静态检查通过。原small+reranker与INT8推理状态不变，未批准生产模型切换。|
|v0.6.0|2026-11-27|Codex · gpt-6-luna|完成BGE-M3 INT8本机离线评测，记录题集/profile/manifest、排名、时延和RSS；无答案筛选未过、model_approval=false，生产FP32保持不变。|
|v0.6.1|2026-11-27|Codex · gpt-6-luna；Carson · gpt-6-luna（只读复核）|收口评测报告的P2状态过时与P3网络审计证据边界；未改动推理结果或模型决策。|
|v0.6.2|2026-11-27|Codex · gpt-6-luna|明确INT8结果复用了先前生成的候选、没有重跑量化器；保留历史转换回执，并新增与实际评测环境一致的锁定依赖清单。|
|v0.6.3|2026-11-27|Codex · gpt-6-luna；Mendel · gpt-6-luna；Harvey · gpt-6-luna；Bohr · gpt-6-luna|记录固定revision并行Range下载、归属标记原子发布与DEV-079 v4诊断；T-031仍未通过，生产模型审批保持关闭。|
|v0.6.4|2026-11-28|Codex · gpt-6-luna；McClintock · gpt-6-luna（最终只读复核中）|补缓存卷磁盘监控、只复用完整校验通过的HF权重符号链接；43项相关回归及静态检查通过，候选拒答门槛仍未通过。|
|v0.6.5|2026-11-28|Codex · gpt-6-luna；McClintock · gpt-6-luna（最终独立复核）|终审P0–P3=0，确认下载器恢复/缓存兼容边界和脱敏回归；T-031拒答门禁仍失败，不批准模型切换。|
