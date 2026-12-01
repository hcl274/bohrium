---
name: papers-to-knowledge-graph
description: 从两篇科研论文（JATS 段落 JSON 输入）抽取实体与关系、绑定证据（source_id + paragraph_id + 逐字 quote）、支持真实查询，输出可复核的知识图谱（nodes/edges/alignments/queries），含跨篇实体对齐与冲突保留。当任务涉及知识图谱构建、实体关系抽取、别名归一、来源绑定、图谱查询、增量更新时使用。触发词：知识图谱、实体关系、图谱、knowledge graph、graph、entity、relation。
version: 1.1.0
license: MIT
---

# 文献知识图谱构建 Skill

**先逐条读 output contract，抠出确切文件名与 JSON key，再动手。** 必填字段在 `resources/result_schema.json`（result.json 的 16 个顶层字段 + `missing_information`）、`resources/schema.json`（node required_fields：`id/name/type/source_id/paragraph_id/quote`；edge required_fields：`id/source/target/relation/source_id/paragraph_id/quote`；query required_fields：`id/question/results`）、`resources/vocab.json`（实体类型/关系类型受控词表）三处定义；`status` 只能取 `ok/partial/failed`，并且必须由这些字段的实际值算出，不能「无报错就 ok」。

四个硬约束：

- **抽得准**：实体必须是论文中真实出现的表述（原词），不是模型常识补全的概念。
- **连得对**：关系类型、方向、适用条件与原文一致；共现、综述转述、推测不得当直接证据建边。
- **对得齐**：跨篇别名/缩写/同名正确处理，既不重复建点，也不误合并不同对象。
- **查得到、回得去**：能答真实查询，每个节点/边都能回 `source_id + paragraph_id + 逐字 quote`。

## 输入约定（重要，本题非 PDF）

- 输入是 **JATS 段落 JSON**，不是 PDF：`corpus-manifest.json`（各 DOI/作者/哈希/许可证）、`material.json`（两篇正文段落汇总索引）、`primary-material.json`（第一篇）、`secondary-material.json`（第二篇）、`secondary-publisher.xml`（核对用）。
- **定位用 `source_id` + `paragraph_id`（组织方 JATS 段落 ID），不是 PDF 页码**；本包无 PDF 页码，不得自称"第 1 页"。
- 根 DOI/title/authors 属于**第一篇**，不得套到第二篇。
- 正文行内公式/上下标已线性化；不提供图像像素、补充附件、底层数据，**不得推断其中数值**。

## 运行契约（Harbor）

- 输入 `/input`：上述 JATS JSON 文件 + `case.json` + `task.md`。
- 工作 `/app/work`：`segments.json`、`graph.json` 或 `part_*.json`、`verification.json`。
- 输出 `/app/output`：`graph.json`、`annotations.jsonl`、`corpus.json`、`result.json`（16 顶层字段 + `missing_information` + `output_contract` 回填 + `case_id`）。
- 预算：64 次模型请求 / 900 秒 / 单次 16384 token。

## Workflow

1. **读输入与契约**：读 `/input/case.json` + `task.md` + JATS JSON；逐条读 `result_schema.json` 顶层必填、`schema.json` 的 node/edge/query required_fields、`vocab.json` 词表；确认 `source_id`/`paragraph_id` 语义与 `case_id`。
2. **读材料**：`python3 /skills/weekly-skill/scripts/graph.py extract`。构建统一段落库（`segments.json`，每条含 `source_id` + `paragraph_id` + `text`），写 `corpus.json` 与早期 partial `result.json`。
3. **看 schema 与词表**：读 `resources/schema.json`（节点/边/对齐/查询字段）、`resources/vocab.json`（实体类型：researcher/material/method/task/metric/conclusion；关系类型：uses/compares/outperforms/supports/contradicts/derives_from/applies_to）。
4. **分批写图谱草稿**：按两篇论文分别抽取，写 `work/part_1.json`、`part_2.json`、…，每批若干节点+边；结构：

   ```json
   {
     "nodes": [{"id":"n-0001","name":"原文表述","type":"method","source_id":"论文1DOI","paragraph_id":"para-0123","quote":"…逐字…"}],
     "edges": [{"id":"e-0001","source":"n-0001","target":"n-0002","relation":"uses","direction":"n-0001 -> n-0002","conditions":"在…条件下","source_id":"论文1DOI","paragraph_id":"para-0123","quote":"…逐字…","evidence_strength":"direct"}],
     "alignments": [{"node_a":"n-0001","node_b":"n-0010","kind":"same_as|conflict|distinct","basis":"…","evidence":"…"}],
     "queries": [{"id":"q1","question":"…","results":["n-0001"],"evidence":[{"quote":"…","source_id":"…","paragraph_id":"…"}]}]
   }
   ```

5. **机械核验**：`python3 /skills/weekly-skill/scripts/graph.py check`。产出 `verification.json` 的 `issues[]`（见下 Validation）。
6. **只改 fail 项**：读 `issues[]`，只修对应节点/边/查询，重跑 check；已通过条目不动。
7. **无条件收尾**：`python3 /skills/weekly-skill/scripts/graph.py finalize`。合并 `part_*.json`，组装 `graph.json` + `annotations.jsonl` + `result.json`，按下方规则定 `ok/partial/failed` 并写 `missing_information`。finalize 会重算结构校验与覆盖率，即使漏跑 check 也给出诚实状态。

