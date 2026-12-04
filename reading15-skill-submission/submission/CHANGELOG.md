# Changelog

## v1.3.1 — 2026-12-03

- 第 7 轮新论文自测（DDPM × Score-SDE，同领域两篇扩散/分数生成模型，预抽取 TXT 经 `corpus` 子命令建语料：77+143 段、11+21 表段）。无 LLM part_*.json，`finalize` 走确定性 AUTO_EXTRACT 兜底：37 节点 / 24 边 / 1 对齐（distinct）/ 3 查询，结构校验 fail 0、覆盖率 6/6、status=partial（AUTO 封顶）。核验通过：无跨篇边、无跨篇 same_as（value 一律 distinct）、节点 quote 为整句且逐字、query_results.json 7 模板真实遍历、9 产物齐全。
- **修复 AUTO_EXTRACT 对「无 %/BLEU 单位」数值结果的漏抽**：扩散模型论文常报告 Inception score（9.46/9.89）、FID（3.17/2.20）、bits/dim（2.99）这类不带 %/BLEU/F1 等单位的测量值，旧 `_AUTO_VALUE_RE` 只认「数字 + 单位」，DDPM×Score-SDE 上仅抽到 1 个 value（"90%"）、reports_value 边为 0。现将 `bits/dim` 加入单位表，并新增 `_AUTO_VALUE_METRIC_RE`（只认「Inception score / FID(score) + of/is/=/（ + 数字」窄句式，避免把方程号/页码/引用号当数值）。复测：value 1→14、reports_value 0→5（DDPM model→9.89/2.20/2.45/2.78/2.41），fail 0、覆盖率 6/6。
- 已知基线限制（不判 bug）：本批论文 method 名称多为小写/复数（"diffusion models"/"score-based models"）或裸缩写（DDPM），`_AUTO_METHOD_RE` 仅认「大写短语 + 单数 method/model」；且 markdown 抽取的 ">" 块引用表格行未被语料构建器判为 table，表格与正文合并成超长段，导致上述 reports_value 边为同段配对、metric 为「AUTO_EXTRACT 未标注指标」。跨段 reports_value 仍由 selftest 正反夹具验证通过；SimCLR×BYOL r6 全链路回归不受影响（44 节点/11 边，fail 0）。
- selftest 17/17 负例 + 正例 + 跨段 reports_value/段落打分预算夹具 + demo 全通过；env `READING15_REGRESSION_INPUT` 复测 r6 回归仍通过。
- 版本 1.3.0 → 1.3.1（graph.py / build_corpus.py / SKILL.md frontmatter）。未提交平台、未推 GitHub。

## v1.3.0 — 2026-12-03

