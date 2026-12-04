---
name: papers-to-knowledge-graph
description: 从两篇科研论文（JATS 段落 JSON 输入）抽取实体与关系、绑定证据（source_id + paragraph_id + 逐字 quote）、支持真实查询，输出可复核的知识图谱（nodes/edges/alignments/queries），含跨篇实体对齐与冲突保留、情境层隔离（study/dataset/value 永不跨篇合并）、三档证据强度（direct/reported/hedged）、证据自动取证（surface→整句 quote）与确定性 AUTO_EXTRACT 兜底（段落打分 + max-paragraphs 预算截断 + 节点类型配比预算 + 跨段 reports_value）；自带 corpus 子命令把用户自己的两份 PDF/TXT 构建成 JATS 段落语料。当任务涉及知识图谱构建、实体关系抽取、别名归一、来源绑定、图谱查询、增量更新时使用。触发词：知识图谱、实体关系、图谱、knowledge graph、graph、entity、relation。
version: 1.3.1
license: MIT
---

# 文献知识图谱构建 Skill

**先逐条读 output contract，抠出确切文件名与 JSON key，再动手。** 必填字段在 `resources/result_schema.json`（result.json 的 16 个顶层字段 + `missing_information`）、`resources/schema.json`（node required_fields：`id/name/type/source_id/paragraph_id/quote`；edge required_fields：`id/source/target/relation/direction/source_id/paragraph_id/quote/evidence_strength`；query required_fields：`id/question/results`）、`resources/vocab.json`（实体类型/关系类型受控词表 + layers 概念层/情境层 + 关系签名 + 三档强度）三处定义；`status` 只能取 `ok/partial/failed`，并且必须由这些字段的实际值算出，不能「无报错就 ok」。

四个硬约束：

- **抽得准**：实体必须是论文中真实出现的表述（原词），不是模型常识补全的概念。
- **连得对**：关系类型、方向、适用条件与原文一致；共现、综述转述、推测不得当直接证据建边。
- **对得齐**：跨篇别名/缩写/同名正确处理，既不重复建点，也不误合并不同对象；情境层实体永不跨篇合并。
- **查得到、回得去**：能答真实查询，每个节点/边都能回 `source_id + paragraph_id + 逐字 quote`。

## 输入约定（重要，本题非 PDF）

- 输入是 **JATS 段落 JSON**，不是 PDF：`corpus-manifest.json`（各 DOI/作者/哈希/许可证）、`material.json`（两篇正文段落汇总索引）、`primary-material.json`（第一篇）、`secondary-material.json`（第二篇）、`secondary-publisher.xml`（核对用）。
- **平台材料缺失或要跑自己的论文时**，用 `corpus` 子命令把两份 PDF/TXT 构建成上述同构语料（PDF 经 `pdftotext -raw` 抽文本，段落逐字保留，manifest 带真实 sha256）：`python3 /skills/weekly-skill/scripts/graph.py corpus --paper1 a.pdf --doi1 … --paper2 b.pdf --doi2 … --out /path/to/input`。无文本层/工具缺失时不伪造段落，写 `corpus-gaps.md` 声明缺口并退出码 1。段落切分：空行/换页切段，孤立页码与坐标轴刻度行丢弃，段落起始的页码/章节号伪影（如 "2 During …"）在后接正常句子时剥除；表格行合并为独立段落（`kind="table"`，行间不混入正文），其余段落 `kind="prose"`；标题行独立成段不并入下文。
- **定位用 `source_id` + `paragraph_id`（组织方 JATS 段落 ID），不是 PDF 页码**；本包无 PDF 页码，不得自称"第 1 页"。
- 根 DOI/title/authors 属于**第一篇**，不得套到第二篇。
- 正文行内公式/上下标已线性化；不提供图像像素、补充附件、底层数据，**不得推断其中数值**。

## 运行契约（Harbor）

