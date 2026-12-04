# papers-to-knowledge-graph

从两篇科研论文（JATS 段落 JSON 输入）抽取实体与关系、绑定证据、支持查询，输出可复核的知识图谱。
自带语料构建器：用户自己的两份 PDF/TXT（`pdftotext` 可用）可一键转成同构 JATS 段落语料。

## 解决什么问题

基础 Agent 建图谱的六个失败模式，本 Skill 用结构 + 校验固定：

1. 实体是模型常识补全 → 每个节点 `quote` 必须逐字在原文。
2. 共现/综述转述/推测当直接证据 → `evidence_strength` 区分 direct/indirect。
3. 关系方向反/忽略条件 → 受控关系词表 + `direction` + `conditions`。
4. 同名误合并或重复建点 → `alignments[]`（same_as/conflict/distinct + basis）。
5. 只交一堆节点边、没有真实查询 → 至少 3 个查询 + 结果 + 证据。
6. 跨篇来源混淆 → 每节点/边独立 `source_id` + `paragraph_id`（JATS 段落 ID，非 PDF 页码）。

## 方法

实体/关系受控词表 + 规范化规则 + 冲突策略 + 证据规则 + 查询 playbook + 图谱 schema。单脚本多子命令（`corpus / extract / check / selftest / demo / finalize`）。`check` 对每条节点/边做**段落级**逐字校验：quote 必须在其自称的 `source_id + paragraph_id` 段落里出现，跨篇误归因判 `bad_quote_or_misattributed`；同一段落锚对应冲突文本时该位置无法核实任何引文；边必须声明 `direction` 与 `evidence_strength`；对齐/查询证据只填部分字段同样判失败；跨篇 `same_as` 合并必须有 `merge_rationale` + 可核实证据。

## 依赖

纯 Python 标准库，无第三方依赖。运行态输入是 JSON 段落，无需 PDF 解析；可选工具 `pdftotext`（poppler-utils）只用于 `corpus` 子命令把用户自己的 PDF 转成语料（找不到时明确声明缺口，不伪造）。

## 自带语料构建器（corpus 子命令）

平台材料缺失/想跑自己的论文时，把两份 PDF 或 TXT 构建成 `/input` 语料：

```bash
python3 scripts/graph.py corpus \
  --paper1 attention.pdf --doi1 10.48550/arXiv.1706.03762 --title1 "Attention Is All You Need" \
  --paper2 bert.pdf      --doi2 10.48550/arXiv.1810.04805 --title2 "BERT: Pre-training of ..." \
  --out ./input
# 或直接：python3 scripts/build_corpus.py --paper1 ... --paper2 ... --out ./input
```

- 输出：`corpus-manifest.json` / `primary-material.json` / `secondary-material.json` / `material.json`（+ 默认 `case.json`、`task.md`，`--no-case` 可跳过）。
- 段落文本逐字保留原文（仅空白/连字符归一，与 quote 校验同一规则）；manifest 记录各文件落盘字节的真实 sha256。
- 段落切分：空行/换页切段；孤立页码行与坐标轴刻度数字行丢弃；段落起始的页码/章节号伪影（如 "2 During …"）在后接正常句子时剥除；表格行（数值单元格密集）合并为独立段落并标 `kind="table"`，其余段落 `kind="prose"`；标题行独立成段、不并入下文。
- 诚实性：PDF 无文本层（扫描件/图片，抽取正文 <200 字符）、pdftotext 缺失或失败时，不产出语料，写 `<out>/corpus-gaps.md` 声明缺口并以退出码 1 结束；TXT 输入直接读取，`--min-chars` 可调阈值。

## 跨篇合并理由（merge_rationale）要求

`kind=same_as` 且 `node_a/node_b` 属于**不同论文**时（即真正合并两个来源的实体），`check` 强制要求：

- `merge_rationale`：非空字符串，显式记录「为什么两处实体是同一对象」；
- `evidence`：`{quote, source_id, paragraph_id}` 完整记录，且 quote 必须通过段落级逐字校验。

缺一记 `missing_merge_rationale` / `missing_merge_evidence`，进入 `missing_information` 并使 status 降级——同名即合并不可追溯的行为在机械校验层被拦下。`conflict/distinct` 判定不受此约束（不合并无需合并理由）。

## 输入 / 输出