- **修复数值密集论文 AUTO_EXTRACT 的 reports_value 边过少**（r4/r6 遗留 ①）：旧版只在同段「method 出现在 value 之前 + 段间 cue」时建边，数值在表段/摘要段时几乎建不出边，且允许 dataset→value 这类弱证据边。现改为专属通道：对每个 value 节点，在「value 所在段（该数值名称在原文逐字出现的任意段）或相邻同节段」找 method 名称，窗口（value 句 ∪ method 句，或跨段两整句）含报告 cue（achieve/report/obtain/score/达到/取得，新增中文 cue）才建 method→value 边；quote 扩到覆盖两端句区间——跨段 = 先段整句 + "\n" + 后段整句（逐字拼接、锚定先段），新增 `_quote_ok_spanning` 机械校验（两段各为相邻段落原文子串且段 1 以句末标点收口，防碎片拼接）；无 method 或无 cue 一律不建边（不造假）。每个 value 节点最多 1 条 reports_value 边（同段优先、quote 最短）。SimCLR×BYOL r6 复测：reports_value 由旧版 4 条 dataset→value 变为 6 条 method→value（Our method→76.5%/85.8%/7%、SimCLR model→1%/10%、ResNet-50 model→100% 等，跨段 quote 如 "Our method, SimCLR, is shown in bold.\nUnder the linear evaluation protocol, SimCLR achieves 76.5% top-1 accuracy…"），总边数 6→11，fail 0、覆盖率 6/6。
- **段落打分与预算（r4/r6 遗留 ②）**：extract 前每段打分 = 含数值数 + 方法词命中数 + 结果词命中数；`max_paragraphs` 参数（case.json `params.max_paragraphs`/`params.max-paragraphs` 递归查找 > env `READING15_MAX_PARAGRAPHS` > 默认不截断 = 恒不超请求预算）给定 k 时每篇只扫打分最高的 k 段，其余段落不进入抽取；`part_auto.json` 记录 `paragraph_budget`（max_paragraphs/scanned/total/类型配比）供追溯。实测 env k=20：扫描 40/275 段、44 节点/14 边；case params k=15：30/275 段、42 节点/12 边，均 fail 0。
- **节点预算按类型配比（r4/r6 遗留 ③）**：固定 22 个/篇的「先扫先得」改为类型配比封顶（method 8 > value 6 > dataset 3 > task 2 > researcher 3，每篇合计 ≤ 22），未用完的余额按该优先级回填给仍有候选的类型。SimCLR×BYOL 复测：节点仍 44 个，但 method 由 5→15、researcher 由 14→3、dataset 2→6，value/researcher 不再挤占 method 配额。
- **修复同段配对排序崩溃**：`occ.sort()` 在两端名称同起点时比较 dict 触发 TypeError（新配比下 "ResNet-50 architecture" 与 "ResNet-50 model" 同起点必现），改为按 (起点, 终点, 节点 id) 排序。
- selftest 新增：跨段 reports_value 正反夹具（正例=相邻同节段 method+报告 cue 建边且跨段 quote 通过校验；反例=无 cue 不建、节标题隔开不建）+ 同段通道回归 + 段落打分/预算夹具（top-k 截断、类型配比下 method 保底入选）；env `READING15_REGRESSION_INPUT=<r6 输入目录>` 时额外跑 SimCLR/BYOL 全链路回归（临时目录 extract→evince→finalize，断言节点 ≥44、边 ≥6、fail 0、覆盖率 6/6）。17/17 负例 + 正例 + 新夹具全通过。
- 版本 1.2.6 → 1.3.0（graph.py / build_corpus.py / SKILL.md frontmatter）。未提交平台、未推 GitHub。

## v1.2.6 — 2026-12-03

- 第 6 轮新论文自测（SimCLR × BYOL，同领域两篇自监督学习，预抽取 TXT 经 `corpus` 子命令建语料：101+174 段、32+39 表段）。无 LLM part_*.json，`finalize` 走确定性 AUTO_EXTRACT 兜底：44 节点 / 6 边 / 2 对齐（distinct）/ 3 查询，结构校验 fail 0、覆盖率 6/6、status=partial（AUTO 封顶）。核验通过：无跨篇边、无跨篇 same_as（情境层 value 一律 distinct）、44 节点 quote 全部为整句且逐字、6 边 quote 句边界对齐且覆盖两端、query_results.json 7 模板真实遍历、9 产物齐全。
- **修复 Markdown 标题与正文粘连**：`build_corpus._looks_heading` 不识别 `## 6 Conclusion` 这类 Markdown 标题（首字母大写但非全大写、且以 `#` 开头不匹配编号标题正则），标题被并入下一段正文，衍生 "Conclusion We" 之类伪实体（SimCLR/BYOL 实测）。现标题识别前先剥 `#{1,6}` 前缀，`## 6 Conclusion` 等正确独立成段（SimCLR 89→101 段、BYOL 167→174 段）。
- **修复 AUTO_EXTRACT 把首人称代词当研究者**：`_AUTO_RES_RE` 匹配 "We proposed/introduced ..." 句式时把 "We" 误抽为 researcher。现对 `we/i/they/it/the/this/these/those/our/their` 做停用词跳过，仅影响 AUTO 规则基线（模型路径不受影响）。
- selftest 17/17 负例 + 正例全通过，demo 通过；v1.2.6 复测 SimCLR×BYOL AUTO_EXTRACT 兜底路径 fail 0。
- 版本 1.2.5 → 1.2.6（graph.py / build_corpus.py / SKILL.md frontmatter）。

## v1.2.5 — 2026-12-03

