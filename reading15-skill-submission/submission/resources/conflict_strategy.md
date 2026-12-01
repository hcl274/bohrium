# 冲突与合并策略

1. **源内冲突**：同一论文内自相矛盾的说法，保留两条 edge（`contradicts`），在 conditions 注明，不得擅自删除一条。
2. **跨篇冲突**：两篇论文对同一对象/关系给出矛盾结论，保留各自 edge 与 source_id，alignment.kind=conflict，不得合成一个结论。
3. **数值结果不跨篇合成**：两篇论文的样本、条件、数值结果不同时，不合并成一个数值，各自保留 source 与条件。
4. **方法/材料术语相同 ≠ 同一物理对象**：`使用相同通用方法术语` 不代表使用相同样品/模型实例/数据集，除非原文明确指同一对象，否则判 distinct。
5. **同一篇的多文件格式不算跨篇证据**：仅同篇的 JSON/Markdown/XML 副本不能作为对齐证据，必须引用另一篇的段落。

## 处置记录

所有合并/冲突/不合并判定写入 `graph.alignments[]`，含 node_a、node_b、kind、basis、evidence；否则判定不可复核。

**跨篇合并（same_as 且两端属不同论文）必须额外携带**：
- `merge_rationale`：显式理由——引原文（哪句、为何指向同一对象），不许只写"名称相同"；
- `evidence`：`{quote, source_id, paragraph_id}` 完整记录，quote 必须逐字通过段落级校验。

缺一，check 判 `missing_merge_rationale` / `missing_merge_evidence` 并进入 missing_information。

## 引用质量警告（非阻塞）

- `node_quote_missing_name`：节点 quote 应包含该实体在原文的表述（名称）。
- `edge_quote_missing_endpoint_name`：**仅当起点与终点实体名称都未出现在边 quote 中时**才触发。
  单句常常无法同时包含两端实体名称，因此 quote 只要包含任一端点名称（另一端靠节点自身证据锚定）即不告警；
  两个名称都没有时才提醒「这条边的 quote 没落在任何一端实体上」。
  该规则只影响 warnings，不改变 pass/fail 判定。
