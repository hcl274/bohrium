---
name: papers-to-knowledge-graph
description: 从两篇科研论文（JATS 段落 JSON）抽取实体/关系、以 source_id+paragraph_id+逐字 quote 绑定证据，输出可查询可复核的知识图谱（nodes/edges/alignments/queries）。交付优先：先写完图谱节点/边再跑脚本校验，脚本只校验不代写。触发词：知识图谱、实体关系、knowledge graph、entity、relation。
version: 1.1.2-lite
license: MIT
---

# 文献知识图谱构建 Skill（Lite）

## 交付优先原则

1. **先图谱后脚本**：先保证三案例图谱 nodes/edges/alignments/queries 完整，再跑 check/finalize；脚本只做机械校验与打包，**绝不代写图谱**——没写 part 文件就如实 empty/partial，绝不伪造。
2. **逐字可复核**：实体用论文原文表述；节点/边/查询证据均绑定 `source_id + paragraph_id + 逐字 quote`，quote 必须能在该段原文逐字找到（跨篇误归因必判错）。
3. **词表受控**：type ∈ researcher/material/method/task/metric/conclusion；relation ∈ uses/compares/outperforms/supports/contradicts/derives_from/applies_to；evidence_strength ∈ direct/indirect。
4. **预算**：64 请求/900s 内走完 4 步，省下的请求用于补节点/边，不返工。

## ① 读契约与材料

读 `/input/case.json`（output_contract 要求的文件名与 JSON key）+ `task.md` + `corpus-manifest.json`；正文在 `material.json`（两篇合并）、`primary-material.json`（第一篇）、`secondary-material.json`（第二篇）。定位一律用 `source_id + paragraph_id`（JATS 段落 ID，非页码）。

## ② 直接抽取并写出知识图谱（关键产出）

按材料抽取实体/关系，直接写 `work/part_1.json`（第一篇 `n-1xxx`）、`part_2.json`（第二篇 `n-2xxx`），结构：

```json
{
  "nodes": [{"id": "n-1001", "name": "原文表述", "type": "method", "source_id": "DOI", "paragraph_id": "para-1", "quote": "逐字"}],
  "edges": [{"id": "e-1001", "source": "n-1001", "target": "n-1002", "relation": "uses", "direction": "n-1001 -> n-1002", "conditions": "…", "source_id": "DOI", "paragraph_id": "para-1", "quote": "逐字", "evidence_strength": "direct"}],
  "alignments": [{"node_a": "n-1001", "node_b": "n-2001", "kind": "same_as", "basis": "…", "merge_rationale": "…", "evidence": {"quote": "…", "source_id": "…", "paragraph_id": "…"}}],
  "queries": [{"id": "q1", "question": "…", "results": ["n-1001"], "evidence": [{"quote": "…", "source_id": "…", "paragraph_id": "…", "covers": ["n-1001"]}]}]
}
```

必填：node `id/name/type/source_id/paragraph_id/quote`；edge 加 `direction(=source -> target)/evidence_strength`；跨篇 same_as 必带 `merge_rationale` + 可核实 evidence；queries ≥3，evidence 声明 `covers` 必须覆盖全部 results。共现/转述/推测只可 indirect 并标 conditions。
段落库：`python3 /skills/weekly-skill/scripts/graph.py extract`（写 segments.json、corpus.json）。
材料缺失时自建语料（命令不变）：`python3 /skills/weekly-skill/scripts/graph.py corpus --paper1 a.pdf --doi1 … --paper2 b.pdf --doi2 … --out /path/to/input`。
AUTO 兜底：来不及时把可核实的节点/边写进 `work/part_auto.json`（check/finalize 按 part_*.json 合并校验），脚本仍不代写图谱。

## ③ 跑一次 check（只修 fail）

`python3 /skills/weekly-skill/scripts/graph.py check` → `work/verification.json` 的 `issues[]`。只修 fail 项（missing_*、bad_quote_or_misattributed、direction_mismatch、unmapped_*…），已通过条目不动；改完重跑一次 check 至 fail=0（warnings 不判 fail，finalize 前人工过一遍方向/共现/对齐）。

## ④ finalize 回填并导出

`python3 /skills/weekly-skill/scripts/graph.py finalize`：合并 part_*.json → `output/graph.json` + `annotations.jsonl`，按 output_contract 回填 `result.json`（graph/knowledge_graph 等 key）。status 由实际字段值算：ok=节点≥4 且边≥3 且查询≥3 且 fail=0 且覆盖 6/6 且无缺项；有节点但不满足→partial；无节点→failed。三案例逐一核对 result.json 的 nodes/edges 非空且 status ∈ {ok, partial}。