- 第 5 轮新论文自测（DenseNet × Xception，两篇预抽取 TXT 经 `corpus` 子命令建语料：40+31 段、8+1 表段）。无 LLM part_*.json，`finalize` 走确定性 AUTO_EXTRACT 兜底：44 节点 / 19 边 / 1 对齐（distinct）/ 3 查询，结构校验 fail 0、覆盖率 6/6、status=partial（AUTO 封顶）。核验通过：无跨篇边、无跨篇 same_as、节点 quote 为整句、边 quote 为句边界区间且覆盖两端、query_results.json 7 模板真实遍历、nodes.csv/edges.csv/graph.trig/coverage.md/annotations.jsonl 等 9 产物齐全。
- **修复整句 quote 被缩写句点截断**：`_sentence_spans` 用 `[.!?]+\s` 裸切句，把 "et al."/"e.g."/"i.e."/"Eq."/"vs." 等缩写句点误当句边界，导致节点/边 quote 碎成 "in 2014 [8] and Wang et al."、"Jin et al." 之类不完整片段（DenseNet×Xception 上 6 节点 + 4 边受影响）。现切句时跳过常见学术缩写句点，节点 quote 恢复为完整整句，边 quote 恢复为句边界对齐区间。
- selftest 新增缩写句点回归（`et al./e.g./i.e./Eq.` 不切句），17/17 负例 + 正例 + 新回归全通过，demo 通过。
- 版本 1.2.4 → 1.2.5（graph.py / build_corpus.py / SKILL.md frontmatter）。

## v1.2.4 — 2026-12-03

- 第 4 轮新论文自测（MobileNets × EfficientNet，两篇预抽取 TXT 经 `corpus` 子命令建语料：57+67 段、13+15 表段）。无 LLM part_*.json，`finalize` 走确定性 AUTO_EXTRACT 兜底：44 节点 / 1 边 / 1 对齐 / 3 查询，结构校验 fail 0、覆盖率 6/6、status=partial（AUTO 封顶）。selftest 17/17 负例 + 正例全通过，demo 通过。
- 复测确认 v1.2.3 数值正则修复在 MobileNet/EfficientNet 上生效：百分比数值（94.86%/74.59%/71.7%/84.3%/91.7%/98.8% 等）均被正确抽取为 `value` 节点，`values_by_paper` 自动查询不再空转。
- **已知基线限制（不判 bug，AUTO_EXTRACT 为规则兜底）**：数值密集的 CNN 论文中 `value`/`researcher` 节点先占满每篇 22 个节点预算，且 `reports_value` 需「同段 method 出现在 value 之前 + 报告 cue」才建边，导致 AUTO 基线仅 1 条边；模型路径不受影响。status 已诚实封顶 partial，不虚报。
- 版本 1.2.3 → 1.2.4（graph.py / build_corpus.py / SKILL.md frontmatter）。

## v1.2.3 — 2026-12-03

- **修复 AUTO_EXTRACT 数值实体（value）正则对百分比的漏报**：`_AUTO_VALUE_RE` 尾部用 `\b` 收口，而 `%` 是非单词字符，`\b` 在 `%` 之后永远无边界，导致 ML 论文中最常见的数值结果（如 "2.86%"/"4.9%"/"15%"/"80.5%"）全部无法命中，`value` 节点、`reports_value` 边与 `values_by_paper` 自动查询随之空转。现改为 `(?![A-Za-z0-9])` 收口（对 F1/BLEU/EM/ppl/points 等单词单位行为不变），百分比数值可正常抽取。AdamW×BatchNorm 第三轮自测 AUTO_EXTRACT 兜底路径复测通过（fail 0，status=partial 按设计封顶）。
- 版本 1.2.2 → 1.2.3（graph.py / build_corpus.py / SKILL.md frontmatter）。selftest 17/17 负例 + 正例全通过。

## v1.2.2 — 2026-12-03

- **修复 AUTO_EXTRACT 兜底查询的 results/evidence 越界**：v1.2.1 只给补位查询补了 evidence，但 `results` 仍为全量、`evidence.covers` 只覆盖前 20 条（hub 邻居查询同理只覆盖前 10 条），当孤立节点/邻居超过截断上限时仍会被自家 check 记 `query_evidence_partial_coverage`（DCGAN×SRGAN 兜底实测 fail 1）。现 results 与 evidence 同界截断，并在孤立节点为空时退化为全量节点查询（避免空 results 触发 `missing_results`），AUTO_EXTRACT 基线实测 fail 0。
- 版本 1.2.1 → 1.2.2（graph.py / build_corpus.py / SKILL.md frontmatter）。selftest 17/17 负例 + 正例全通过；DCGAN×SRGAN 模型路径（38 节点/16 边/5 查询/2 对齐，status=ok）与 AUTO_EXTRACT 兜底路径（partial，fail 0）双双复测通过。

## v1.2.1 — 2026-12-03