- 输入 `/input`：上述 JATS JSON 文件 + `case.json` + `task.md`。
- 工作 `/app/work`：`segments.json`、`graph.json` 或 `part_*.json`、`verification.json`、`evince_report.json`。
- 输出 `/app/output`：`graph.json`、`annotations.jsonl`、`corpus.json`、`result.json`（16 顶层字段 + `missing_information` + `output_contract` 回填 + `case_id`）+ 增值产物 `nodes.csv`、`edges.csv`、`graph.trig`、`coverage.md`、`query_results.json`。
- 预算：64 次模型请求 / 900 秒 / 单次 16384 token。

### 模型请求预算规划（64 次内完成，实际约 12 次）

1. 读 contract + case + 文件清单（1 次）；2. 读 segments.json 结构（1 次）；3. 第一篇抽取 nodes+edges（2-3 次）；4. 第二篇抽取 nodes+edges（2-3 次）；5. 跨篇对齐判定（1-2 次）；6. 写 3+ 查询（1-2 次）；7. check 后只修 fail 项（1-2 次）。**quote 不再由模型逐字抄写**：模型只给 `surface`，脚本从段落取整句作 quote（证据自动取证），逐字造假与「修 quote」的请求消耗被消除；extract/evince/check/query/finalize 脚本本身不消耗模型请求。

## Workflow

1. **读输入与契约**：读 `/input/case.json` + `task.md` + JATS JSON；逐条读 `result_schema.json` 顶层必填、`schema.json` 的 node/edge/query required_fields、`vocab.json` 词表（含 layers 与关系签名）；确认 `source_id`/`paragraph_id` 语义与 `case_id`。
2. **读材料**：`python3 /skills/weekly-skill/scripts/graph.py extract`。构建统一段落库（`segments.json`，每条含 `source_id` + `paragraph_id` + `text`），写 `corpus.json` 与早期 partial `result.json`。（材料缺失时可用 `corpus` 子命令自建语料，见输入约定。）
3. **看 schema 与词表**：读 `resources/schema.json`（节点/边/对齐/查询字段）、`resources/vocab.json`（实体类型：researcher/material/method/task/metric/conclusion（概念层）+ study/dataset/value（情境层 source_scoped）；关系类型：uses/compares/outperforms/supports/contradicts/derives_from/applies_to/reports_value，每种带主/宾类型白名单与必填 qualifiers）。
4. **分批写图谱草稿**：按两篇论文分别抽取，写 `work/part_1.json`、`part_2.json`、…，每批若干节点+边。**节点编号按论文固定号段**：第一篇 `n-1xxx`、第二篇 `n-2xxx`、新增论文依次 `n-3xxx`，重复运行保留既有 id 不重排（保证增量更新可追踪）。结构：

   ```json
   {
     "nodes": [{"id":"n-1001","name":"原文表述","type":"method","source_id":"论文1DOI","paragraph_id":"para-0123","surface":"原文中含该实体的表述片段"}],
     "edges": [{"id":"e-1001","source":"n-1001","target":"n-1002","relation":"uses","direction":"n-1001 -> n-1002","conditions":"在…条件下","source_id":"论文1DOI","paragraph_id":"para-0123","surface":"原文中含该关系的表述片段","evidence_strength":"direct"}],
     "alignments": [{"node_a":"n-1001","node_b":"n-2001","kind":"same_as|conflict|distinct","basis":"…","evidence":"…","merge_rationale":"…"}],
     "queries": [{"id":"q1","question":"…","results":["n-1001"],"evidence":[{"quote":"…","source_id":"…","paragraph_id":"…","covers":["n-1001"]}],"limits":["…"]}]
   }
   ```

   **quote 不要模型写**：给 `surface`（原文表述锚点）即可；`evince` 会从 `(source_id, paragraph_id)` 段落取含 surface 的整句作 quote（边优先取覆盖两端名称的整句/区间），模型 quote 仅在取证失败时兜底。若模型手写了 quote，也必须来自该段原文。
   edge 的 `direction` 与 `evidence_strength` 是必填项；**边 quote 必须同时包含两端实体名称**（缺任一端判 fail，见下 Validation）。
   **三档强度**：论文自己报告的事实 `direct`；转述他人结论（cited/综述转述，如 "X et al. reported …"）标 `reported` 且 `conditions` 注明转述来源；推测/不确定表述（may/suggest 等）标 `hedged` 且 `conditions` 注明不确定来源。`direct` 的 quote 含转述/推测 cue 会被 check 拒绝（防升格）。
   **关系签名**：每种关系的主/宾类型必须落在 vocab.json 白名单内（如 `reports_value` 的主语 ∈ method/study/material/dataset、宾语 ∈ value），必填 qualifiers 不可为空（`compares`/`outperforms`/`contradicts` 必填 `conditions`；`reports_value` 必填 `metric`）。
   **跨篇 `same_as`（node_a/node_b 属不同论文）必须带 `merge_rationale`（显式合并理由）+ 完整可核实的 `evidence{quote,source_id,paragraph_id}`**；`conflict/distinct` 不强制。**情境层类型（study/dataset/value）跨篇 `same_as` 一律拒绝**：两篇论文各自的实验情境/数据集/数值永不合并（如两篇都报 "71%" 不合成一个结论），只允许 `distinct`/`conflict`。
   查询 `evidence` 可声明 `covers`（该证据实际支撑的结果 id），声明后必须覆盖全部 `results`，否则判 `query_evidence_partial_coverage`；有结果无任何 evidence 记 `query_results_without_evidence`。

