# papers-to-knowledge-graph

从两篇科研论文（JATS 段落 JSON 输入）抽取实体与关系、绑定证据、支持查询，输出可复核的知识图谱。
自带语料构建器：用户自己的两份 PDF/TXT（`pdftotext` 可用）可一键转成同构 JATS 段落语料。

## 解决什么问题

基础 Agent 建图谱的六个失败模式，本 Skill 用结构 + 校验固定：

1. 实体是模型常识补全 → 每个节点 `quote` 必须逐字在原文（v1.2.0 起由 `surface` 自动取证成整句 quote）。
2. 共现/综述转述/推测当直接证据 → 三档强度 `direct/reported/hedged` + 防升格 cue 检查。
3. 关系方向反/忽略条件 → 受控关系词表 + `direction` + `conditions` + 关系签名（主/宾类型白名单与必填 qualifiers）。
4. 同名误合并或重复建点 → `alignments[]`（same_as/conflict/distinct + basis）+ 情境层隔离（study/dataset/value 跨篇 same_as 一律拒绝）。
5. 只交一堆节点边、没有真实查询 → 至少 3 个查询 + 结果 + 证据；`query` 子命令 7 模板自动执行真实遍历。
6. 跨篇来源混淆 → 每节点/边独立 `source_id` + `paragraph_id`（JATS 段落 ID，非 PDF 页码）。

## 方法

实体/关系受控词表（含 concept/source_scoped 两层与关系签名）+ 规范化规则 + 冲突策略 + 证据规则 + 查询 playbook + 图谱 schema。单脚本多子命令（`corpus / extract / evince / check / query / selftest / demo / finalize`）。

- **证据自动取证**：模型写 `surface`（原文表述锚点），`evince` 从锚段落取含 surface 的整句作 quote（边扩到两端名称），模型 quote 仅兜底——逐字造假被结构性地消除。
- `check` 对每条节点/边做**段落级**逐字校验：quote 必须在其自称的 `source_id + paragraph_id` 段落里出现，跨篇误归因判 `bad_quote_or_misattributed`；同一段落锚对应冲突文本时该位置无法核实任何引文；边 quote 必须同时覆盖两端实体表述（缺一端判 fail）；跨篇 `same_as` 必须有 `merge_rationale` + 可核实证据，情境层实体跨篇 same_as 直接拒绝。
- **确定性兜底**：模型没写 part_*.json 时，finalize 用段落扫描+词表+cue 正则产出 AUTO_EXTRACT 基线（status 上限 partial），任何异常退出码 0、保存 partial。
  - **段落打分与预算（v1.3.0）**：每段打分 = 含数值数 + 方法词命中数 + 结果词命中数；`max_paragraphs`（case.json `params.max_paragraphs` 或 env `READING15_MAX_PARAGRAPHS`，默认不截断 = 恒不超请求预算）给定 k 时每篇只扫打分最高的 k 段；节点预算每篇 ≤ 22 按类型配比（method 8 > value 6 > dataset 3 > task 2 > researcher 3，余额按优先级回填），method 不再被 value/researcher 挤占。
  - **跨段 reports_value（v1.3.0）**：只建「方法 + 报告 cue（achieve/report/obtain/score/达到/取得）+ 数值」三件套——value 所在段或相邻同节段出现 method 才建边，quote 扩到覆盖两端句区间（跨段 = 两段整句换行拼接、逐字，锚定先段，check 机械核实两段各为原文子串）；无 method 或无 cue 不建边（不造假）。
- **增值产物**：`nodes.csv` / `edges.csv` / `graph.trig`（TriG）/ `coverage.md` / `query_results.json`，纯标准库生成。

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

## 情境层隔离（source_scoped）

实体分两层（`resources/vocab.json` 的 `layers`）：

- **概念层**（researcher/material/method/task/metric/conclusion）：可跨篇判 `same_as`（必须 merge_rationale + 证据）；
- **情境层**（study/dataset/value）：绑定单篇实验情境，**跨篇 `same_as` 一律拒绝**（记 `source_scoped_cross_paper_same_as`）。两篇论文各自报告的 "71%"、各自的数据集/实验设置不是同一对象，只能 distinct/conflict。

## 三档证据强度

- `direct` 论文自报事实；`reported` 转述他人结论（必填 conditions 注明来源）；`hedged` 推测表述（必填 conditions）。direct 的 quote 含转述/推测 cue 判 fail（防升格）。旧值 indirect/cited 自动迁移为 reported。

## 跨篇合并理由（merge_rationale）要求

`kind=same_as` 且 `node_a/node_b` 属于**不同论文**时（即真正合并两个来源的实体），`check` 强制要求：

- `merge_rationale`：非空字符串，显式记录「为什么两处实体是同一对象」；
- `evidence`：`{quote, source_id, paragraph_id}` 完整记录，且 quote 必须通过段落级逐字校验。

缺一记 `missing_merge_rationale` / `missing_merge_evidence`，进入 `missing_information` 并使 status 降级——同名即合并不可追溯的行为在机械校验层被拦下。情境层实体即使带齐两项也一律拒绝合并。`conflict/distinct` 判定不受此约束（不合并无需合并理由）。

## 输入 / 输出

- 输入：`/input/`（`corpus-manifest.json`、`material.json`、`primary-material.json`、`secondary-material.json`、`case.json`、`task.md`）
- 输出：`/app/output/`
  - `graph.json` 节点/边/对齐/查询
  - `annotations.jsonl` 一行一条节点/边证据
  - `corpus.json` 统一段落库
  - `result.json` 16 字段结构化结果
  - `nodes.csv` / `edges.csv` 证据表、`graph.trig` TriG 导出、`coverage.md` 覆盖摘要、`query_results.json` 自动查询结果

