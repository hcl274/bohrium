# 查询 playbook（至少 3 个真实查询）

要求：查询是真实可执行的（能回到图谱节点/边并给出证据），不是"一堆节点和边"。

## 推荐查询模板

1. **节点查找**：某实体出现在哪些论文/段落？→ 返回节点 + source_id + paragraph_id + quote。
2. **关系过滤**：使用了某方法/材料的实体有哪些？→ 返回 `uses` 边 + 双方节点 + 证据。
3. **邻居遍历**：某方法的结论由哪些指标支持？→ 返回邻居节点 + `supports` 边。
4. **冲突检测**：两篇论文对同一对象是否有矛盾结论？→ 返回 `contradicts` 边或 alignment.conflict。
5. **数值盘点**：各论文报告了哪些数值？→ 返回 `value` 节点 + `reports_value` 边（各报各的，不跨篇合成）。

## 输出格式

每个查询写入 `graph.queries[]`：
```json
{"id":"q1","question":"…","results":["n-0001","e-0001"],"evidence":[{"quote":"…","source_id":"…","paragraph_id":"…","covers":["n-0001","e-0001"]}],"limits":["…"]}
```

- `evidence[].covers`：声明该证据实际支撑的 results id。**声明后必须覆盖全部 results**，否则 check 判 `query_evidence_partial_coverage`；results 非空时必须至少带一条 evidence，否则判 `query_results_without_evidence`。
- 未声明 `covers` 时无法机械判断证据覆盖范围，finalize 前人工复核每条证据是否支撑其全部结果。
- `limits`：可选，写明查询适用边界（如「跨篇同名只并列，不判定印证」「数值不跨篇合并」）。

## 自动查询执行（query 子命令）

`python3 scripts/graph.py query` 用 7 个模板从图取参**真实遍历**（不编结果），输出 `out/query_results.json`：

1. `hub_neighbors` 度数最高节点的邻居节点与边（参数：度数）；
2. `dominant_relation` 出现最多的关系及其全部边（参数：关系计数）；
3. `cross_paper_names` 跨篇同名实体并列（不判定印证）；
4. `values_by_paper` 各论文数值结果（不跨篇合并）；
5. `isolated_nodes` 无连接节点；
6. `source_coverage` 各来源节点/边覆盖；
7. `cross_paper_hub_link` 两篇 hub 的跨篇关联（仅基于已记录 alignment）。

每个模板输出 `rows` + `evidence`（quote+source_id+paragraph_id）+ `limits`（适用边界）。finalize 自动执行该子命令并把 `query_results.json` 写入 artifacts。

## 无结果处理

查询无结果时如实写 `results: []` 并在 evidence 注明"图谱中无匹配"，不得编造结果。
