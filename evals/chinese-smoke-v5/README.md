# Chinese Smoke v5 — synthetic retrieval holdout

## Status and boundary

- **Status:** frozen after independent blind review.
- **Dataset SHA-256:** `29e0d71a4f76607640c41ec4c25a11a796dc924e508bda78fda87d2bc555ea9e`.
- **Purpose:** evaluate evidence retrieval labels and spans only. This dataset does **not** measure answer generation, refusal behavior, or whether a generated answer correctly declines an unanswerable question.
- **Data:** all names, organizations, places, devices, records, events, documents, and facts are invented for this dataset. No external source, real person, organization, or service is referenced.
- **Evaluation boundary:** this frozen set was used for one predeclared local retrieval diagnostic only. Do not fit a threshold or claim answer-generation/refusal quality from these rankings. No external provider, website, or network call was made; only already cached, fixed-hash local weights were used.

## Coverage

- 48 queries: 24 answerable and 24 unanswerable.
- Four independent fictional domains, each with 12 queries (6 answerable and 6 unanswerable), 2 documents, and 8 complete paragraph evidence units.
- Total corpus: 8 documents and 32 evidence units. Evidence spans use Python Unicode code-point offsets and quote the complete paragraph exactly.
- Every domain has six paired near-neighbor question slots: answerable `q01`–`q06` paired in order with unanswerable `q07`–`q12`. The unanswerable partner keeps the local entity/context while asking for a fact absent from all documents in that domain; several pairs swap a neighboring entity or relation to make the missing fact easy to confuse.
- Each domain includes two multi-evidence answerable questions (8 total), direct single-evidence questions, explicit negation, entity disambiguation, and one or more short mixed Chinese/English queries across the set.
- The tags `single_hop`, `multi_evidence`, `unanswerable`, `negation`, `entity`, and `mixed_language` follow the retrieval evaluator schema. `unanswerable` questions have no relevant evidence IDs; `multi_evidence` questions cite at least two evidence units.

## Stable domain prefixes

| Prefix | Fictional domain | Query IDs | Document IDs | Evidence IDs |
|---|---|---|---|---|
| `v5-a-*` | 雾铃温室站 | `v5-a-q01`–`v5-a-q12` | `v5-a-doc1`–`v5-a-doc2` | `v5-a-e1-01`–`v5-a-e2-04` |
| `v5-b-*` | 砾弦观测台 | `v5-b-q01`–`v5-b-q12` | `v5-b-doc1`–`v5-b-doc2` | `v5-b-e1-01`–`v5-b-e2-04` |
| `v5-c-*` | 雾荧织谱库 | `v5-c-q01`–`v5-c-q12` | `v5-c-doc1`–`v5-c-doc2` | `v5-c-e1-01`–`v5-c-e2-04` |
| `v5-d-*` | 澄棱水务试验岛 | `v5-d-q01`–`v5-d-q12` | `v5-d-doc1`–`v5-d-doc2` | `v5-d-e1-01`–`v5-d-e2-04` |

Pairing within each prefix: `q01↔q07`, `q02↔q08`, `q03↔q09`, `q04↔q10`, `q05↔q11`, `q06↔q12`. Pairing identifies authoring intent, not a score or a claim that the two questions have identical wording.

## Independent review and freeze

An independent reviewer verified that each positive label is fully supported by its cited passage(s), each negative fact is absent from every document in the same domain, the near-neighbor pairs are fair, and all spans/IDs/tags are valid. The reviewed dataset is frozen by SHA-256 below. Freeze approves this holdout for the predeclared diagnostic only; it does not approve a model or a production threshold.

### Review and freeze receipt

- Dataset author: Archimedes · gpt-6-luna · Codex subagent `01a2262b-cf5b-7620-8c84-208518017cac`.
- Independent reviewer: Aristotle · GPT-6 (self-reported; exact variant unavailable) · Codex subagent `01a22634-9d7f-7d62-b13d-b03912494f9a`; read-only, no ranking/model results viewed.
- First review found four P2 issues: three `d`-domain unanswerable questions were not near-neighbors of their positive partners, and `d-q05` conflated a route with a sampling label. The author revised only these four query texts. The reviewer rechecked all four changes: the two `d-q05` gold spans each support a necessary fact; the revised `d-q08`, `d-q09`, and `d-q11` facts remain absent from all eight domain evidence units; all four spans/tags/IDs remain valid. All four P2 findings closed; the reviewer supported freezing.
- Freeze time: 2026-11-29 07:36 UTC. Final `dataset.json` SHA-256: `29e0d71a4f76607640c41ec4c25a11a796dc924e508bda78fda87d2bc555ea9e`.
- Review used only the synthetic corpus. No ranker, model weights, network, or provider were used before freeze.

