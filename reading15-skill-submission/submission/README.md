# papers-to-knowledge-graph

从两篇科研论文（JATS 段落 JSON 输入）抽取实体与关系、绑定证据、支持查询，输出可复核的知识图谱。

## 解决什么问题

基础 Agent 建图谱的六个失败模式，本 Skill 用结构 + 校验固定：

1. 实体是模型常识补全 → 每个节点 `quote` 必须逐字在原文。
2. 共现/综述转述/推测当直接证据 → `evidence_strength` 区分 direct/indirect。
3. 关系方向反/忽略条件 → 受控关系词表 + `direction` + `conditions`。
4. 同名误合并或重复建点 → `alignments[]`（same_as/conflict/distinct + basis）。
5. 只交一堆节点边、没有真实查询 → 至少 3 个查询 + 结果 + 证据。
6. 跨篇来源混淆 → 每节点/边独立 `source_id` + `paragraph_id`（JATS 段落 ID，非 PDF 页码）。

## 方法

实体/关系受控词表 + 规范化规则 + 冲突策略 + 证据规则 + 查询 playbook + 图谱 schema。单脚本多子命令（`extract / check / selftest / demo / finalize`）。`check` 对每条节点/边做**段落级**逐字校验：quote 必须在其自称的 `source_id + paragraph_id` 段落里出现，跨篇误归因判 `bad_quote_or_misattributed`。

## 依赖

纯 Python 标准库，无第三方依赖（输入是 JSON 段落，无需 PDF 解析）。

## 输入 / 输出

- 输入：`/input/`（`corpus-manifest.json`、`material.json`、`primary-material.json`、`secondary-material.json`、`case.json`、`task.md`）
- 输出：`/app/output/`
  - `graph.json` 节点/边/对齐/查询
  - `annotations.jsonl` 一行一条节点/边证据
  - `corpus.json` 统一段落库
  - `result.json` 16 字段结构化结果

## 调用步骤

```bash
python3 scripts/graph.py extract     # 读材料建段落库（source_id 经 corpus-manifest 解析，不按文件顺序猜测）
# 读 segments.json，分批写 work/part_1.json、part_2.json…（nodes/edges/alignments/queries）
python3 scripts/graph.py check       # 校验字段/词表/段落级逐字/可解析/查询≥3/跨篇误归因
# 只改 issues[] 对应条目
python3 scripts/graph.py finalize    # 无条件组装 graph.json + annotations + result.json
python3 scripts/graph.py selftest    # 跑负例夹具 + demo 图谱逐字回归 + 跨篇误归因反例
python3 scripts/graph.py demo        # 用 resources/demo_corpus.json + demo_graph.json 端到端跑一遍
```

## 限制与失败处理

- 定位用 `source_id` + `paragraph_id`（JATS 段落 ID），无 PDF 页码，不得自称页码。
- 未报告与源内冲突明确保留，不推断图像/补充附件/底层数据中的数值。
- 材料缺失/无法解析：写 degradation 且 `status=failed`，不伪造段落。
- 查询无结果：如实写 `results: []` 并注明。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。