5. **证据自动取证**：`python3 /skills/weekly-skill/scripts/graph.py evince`（check/finalize 也会自动先跑，幂等）。脚本把每个 `surface` 替换为该段含 surface 的整句 quote（保证逐字），并迁移旧强度值 indirect/cited → reported；写 `work/evince_report.json`。
6. **机械核验**：`python3 /skills/weekly-skill/scripts/graph.py check`。产出 `verification.json` 的 `issues[]`（见下 Validation）。
7. **只改 fail 项**：读 `issues[]`，只修对应节点/边/查询（改 surface/锚/强度/qualifiers），重跑 check；已通过条目不动。
8. **无条件收尾**：`python3 /skills/weekly-skill/scripts/graph.py finalize`。合并 `part_*.json`，组装 `graph.json` + `annotations.jsonl` + `result.json`，导出 `nodes.csv`/`edges.csv`/`graph.trig`/`coverage.md`，自动执行 query 子命令写 `query_results.json`，按下方规则定 `ok/partial/failed` 并写 `missing_information`。**若没有 part_*.json，finalize 用段落扫描+词表+cue 正则产出 AUTO_EXTRACT 基线**（恒退出码 0，status 上限 partial）。finalize 会重算结构校验与覆盖率，即使漏跑 check 也给出诚实状态。
   AUTO_EXTRACT 基线的预算（v1.3.0）：每段打分 = 含数值数 + 方法词命中数 + 结果词命中数；`max_paragraphs` 参数（case.json `params.max_paragraphs` 或 env `READING15_MAX_PARAGRAPHS`，默认不截断 = 恒不超请求预算）给定 k 时每篇只扫打分最高的 k 段；节点预算每篇 ≤ 22 且按类型配比（method 8 > value 6 > dataset 3 > task 2 > researcher 3，余额按该优先级回填），method 不再被 value/researcher 挤占；`reports_value` 只建「方法 + 报告 cue（achieve/report/obtain/score/达到/取得）+ 数值」三件套——value 所在段或其相邻同节段出现 method 才建边，quote 扩到覆盖两端句区间（跨段 = 两段整句换行拼接、逐字，锚定先段），找不到 method 或无 cue 不建（不造假）。

## Validation（脚本实际执行的检查）

