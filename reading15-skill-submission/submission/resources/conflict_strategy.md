# 冲突与合并策略

1. **源内冲突**：同一论文内自相矛盾的说法，保留两条 edge（`contradicts`），在 conditions 注明，不得擅自删除一条。
2. **跨篇冲突**：两篇论文对同一对象/关系给出矛盾结论，保留各自 edge 与 source_id，alignment.kind=conflict，不得合成一个结论。
3. **数值结果不跨篇合成**：两篇论文的样本、条件、数值结果不同时，不合并成一个数值，各自保留 source 与条件。
4. **方法/材料术语相同 ≠ 同一物理对象**：`使用相同通用方法术语` 不代表使用相同样品/模型实例/数据集，除非原文明确指同一对象，否则判 distinct。
5. **同一篇的多文件格式不算跨篇证据**：仅同篇的 JSON/Markdown/XML 副本不能作为对齐证据，必须引用另一篇的段落。
6. **情境层隔离（v1.2.0）**：`study`/`dataset`/`value`（vocab.json `layers.source_scoped`）绑定单篇实验情境，**跨篇 `same_as` 一律拒绝**，check 记 `source_scoped_cross_paper_same_as`。两篇论文各自报告的数值（如都报 "71%"）、各自的数据集/实验设置不是同一对象，只能 `distinct`/`conflict`。

## 处置记录

所有合并/冲突/不合并判定写入 `graph.alignments[]`，含 node_a、node_b、kind、basis、evidence；否则判定不可复核。

**跨篇合并（same_as 且两端属不同论文）必须额外携带**：
- `merge_rationale`：显式理由——引原文（哪句、为何指向同一对象），不许只写"名称相同"；
- `evidence`：`{quote, source_id, paragraph_id}` 完整记录，quote 必须逐字通过段落级校验。

缺一，check 判 `missing_merge_rationale` / `missing_merge_evidence` 并进入 missing_information。情境层实体即使带齐这两项也一律拒绝合并（见第 6 条）。

## 边证据两端覆盖（fail，v1.2.0）

- 边 `quote` 必须**同时包含两端实体名称**，缺任一端记 `edge_quote_missing_endpoint_name`（fail）。
- 单句装不下两端时，把锚指向同时含两端的句子，或让 evince 自动扩 quote：脚本从锚段落取「覆盖两端名称的最小整句区间」作为 quote（仍为原文逐字子串）。扩不出来（两端确实不在同一段）说明锚段落选错，改 `paragraph_id`，不得自行拼贴非原文文本。

## 三档证据强度（v1.2.0）

- `direct`：论文自己报告的事实/结果。quote 含转述 cue（et al./according to/prior work/…）判 `direct_with_attribution_cue`，含推测 cue（may/suggest/appears to/…）判 `direct_with_hedge_cue`——转述与推测不得升格为本文直接证据。
- `reported`：转述他人结论（cited/综述转述），`conditions` 必填（注明转述自谁）。
- `hedged`：推测/不确定表述，`conditions` 必填（注明不确定来源/条件）。
- 旧值 `indirect`/`cited` 由 evince 自动迁移为 `reported`；迁移后仍未补 conditions 的会判 `reported_without_conditions`。

## 引用质量（warning）

- `node_quote_missing_name`：节点 quote 应包含该实体在原文的表述（名称）。evince 从 surface 取整句时通常天然满足；手写 quote 时注意。