## Validation（脚本实际执行的检查）

终稿会重新校验现有图谱。查询与结构化对齐证据必须回到可识别的论文与段落，边必须声明方向及证据强度。同一论文段落标识若对应冲突文本，该位置无法单独核实引文。运行时保留原始案例 ID，按实际契约补齐可核验的产物。

1. **必填字段非空**：节点查 `id/name/type/source_id/paragraph_id/quote`，边查 `id/source/target/relation/source_id/paragraph_id/quote`，查询查 `id/question/results`，对齐查 `node_a/node_b/kind/basis`；任一为空记 `missing_<字段>`。
2. **id 唯一**：节点/边 `id` 重复记 `duplicate_id`。
3. **受控词表**：`type` ∈ `entity_types`，`relation` ∈ `relation_types`，`evidence_strength` ∈ direct/indirect，`alignment.kind` ∈ same_as/conflict/distinct。
4. **引用可解析**：边 `source/target` 必须解析到已知 node id；对齐 `node_a/node_b` 解析到 node id；查询 `results` 解析到 node/edge id。
5. **定位可解析**：`source_id` ∈ 已知来源，且 `(source_id, paragraph_id)` 在统一段落库中存在（`unknown_source_id`/`unknown_paragraph`）。
6. **逐字 + 归因正确**：`quote` 必须在节点/边**自称的 `source_id + paragraph_id` 段落内**逐字出现（不是"任意一篇里出现就算通过"），跨篇误归因记 `bad_quote_or_misattributed`；边 `direction` 必须等于 `source -> target`。
7. **查询数量 + status 由字段值算**：查询必须 ≥ 3（`need_3_queries`）；覆盖 6 项（节点存在/边存在/查询≥3/跨篇对齐已记录/每条边标证据强度/每条有来源归因）；status 由 `node_count + edge_count + query_count + fail_count + 覆盖率 + missing_information` 共同决定。

> 脚本只查结构/词表/逐字，**不判语义**。以下必须在 finalize 前人工过一遍：`direction` 与原文主语→宾语方向一致；「共现/并列」只能 `indirect`；跨篇同名实体是否有正确 alignment。

## Failure modes（症状 → 动作）

| 症状 | 动作 |
|---|---|
| 材料文件缺失/无法解析（0 段落） | extract 写 degradation，`status=failed`，不伪造段落。 |
| quote 在另一篇/另一段（跨篇误归因） | check 记 `bad_quote_or_misattributed`，修正 `source_id`/`paragraph_id` 或 quote，重跑 check。 |
| 必填字段为空（如节点缺 quote） | check 记 `missing_quote`；finalize 写 `missing_information` + `status=partial`。 |
| 同名实体跨来源但无对齐判定 | check 记 `same_name_different_source_needs_alignment`（warning），**不自动合并**，人工判 same_as/conflict/distinct。 |
| 共现/综述转述/推测当直接证据 | `evidence_strength` 只能 indirect 且标 `conditions`；无 conditions 记 `indirect_without_conditions`（warning）。 |
| 查询无结果 | 如实写 `results: []` 并注明，不编造。 |
| 两篇样本/条件/数值想合并 | 不跨篇合成；同篇多文件格式不算跨篇证据；矛盾结论判 `conflict` 保留。 |

## status 判定规则（脚本自动执行）

- `ok`：节点 ≥ 4 且边 ≥ 3 且查询 ≥ 3 且 `fail_count = 0` 且覆盖率 `done == required` 且 `missing_information` 为空。
- `partial`：至少 1 个节点但不满足 ok（字段缺失/校验失败/覆盖率缺口/数量不足）。
- `failed`：无有效节点（未解析/未产出答案）。

## 依赖与降级

- 纯 Python 标准库，无第三方依赖（输入是 JSON，无需 PDF 解析）。
- 材料文件缺失/无法解析：写 degradation，`status=failed` 并注明原因，不伪造段落。

## 最小示例

输入：`corpus-manifest.json` + `material.json` + `primary-material.json` + `secondary-material.json`。调用：

```bash
python3 /skills/weekly-skill/scripts/graph.py extract
# 读 segments.json，分批写 work/part_1.json、part_2.json…（nodes/edges/alignments/queries）
python3 /skills/weekly-skill/scripts/graph.py check
# 修正 issues[] 对应条目
python3 /skills/weekly-skill/scripts/graph.py finalize

# 自测（负例夹具 + 跨篇误归因反例，不需真实输入）
python3 /skills/weekly-skill/scripts/graph.py selftest
```

## 文件清单

- `scripts/graph.py` 单脚本多子命令（extract/check/selftest/finalize）
- `scripts/_common.py` 路径、result 骨架（含 `missing_information`）、输入发现、quote 归一化等共享工具
- `resources/schema.json` 图谱字段定义（含 required_fields）
- `resources/vocab.json` 实体类型 + 关系类型受控词表
- `resources/normalization_rules.md` 别名/缩写/同名归一规则
- `resources/conflict_strategy.md` 冲突与合并策略
- `resources/query_playbook.md` 查询模板
- `resources/result_schema.json` result.json 字段说明（含 `missing_information`）
- `examples/example_result.json` 最小示意输出（标注为示例）