1. **必填字段非空**：节点查 `id/name/type/source_id/paragraph_id/quote`，边查 `id/source/target/relation/direction/source_id/paragraph_id/quote/evidence_strength`，查询查 `id/question/results`，对齐查 `node_a/node_b/kind/basis`；任一为空记 `missing_<字段>`。
2. **id 唯一**：节点/边 `id` 重复记 `duplicate_id`。
3. **受控词表**：`type` ∈ `entity_types`，`relation` ∈ `relation_types`，`evidence_strength` ∈ direct/reported/hedged，`alignment.kind` ∈ same_as/conflict/distinct。
4. **引用可解析**：边 `source/target` 必须解析到已知 node id；对齐 `node_a/node_b` 解析到 node id；查询 `results` 解析到 node/edge id。
5. **定位可解析**：`source_id` ∈ 已知来源，且 `(source_id, paragraph_id)` 在统一段落库中存在（`unknown_source_id`/`unknown_paragraph`）。
6. **逐字 + 归因正确**：`quote` 必须在节点/边**自称的 `source_id + paragraph_id` 段落内**逐字出现（不是"任意一篇里出现就算通过"），跨篇误归因记 `bad_quote_or_misattributed`；边 `direction` 必须等于 `source -> target`；同一 `(source_id, paragraph_id)` 若对应多份冲突文本，该位置无法核实任何引文，一律记 `bad_quote_or_misattributed`；对齐/查询 evidence 只要填了部分字段就必须完整且可核实，部分证据同样判 `bad_quote_or_misattributed`。**跨段 quote（v1.3.0）**：边/查询证据允许「锚段整句 + 同来源紧邻下一段整句」两段换行拼接的 quote，机械核实两段各为对应段落原文子串且段1 以句末标点结尾（防碎片拼接）；单段内必须仍为整段逐字子串。
7. **跨篇合并理由 + 查询证据覆盖**：跨篇 `same_as` 必须带 `merge_rationale` 与完整 evidence，缺一记 `missing_merge_rationale` / `missing_merge_evidence`；查询 evidence 声明 `covers` 后必须覆盖全部 results（`query_evidence_partial_coverage`），有结果无证据记 `query_results_without_evidence`。
8. **情境层隔离**：`study/dataset/value`（vocab.json `layers.source_scoped`）跨篇 `same_as` 一律拒绝，记 `source_scoped_cross_paper_same_as`（情境层实体绑定单篇实验，两篇同值不合并）。
9. **关系签名**：边的主/宾节点类型必须落在该关系白名单内（`relation_type_mismatch`）；必填 qualifiers 为空记 `missing_qualifier_<qualifier>_for_<relation>`（reports_value 必填 metric，compares/outperforms/contradicts 必填 conditions）。
10. **三档强度 + 防升格**：`reported`/`hedged` 缺 conditions 记 `reported_without_conditions`/`hedged_without_conditions`；`direct` 的 quote 含转述 cue（et al./according to/…）或推测 cue（may/suggest/…）记 `direct_with_attribution_cue`/`direct_with_hedge_cue`（转述/推测不得升格为本文直接证据）。
11. **边证据两端覆盖**：边 quote 必须同时包含两端实体名称，缺任一端记 `edge_quote_missing_endpoint_name`（fail，不再是 warning；evince 已尽量把 quote 扩到两端）。
12. **查询数量 + status 由字段值算**：查询必须 ≥ 3（`need_3_queries`）；覆盖 6 项（节点存在/边存在/查询≥3/跨篇对齐已记录/每条边标证据强度/每条有来源归因）；status 由 `node_count + edge_count + query_count + fail_count + 覆盖率 + missing_information` 共同决定。
13. **质量 warning（不判 fail，须人工过）**：节点 quote 不含该实体表述记 `node_quote_missing_name`。

> 脚本只查结构/词表/逐字，**不判语义**。以下必须在 finalize 前人工过一遍：`direction` 与原文主语→宾语方向一致；「共现/并列」不得当直接证据；跨篇同名实体是否有正确 alignment；reported/hedged 的 conditions 是否准确。

## Failure modes（症状 → 动作）