- 输入：`/input/`（`corpus-manifest.json`、`material.json`、`primary-material.json`、`secondary-material.json`、`case.json`、`task.md`）
- 输出：`/app/output/`
  - `graph.json` 节点/边/对齐/查询
  - `annotations.jsonl` 一行一条节点/边证据
  - `corpus.json` 统一段落库
  - `result.json` 16 字段结构化结果

## 调用步骤

```bash
python3 scripts/graph.py corpus    # 可选：把自己两份 PDF/TXT 构建成语料（见上）
python3 scripts/graph.py extract   # 读材料建段落库（source_id 经 corpus-manifest 解析，不按文件顺序猜测）
# 读 segments.json，分批写 work/part_1.json、part_2.json…（nodes/edges/alignments/queries）
python3 scripts/graph.py check     # 校验字段/词表/段落级逐字/可解析/查询≥3/跨篇误归因/跨篇合并理由/证据覆盖
# 只改 issues[] 对应条目
python3 scripts/graph.py finalize  # 无条件组装 graph.json + annotations + result.json
python3 scripts/graph.py selftest  # 11 个负例夹具 + 正例全通过回归（跨篇误归因/段落锚冲突/部分证据/跨篇合并缺理由/证据只覆盖部分论断等）
python3 scripts/graph.py demo      # 用 resources/demo_corpus.json + demo_graph.json 端到端跑一遍（不碰 /app/output）
```

## 限制与失败处理

- 定位用 `source_id` + `paragraph_id`（JATS 段落 ID），无 PDF 页码，不得自称页码。
- 未报告与源内冲突明确保留，不推断图像/补充附件/底层数据中的数值。
- 材料缺失/无法解析：写 degradation 且 `status=failed`，不伪造段落。
- 查询无结果：如实写 `results: []` 并注明。
- 查询证据覆盖是机械检查：evidence 条目声明 `covers` 时必须覆盖全部 results，未声明 `covers` 时无法机械判断「证据是否覆盖全部论断」，由人工在 finalize 前复核。
- 查询有结果但未绑定任何 evidence 记 `query_results_without_evidence`（fail），防止答案无出处。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。

## 变更记录

见 `CHANGELOG.md`。v1.1.2 摘要：

- 修复语料构建器段落切分：不再把整篇归一成单行后按 2500 字符硬切（此前会把表格行混入 run-on 文本、把页码如 "2 During …" 混进段落开头）；改为按空行/换页切段，表格行独立成 `kind="table"` 段落，段落起始页码/章节号伪影剥除，标题独立成段。
- 边 quote 警告放宽：`edge_quote_missing_endpoint_name` 仅在两端实体名称都未出现在 quote 时触发（单句只含一端不再告警），规则写入 conflict_strategy.md；selftest 增加该规则回归断言。

v1.1.1 摘要：

- 新增 `corpus` 子命令 + `scripts/build_corpus.py`：两份 PDF/TXT → JATS 段落语料（真实 sha256、无文本层时声明缺口不伪造）。
- 跨篇 `same_as` 合并强制 `merge_rationale` + 可核实 quote 证据；查询 evidence 新增 `covers` 覆盖检查与「有结果无证据」检查。
- selftest 从 8 个负例扩展到 11 个负例（跨篇合并缺理由、quote 在原文但段落号错、证据只覆盖部分论断）+ 正例含完整跨篇合并记录。

v1.1.0 校验改进摘要：

- 边必填字段新增 `direction`、`evidence_strength`；对齐/查询证据只填部分字段判失败。
- 同一 `(source_id, paragraph_id)` 锚对应冲突文本时，该位置无法核实任何引文，一律判 `bad_quote_or_misattributed`。
- finalize 总是对最终图谱重跑结构校验，不复用旧的 verification.json；`fill_contract` 按案例 output_contract 补齐产物并记录缺口，`case_id` 保留原始值（含数字 id）。
- 新增 `demo` 子命令与合成夹具（`resources/demo_corpus.json`、`resources/demo_graph.json`），零外部输入端到端验证。
- 新增 warning 检查：节点 quote 应含实体表述、边 quote 应同时含两端点表述；短段落（<20 字符但有 JATS 段落 id）不再被丢弃；来源元数据按实际文件归属记录。
- selftest 从 5 个负例扩展为 8 个负例（含段落锚冲突、部分证据、缺 direction/evidence_strength）+ 正例全通过回归，并断言触发的是**预期**问题类型。

合成材料用于本地回归；正式案例表现待平台核验。
