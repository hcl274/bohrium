# 去重与合并规则（dedup_rules）

目标：避免重复断言与相互矛盾的条目，保持 id 稳定可追溯。

1. **重复判定**：两条断言的 `subject + predicate + object` 三者经 `normalize`（小写、去空白、缩写展开）后一致 → 判为重复。
2. **合并**：保留最早 `id`，`evidence_ids` 取并集，`conditions` 取更完整的一条，其余删除并记入 `changes[]`。
3. **不同条件不合并**：同一主体/谓词但 `conditions` 不同（如不同数据集/温度）→ 保留为两条，`conditions` 必须区分。
4. **矛盾条目**：同一主体+谓词、object 相反（如 A>B 与 A<B）→ 保留有逐字证据的一条，另一条标 `confidence=low` 并在 conditions 注明"与 np-XXXX 冲突，待人工确认"。
5. **id 稳定**：合并/删除后不重排剩余 id；新断言追加递增 id，保证可追溯与增量更新。