| 症状 | 动作 |
|---|---|
| 材料文件缺失/无法解析（0 段落） | extract 写 errors，`status=failed`，不伪造段落。 |
| quote 在另一篇/另一段（跨篇误归因） | check 记 `bad_quote_or_misattributed`，修正 `source_id`/`paragraph_id` 或 surface，重跑 evince+check。 |
| 必填字段为空（如节点缺 quote） | check 记 `missing_quote`；finalize 写 `missing_information` + `status=partial`。 |
| 边 quote 缺任一端实体名称 | check 记 `edge_quote_missing_endpoint_name`（fail）；换锚段落/把 surface 指向同时含两端的句子，evince 会扩 quote 至两端。 |
| 同名实体跨来源但无对齐判定 | check 记 `same_name_different_source_needs_alignment`（warning），**不自动合并**，人工判 same_as/conflict/distinct。 |
| 跨篇 same_as 合并但无 merge_rationale/证据 | check 记 `missing_merge_rationale` / `missing_merge_evidence`，补理由与 quote 证据后重跑。 |
| study/dataset/value 跨篇 same_as | check 记 `source_scoped_cross_paper_same_as`：情境层实体永不跨篇合并，改判 distinct/conflict 并写 basis。 |
| 关系主/宾类型不在白名单 | check 记 `relation_type_mismatch`：换关系类型或换端点实体类型，不得硬凑。 |
| reports_value 缺 metric | check 记 `missing_qualifier_metric_for_reports_value`，从原文补指标名。 |
| 数值密集论文 AUTO 基线 reports_value 边过少 | v1.3.0 起：value 所在段或相邻同节段出现 method 且窗口含报告 cue（achieve/report/obtain/score/达到/取得）才建边（quote 扩到两端句区间，跨段=两段整句换行拼接）；无 method 或无 cue 不建边（不造假）。 |
| 转述/推测当 direct | check 记 `direct_with_attribution_cue`/`direct_with_hedge_cue` 或 `reported/hedged_without_conditions`：降档 + 补 conditions。 |
| 查询 evidence 只覆盖部分 results | evidence 声明 `covers` 时必须覆盖全部 results，否则记 `query_evidence_partial_coverage`；未声明 covers 无法机械判断，finalize 前人工复核。 |
| 共现/综述转述/推测当直接证据 | 只能 reported/hedged 且补 `conditions`；直接证据必须是指标自报/事实陈述。 |
| 查询无结果 | 如实写 `results: []` 并注明，不编造。 |
| 两篇样本/条件/数值想合并 | 不跨篇合成；同篇多文件格式不算跨篇证据；矛盾结论判 `conflict` 保留。 |
| 模型没写任何 part_*.json | finalize 自动产出 AUTO_EXTRACT 基线（段落扫描+词表+cue 正则），status 上限 partial，诚实降级不空手。 |

## status 判定规则（脚本自动执行）

- `ok`：节点 ≥ 4 且边 ≥ 3 且查询 ≥ 3 且 `fail_count = 0` 且覆盖率 `done == required` 且 `missing_information` 为空。
- `partial`：至少 1 个节点但不满足 ok（字段缺失/校验失败/覆盖率缺口/数量不足/AUTO_EXTRACT 基线）。
- `failed`：无有效节点（未解析/未产出答案）。

## 自动查询（query 子命令）

`python3 /skills/weekly-skill/scripts/graph.py query` 用 7 个模板从图取参真实遍历（不编结果）：

1. `hub_neighbors`：度数最高节点的邻居节点与边；2. `dominant_relation`：出现最多的关系及其边；3. `cross_paper_names`：跨篇同名实体只并列、不判定印证；4. `values_by_paper`：各论文数值结果（不跨篇合并）；5. `isolated_nodes`：无连接节点；6. `source_coverage`：各来源节点/边覆盖；7. `cross_paper_hub_link`：两篇 hub 间的跨篇关联（仅基于已记录 alignment）。

输出 `out/query_results.json`：每个模板带 `rows`（结果行）+ `evidence`（quote+source_id+paragraph_id）+ `limits`（适用边界）。finalize 会自动执行并写入 artifacts。

## 增量更新协议（新论文加入时）