### Implementation/report follow-up review

- Bernoulli · GPT-6 (exact variant unavailable) · Codex subagent `01a22642-1098-7ae1-ba78-7bf2167ffb2a` independently rechecked the two report P3 fixes read-only: candidate/reranked stage reports and focused assertions include answerable-empty rate; the README distinguishes generic MRR `.80` from the stricter DEV-099 `.85` gate; the derived summary binds all three input hashes and keeps model approval false, threshold null, and answer abstention not measured.
- Final review found P0–P3 = 0. The reviewer did not edit files or run commands. Codex separately reran only `tests/test_dev099_retrieval_holdout.py` after these changes: 2 passed; Ruff lint, focused format check, summary hash verification, and `git diff --check` passed. No model was rerun.

## Predeclared diagnostic result

The DEV-099 gate was fixed before v5 rankings were produced: answerable Recall@5 ≥ 0.90, MRR@5 ≥ 0.85, and answerable candidate-empty rate = 0. Passing these conditions only supports candidate retrieval on this synthetic set. Score separation is diagnostic only; a separated range would require a new confirmatory set before any threshold consideration.

|Candidate|Recall@5|Recall@10|MRR@5|Answerable empty|Unanswerable candidate empty|DEV-099 retrieval gate|
|---|---:|---:|---:|---:|---:|---|
|Character bigram baseline|1.0000|—|0.9792|0/24|0/24|Pass on this set only|
|BGE-small candidate|1.0000|1.0000|1.0000|0/24|0/24|Pass on this set only|
|BGE-small + reranker|1.0000|1.0000|1.0000|0/24|0/24|Pass on this set only|

The baseline CLI's generic `retrieval-prescreen-v2` reports an MRR minimum of 0.80. That screen is looser than DEV-099's separately predeclared MRR minimum of 0.85; the baseline's measured MRR is 0.9792, so it passes both. The DEV-099 gate remains the acceptance criterion for this diagnostic.

The model candidate report marks `model_approval=false` and `answerability_threshold=null`. All three exploratory score ranges overlap between answerable and unanswerable queries: BGE-small top-1 cosine is 0.547076–0.802994 vs 0.471776–0.766984; reranker raw logit is 4.512012–10.185516 vs -3.972625–8.092647; top-1/top-2 logit gap is 0.081210–12.399773 vs 0.173914–7.729888. No threshold is supported by this result. Candidate-empty rate is a retrieval state, not a measure of generated-answer refusal. Answer faithfulness, generated citation quality, actual user-topic quality, model latency in product traffic, and provider cost remain not measured.

The BGE-small revision is `7999e1d3359715c523056ef9478215996d62a620`, with weight SHA-256 `354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026`. The reranker revision is `2cfc18c9415c912f9d8155881c133215df768a70`, with ONNX SHA-256 `15b9a8c3da82eddf263df571281166e00e9308fe19d077084b642ebfcaf06d2b`. Assets were already cached and locally verified; the run completed in 12.575s with watchdog sampled peak RSS 2,376,728,576 bytes and evaluator peak RSS 2,387,329,024 bytes. Disk free decreased from 6,613,618,688 to 5,534,261,248 bytes and remained above the 5 GiB minimum.

- Character-bigram report: `baseline.json`, SHA-256 `bd75eb1c246a57b2e32791d719fcd081026ee0f14abb37784563cbc768e3d878`.
- Fixed-model result: `bge-small-reranker-result.json`, SHA-256 `579a4cdb1121865e153873530cd431f9342ae613e56f0c186125e7d39bfee066`.
- Watchdog receipt: `bge-small-reranker-watch.json`, SHA-256 `85d831979e4a64610ee81d8106f18feef2476a16092e463d8fd18427980031fe`; it binds the result SHA above and completed with exit code 0.
- Derived gate summary: `retrieval-summary.json`, SHA-256 `af3abf81d3629a10181007c16d328f084a969ba5432083d6a615309ec55070ae`. It derives empty-list counts from the persisted rankings and frozen labels, binds the dataset/result/baseline hashes, and does not load or rerun a model.