## 调用步骤

```bash
python3 scripts/graph.py corpus    # 可选：把自己两份 PDF/TXT 构建成语料（见上）
python3 scripts/graph.py extract   # 读材料建段落库（source_id 经 corpus-manifest 解析，不按文件顺序猜测）
# 读 segments.json，分批写 work/part_1.json、part_2.json…（nodes/edges/alignments/queries；quote 用 surface 自动取证）
python3 scripts/graph.py evince    # surface → 整句 quote（check/finalize 自动先跑，幂等）
python3 scripts/graph.py check     # 校验字段/词表/段落级逐字/可解析/查询≥3/跨篇误归因/合并理由/证据覆盖/情境层/关系签名/三档强度/边两端覆盖
# 只改 issues[] 对应条目
python3 scripts/graph.py query     # 自动查询：7 模板从图取参真实遍历（rows+evidence+limits）
python3 scripts/graph.py finalize  # 无条件组装 graph.json + annotations + result.json + csv/trig/coverage.md（无 part 时 AUTO_EXTRACT 兜底）
python3 scripts/graph.py selftest  # 17 个负例夹具 + 正例全通过回归（跨篇误归因/段落锚冲突/部分证据/跨篇合并缺理由/证据覆盖/情境层/关系签名/三档强度/边两端覆盖 + 跨段 reports_value 正反与段落打分/预算夹具）；env READING15_REGRESSION_INPUT=<输入目录> 时额外跑 SimCLR/BYOL r6 全链路回归（节点/边数不退化、fail 0、覆盖率 6/6）
python3 scripts/graph.py demo      # 用 resources/demo_corpus.json + demo_graph.json 端到端跑一遍（不碰 /app/output）
```

## 限制与失败处理

- 定位用 `source_id` + `paragraph_id`（JATS 段落 ID），无 PDF 页码，不得自称页码。
- 未报告与源内冲突明确保留，不推断图像/补充附件/底层数据中的数值。
- 材料缺失/无法解析：写 degradation 且 `status=failed`，不伪造段落。
- 查询无结果：如实写 `results: []` 并注明。
- 查询证据覆盖是机械检查：evidence 条目声明 `covers` 时必须覆盖全部 results，未声明 `covers` 时无法机械判断「证据是否覆盖全部论断」，由人工在 finalize 前复核。
- 查询有结果但未绑定任何 evidence 记 `query_results_without_evidence`（fail），防止答案无出处。
- 模型无输出：AUTO_EXTRACT 确定性兜底（status 上限 partial），脚本异常恒退出码 0。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。
真实案例「无 skill 基线 vs 本包」的量化对照见 `docs/usage-gain.md`。

## 变更记录

见 `CHANGELOG.md`。v1.3.1 摘要：

- AUTO_EXTRACT 数值结果（value）补抽：新增 `bits/dim` 单位 + 「Inception score / FID(score) + of/is/=/（ + 数字」窄句式，扩散/分数模型论文（DDPM×Score-SDE）的 IS/FID/bits-dim 数值不再漏抽（value 1→14、reports_value 0→5，fail 0）。
- 已知基线限制：method 名称小写/复数或裸缩写（diffusion models / DDPM）不被 `_AUTO_METHOD_RE` 抽取，" >" 块引用表格行未被语料构建器判为 table，导致 AUTO 基线的 reports_value 为同段配对且 metric 为占位；跨段 reports_value 仍由 selftest 夹具验证。

v1.3.0 摘要：

- AUTO_EXTRACT 跨段 reports_value：value 所在段或相邻同节段出现 method 且窗口含报告 cue（achieve/report/obtain/score/达到/取得）才建 method→value 边，quote 扩到两端句区间（跨段 = 两段整句换行拼接，逐字可核实）；无 method/无 cue 不建边（不造假）。
- 段落打分与预算：段落打分 = 含数值数 + 方法词命中数 + 结果词命中数；max_paragraphs（case params / env）给定 k 时每篇取 top-k 段，默认不截断（不超请求预算）；节点预算每篇 ≤ 22 按类型配比（method>value>dataset>task>researcher）+ 余额回填。
- 跨段 quote 机械校验（两段各为相邻段落原文子串、段1 句末标点收口）；selftest 新增跨段 reports_value 正反夹具与段落打分/预算夹具；env 门控 SimCLR/BYOL r6 全链路回归（44 节点/11 边，fail 0，覆盖率 6/6）。

v1.2.0 摘要：

- 证据自动取证（evince）：模型给 surface，脚本取整句 quote，逐字造假结构性消除。
- 情境层隔离：study/dataset/value 跨篇 same_as 一律拒绝。
- 确定性兜底：无 part_*.json 时 AUTO_EXTRACT 基线，任何异常退出码 0。
- 关系签名 + 必填 qualifiers（reports_value 必填 metric）；三档强度 direct/reported/hedged + 防升格。
- 边 quote 两端覆盖升 fail；query 子命令 7 模板真实遍历；finalize 导出 nodes.csv/edges.csv/TriG/coverage.md。
- docs/usage-gain.md 真实案例量化对照；selftest 扩到 17 负例 + 正例覆盖新规则。

v1.1.2 摘要：

- 修复语料构建器段落切分：不再把整篇归一成单行后按 2500 字符硬切（此前会把表格行混入 run-on 文本、把页码如 "2 During …" 混进段落开头）；改为按空行/换页切段，表格行独立成 `kind="table"` 段落，段落起始页码/章节号伪影剥除，标题独立成段。
- 边 quote 警告放宽（v1.2.0 又收紧为 fail）：`edge_quote_missing_endpoint_name` 仅在两端实体名称都未出现在 quote 时触发；selftest 增加该规则回归断言。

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

合成材料用于本地回归；正式案例表现待平台核验。