- **修复 AUTO_EXTRACT 基线自相矛盾**：兜底查询补齐第 3 条时（如「孤立节点」补位查询）旧版只给 results 不给 evidence，被自家 check 记 `query_results_without_evidence`（fail）——确定性兜底图永不满足自身校验。现补位查询为每个结果绑定节点自身 quote 证据（`covers` 全覆盖），AUTO_EXTRACT 基线可自洽通过校验（新案例 DCGAN×SRGAN 复测：fail 0，status 仍按设计封顶 partial）。
- **修复 corpus 构建对「文本层可读但结构损坏 PDF」的硬失败**：pdftotext 以非 0 退出码结束但已抽出 ≥ min_chars 文本（如缺 trailer dictionary 的 PDF）时，旧版直接判缺口退出码 1；现按可用文本继续构建，同时把工具报错写入 `corpus-gaps.md`（非阻断提示，要求人工复核文本完整性），不再静默也非一刀切拒绝。
- **修复成功重建后残留陈旧 corpus-gaps.md**：上一次失败运行留下的缺口声明在后续成功构建后不再残留（成功且无提示时删除；有非阻断提示时重写为该次提示）。
- 版本 1.2.0 → 1.2.1（graph.py / build_corpus.py / SKILL.md frontmatter）。selftest 17/17 负例 + 正例全通过；DCGAN×SRGAN 全新自测案例（38 节点/16 边/5 查询/2 对齐，status=ok）与 AUTO_EXTRACT 兜底路径（partial）双双复测通过。

## v1.2.0 — 2026-12-03

- **证据自动取证（evince 子命令）**：模型只给 `source_id + paragraph_id + surface`（原文表述锚点），脚本从该段落取含 surface 的整句作 quote，边优先取覆盖两端名称的整句/最小区间；模型手写 quote 仅作兜底（仍须逐字通过段落级校验）。消除逐字造假与「修 quote」的模型请求消耗。check/finalize 自动先跑 evince（幂等），写 `work/evince_report.json`。
- **情境层隔离**：vocab.json 新增 `layers`（concept / source_scoped）与新实体类型 `study`/`dataset`/`value`（情境层）。source_scoped 类型跨篇 `same_as` 一律拒绝并记 `source_scoped_cross_paper_same_as`——两篇论文各自的实验情境/数据集/数值（如都报 71%）永不合并。
- **确定性兜底（AUTO_EXTRACT）**：finalize 前若无 part_*.json，用段落扫描 + 词表 + cue 正则产出基线图（写 `part_auto.json`，provenance=AUTO_EXTRACT，status 上限 partial）；任何异常仍退出码 0、保存 partial result。
- **关系签名 + 必填 qualifiers**：vocab.json 每种关系带主/宾类型白名单与必填 qualifiers（新增 `reports_value` 关系，必填 `metric`；compares/outperforms/contradicts 必填 `conditions`），check 不符即拒（`relation_type_mismatch` / `missing_qualifier_*`）。
- **三档证据强度 direct/reported/hedged**：转述标 reported、推测标 hedged，两者必须带 conditions；direct 的 quote 含转述/推测 cue 判 `direct_with_attribution_cue`/`direct_with_hedge_cue`（防升格）。旧值 indirect/cited 由 evince 自动迁移为 reported。
- **边证据两端覆盖升 fail**：边 quote 缺任一端实体表述即拒（`edge_quote_missing_endpoint_name`），evince 自动尝试扩 quote 至两端；不再是 warning。
- **自动查询执行（query 子命令）**：7 个模板从图取参（度数最高节点、最多关系等）真实遍历，输出 rows + evidence + limits 到 `query_results.json`（finalize 自动执行）。
- **增值产物**：finalize 导出 `nodes.csv`、`edges.csv`、`graph.trig`（TriG）、`coverage.md`，纯标准库文本生成，无第三方依赖。
- **docs/usage-gain.md**：真实案例（Attention Is All You Need × BERT，247 段）「无 skill 基线 vs 本包」对照，量化实体/关系/证据覆盖率差。
- selftest 从 11 个负例扩展到 17 个（边两端覆盖、情境层隔离、关系签名、必填 qualifiers、防升格、reported 缺 conditions 反例）+ 正例覆盖三档强度/reports_value/情境层对齐回归；demo 夹具通过全部新检查。
- 文档：SKILL.md/README/schema.json/conflict_strategy.md/query_playbook.md 同步 v1.2.0 规则。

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