1. **编号稳定**：每篇论文固定号段（`n-1xxx`/`n-2xxx`/`n-3xxx`…），重复运行保留既有 id，绝不重排；新实体追加新号段。
2. **只增不改**：旧节点/边只要 `(source_id, paragraph_id, quote)` 不变就原样保留；新增关系写新 edge；变更在 result `changes[]` 记录。
3. **合并/冲突可追溯**：新对齐判定追加到 `alignments[]`，旧判定不删除；矛盾结论以 `contradicts` 边 + `alignment.kind=conflict` 保留，不得合成一个结论。
4. **全量重验**：finalize 总是对最终图谱重跑结构校验（不复用旧的 verification.json），保证新增条目没有破坏旧条目。

## 依赖与降级

- 纯 Python 标准库，无第三方依赖（输入是 JSON，无需 PDF 解析；CSV/TriG 均为纯文本生成）。
- 材料文件缺失/无法解析：写 degradation，`status=failed` 并注明原因，不伪造段落。
- 无模型抽取结果：确定性 AUTO_EXTRACT 兜底，任何异常退出码 0、保存 partial。

## 最小示例

输入：`corpus-manifest.json` + `material.json` + `primary-material.json` + `secondary-material.json`。调用：

```bash
python3 /skills/weekly-skill/scripts/graph.py extract
# 读 segments.json，分批写 work/part_1.json、part_2.json…（nodes/edges/alignments/queries，节点用 surface 不用手抄 quote）
python3 /skills/weekly-skill/scripts/graph.py evince   # surface → 整句 quote（check/finalize 也会自动跑）
python3 /skills/weekly-skill/scripts/graph.py check
# 修正 issues[] 对应条目
python3 /skills/weekly-skill/scripts/graph.py query    # 自动查询：模板从图取参真实遍历
python3 /skills/weekly-skill/scripts/graph.py finalize # 组装 + 导出 csv/trig/coverage.md（无 part 时 AUTO_EXTRACT 兜底）

# 自测（17 个负例夹具 + 正例全通过回归 + 跨篇误归因/段落锚冲突/部分证据/跨篇合并缺理由/证据覆盖反例
# + 边两端覆盖 fail 回归 + 情境层隔离/关系签名/三档强度防升格反例 + v1.3.0 跨段 reports_value
# 正反夹具与段落打分/预算夹具，不需真实输入；env READING15_REGRESSION_INPUT=<输入目录> 时
# 额外跑 SimCLR/BYOL r6 全链路回归：节点/边数不退化、fail 0、覆盖率 6/6）
python3 /skills/weekly-skill/scripts/graph.py selftest
# 端到端演示（resources/demo_corpus.json + demo_graph.json，不碰 /app/output）
python3 /skills/weekly-skill/scripts/graph.py demo
```

## 文件清单

- `scripts/graph.py` 单脚本多子命令（corpus/extract/evince/check/query/selftest/demo/finalize）
- `scripts/build_corpus.py` 语料构建器：两份 PDF/TXT → JATS 段落语料（graph.py corpus 透传）
- `scripts/_common.py` 路径、result 骨架（含 `missing_information`）、输入发现、quote 归一化、contract 回填等共享工具
- `resources/schema.json` 图谱字段定义（含 required_fields、surface、三档强度、关系签名说明）
- `resources/vocab.json` 实体类型 + 关系类型受控词表 + layers（concept/source_scoped）+ 关系签名（主/宾白名单与必填 qualifiers）+ 三档强度
- `resources/normalization_rules.md` 别名/缩写/同名归一规则
- `resources/conflict_strategy.md` 冲突与合并策略（含情境层隔离与边两端覆盖）
- `resources/query_playbook.md` 查询模板（含 query 子命令说明）
- `resources/result_schema.json` result.json 字段说明（含 `missing_information`）
- `resources/demo_corpus.json` + `resources/demo_graph.json` 合成自检夹具（demo 端到端用）
- `examples/example_result.json` 最小示意输出（标注为示例）
- `docs/usage-gain.md` 真实案例对照（无 skill 基线 vs 本包，量化实体/关系/证据覆盖率差）
- `CHANGELOG.md`、`LICENSE`、`GITHUB_URL.txt` 作品元信息
