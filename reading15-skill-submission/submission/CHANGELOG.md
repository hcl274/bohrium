# Changelog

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
