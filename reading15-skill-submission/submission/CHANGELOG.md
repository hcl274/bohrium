# Changelog

## v1.1.2 — 2026-12-01

- 修复 `build_corpus.py` 段落切分：旧版先把整篇文本归一成单行、再按 2500 字符硬切，导致表格行被混入 run-on 文本、页码/章节号被混进段落开头（如 "2 During …"）。现改为在原始文本上按空行/换页切段：
  - 孤立页码行（"2"）、整数序列行（"6 7 8 9 10 11"）与纯数字行（"0.55"）丢弃；
  - 表格行（数值单元格 ≥2 且占行内 token 至少一半）合并为独立段落，段落标 `kind="table"`（material.json / primary/secondary-material.json 段落新增 kind 字段，manifest 新增 `table_paragraph_count`），行间短标签（如被 -raw 拆行的 "AdapterL"）与紧邻短表头（如 "# layers # params"）并入表格段，表格行不再混入正文；
  - 段落起始的页码/章节号伪影（`^\d{1,3}\s+` 后接正常句子，如 "2 During …"）剥除；全大写/编号小标题（"5 EMPIRICAL EXPERIMENTS"、"1. Introduction"）独立成段、不并入下文；
  - 跨页断词（行尾 "-" + 下页小写词首，如 "lan- / guage"）重新合词；段落文本仍只做空白/连字符归一（与 quote 校验同规则），逐字可核实。
- `edge_quote_missing_endpoint_name` 警告放宽：仅当**两端实体名称都未出现**在边 quote 中才告警（单句常常无法同时包含两端名称，只含一端不再告警）；规则写入 `resources/conflict_strategy.md`。selftest 新增该规则回归断言（正例只含一端的边不告警、两端均缺的夹具必须告警），负例保持 11/11 + 正例全通过。
- 文档：SKILL.md/README 同步语料切分规则与警告规则。

## v1.1.1 — 2026-12-01

- 新增 `scripts/build_corpus.py` 语料构建器 + `graph.py corpus` 子命令（透传）：把用户自己的两份 PDF/TXT 构建成 corpus-manifest.json / primary-material.json / secondary-material.json / material.json（+默认 case.json/task.md），段落逐字保留（空白/连字符归一与 quote 校验同规则），manifest 记录各文件落盘字节的真实 sha256。诚实性：pdftotext 缺失、抽取失败或正文 <200 字符（无文本层）时不伪造段落，写 `corpus-gaps.md` 声明缺口并退出码 1。
- 跨篇合并理由强制：`kind=same_as` 且两端属于不同 source_id 时，`merge_rationale` 与完整 `evidence{quote,source_id,paragraph_id}`（段落级逐字可核实）为必填，缺一记 `missing_merge_rationale` / `missing_merge_evidence`，进入 `missing_information` 并使 status 降级；conflict/distinct 不受此约束。
- 查询证据覆盖：evidence 条目新增可选 `covers`（声明该证据支撑的结果 id），声明后必须覆盖全部 results，否则判 `query_evidence_partial_coverage`；results 非空但无任何 evidence 判 `query_results_without_evidence`。
- selftest 从 8 个负例扩展到 11 个负例（新增：跨篇合并缺理由、quote 在原文但段落号错、证据只覆盖部分论断）+ 正例新增跨篇 same_as 完整记录回归；demo 夹具的跨篇 same_as 补上 merge_rationale + 证据。
- 文档：README/SKILL.md 记录 corpus 子命令用法、跨篇合并理由要求与查询证据覆盖规则；schema.json、query_playbook.md、conflict_strategy.md 同步。

## v1.1.0 — 2026-12-01

- 边必填字段新增 `direction`、`evidence_strength`；缺失记 `missing_*` 并进入 `missing_information`。
- 对齐/查询 evidence 只填部分字段（缺 quote/source_id/paragraph_id 任一）判 `bad_quote_or_misattributed`，不再静默放过。
- 同一 `(source_id, paragraph_id)` 锚对应多份冲突文本时该位置无法核实任何引文，一律判 `bad_quote_or_misattributed`。
- finalize 总是对最终组装图谱重跑结构校验（不复用旧的 verification.json）。
- 新增 `fill_contract`：按案例 `output_contract` 声明字段回填产物（如 `graph`、`knowledge_graph`），缺失必填契约字段记入 `missing_information` 并降级 status；`case_id` 保留原始值（含数字 id）。
- 新增 `demo` 子命令 + 合成夹具（`resources/demo_corpus.json`、`resources/demo_graph.json`），零外部输入、零模型请求端到端跑通 extract→check→finalize 逻辑，不触碰 /app/output。
- selftest 从 5 个负例扩展为 8 个负例（段落锚冲突、部分证据、缺 direction/evidence_strength 等）+ 正例全通过回归，并断言每个夹具触发**预期**问题类型。
- 新增质量 warning：节点 quote 应包含该实体表述（`node_quote_missing_name`）、边 quote 应同时包含两端点表述（`edge_quote_missing_endpoint_name`）。
- 短段落（<20 字符但带 JATS 段落 id）不再被丢弃，保证短段落的 quote 仍可逐字核实。
- 来源元数据按段落实际所属文件记录（不再按来源顺序猜测 primary/secondary）；重复 extract 不再重复追加 `sources`。
- 文档：SKILL.md 增加模型请求预算规划（约 15 次/64 次）与增量更新协议（节点号段稳定、只增不改、全量重验）；新增 GITHUB_URL.txt、LICENSE、CHANGELOG。

## v1.0.0 — 初始版本

- 实体/关系受控词表、段落级逐字证据校验、跨篇误归因检测、alignments（same_as/conflict/distinct）、≥3 查询校验、status 由字段值计算、missing_information、无第三方依赖。
