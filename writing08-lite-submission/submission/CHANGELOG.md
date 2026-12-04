# Changelog

## 1.3.2（2026-12-01）

修复（评审意见 round-2 audit 第 1 项 + renumber 传播）：

- **renumber 自动传播**：删除来源后重编号不再只改正文/claim_map/sources，`gap_response_map`（`source_number`/`source_numbers` 字段，`basis_ids` 保留）、`comparison_matrix`（绑定被删来源的行删除并写入报告）、`sources.json` 的 `source_documents` 键与 `verification.json`（尽力同步）全部自动前移；`change_log.json` 每个移动编号各留一条记录（含被删来源一条），报告新增 `dropped_matrix_rows` / `gap_response_links_with_dropped_basis` / `moved_sources` / `rewritten_files`。
- **claim.quote 逐字核对被引来源自己的文件**：`_run_checks` 只在该引用来源的原文文件（`text/pdf_text`，规范化 + 连字符容差 `_quote_matches`）中核验引句；被引来源原文文件不在输入中（含只有摘要条目）时如实标 `quote_status=source_not_provided`（记 `claim_N_quote_source_not_provided` 警告），绝不冒充 `found_in_cited_source`；`finalize` 的 uncertainty 保留「转述一致仍需人工复核」诚实说明。
- `check`/`finalize` 在 `sources.json` 缺 `source_documents` 时用 `material_files` 重建（`_documents_for_sources`），避免引句核验被静默跳过。
- selftest 新增 `quote_file_fixture`（文件命中/未命中/文件缺失诚实标注）与 `renumber_propagation_fixture`（8 项传播断言 + change_log 逐号留痕）两个夹具。
- 版本字符串：`intro.py`/`_common.py` 增加 `__version__ = "1.3.2"`，`finalize` 写回 `result.runtime.script_versions`；`result_schema.json` 的 `quote_status` 枚举补 `source_not_provided`。

## 1.3.1（2026-12-01）

修复（来自真实论文端到端测试）：

- `_find_task_spec` 不再把 `genre` 与 `audience` 合并成一个键：此前 audience 会覆盖 genre（task_spec 中 genre 显示为 "peer reviewers"），现分别存为 `task_spec.genre` 与 `task_spec.audience`，并同时写入 `result.json` 顶层 `genre` / `audience` 字段。
- `result.json` 的 `output_contract` 不再只保留 case.json 的占位/null 模板：新增 `_fill_output_contract`，finalize 时把声明字段（如 `manuscript` / `claim_source_map` / `comparison_matrix`）用实际产物值回填，与顶层同名字段一致。
- selftest 新增 `task_spec_fixture`（genre/audience 拆分）与 `output_contract_fixture`（回填实际值）两个夹具。

## 1.3.0（2026-12-01）

新增：

- `renumber N` 子命令：删除来源后正文 `[M]`、`claim_map`、`sources.json` 统一前移，孤儿论断/清空映射写入报告与 `uncertainty`。
- `tick <requests> <elapsed_seconds>` 子命令：把模型请求数与耗时写回 `result.runtime`，效率增益可复核。
- 段落承接校验：相邻两段（背景→相关工作→空白→贡献）尾/头部无共享关键词记 `section_bridge_weak` 警告（不判 fail，短段跳过）。
- `evidence[].verified` 语义收紧：仅当「论断挂到带引用正文句 + 引句落在被引文献文本中」为 true；语义支撑由交叉核验清单人工/Agent 确认。
- SKILL.md 新增审稿模式交叉核验步骤与 resources/prompts.md「交叉核验（审稿模式）」严重度表。
- prompts.md 新增段落承接（钩子句/衔接句式）、著者—年份句式、双语与格式说明。
- checklist.md 补充承接、核验、过度断言、格式、renumber/tick 项。
- 新增 LICENSE（MIT）、CHANGELOG.md、GITHUB_URL.txt。

## 1.2.0（此前版本基线）

- 四段式模板 + 六条铁律 + 机械校验（四段齐全且按序/引用可回/分组比较/空白引用/贡献锚点/论断映射/禁用词表）。
- 16 必填顶层字段 + `missing_information` 的 result.json 骨架；status 由字段值与校验结果自洽判定。
- 引句 NFKC 规范化子串匹配；selftest 正/负例夹具。

## 吸收的既有改进（并入 1.3.0 基线的关键项）

- PDF 文本层按页读取（`pdftotext`，90 秒上限）；来源与文档按 `text_file`/文献键同名文件绑定，引句定位到文件/页/行。
- `starter_draft.md` 提前部分交付与 `finalize` 兜底（partial）。
- 著者—年份引用解析（APA/Harvard 映射回来源编号，`citation_style.py`）。
- 跨文献比较矩阵审计与空白回应对齐（`comparison_matrix.py`、`gap_response_alignment.json`）。
- 空白过度断言拦截（`gap_overclaims_literature`）、`required_sections` 支持、output_contract 字段回填。

## 1.3.3-lite (2026-12-04)

- **预算杀手修复**：prep 新增 `work/read_guide.md` 精读指南——每篇文献只给摘要/开头窗口(2.2KB)/结尾窗口(2.6KB)/任务节选，三篇合计 12–18KB，替代把全文（T5 单篇 211KB）倒入上下文；这是评委 "Partial credit / more complete" 的直接对策。
- SKILL.md 重写（35→68 行）：三步工作流不变，补回四段写作规格（分组比较维度、空白推导限定、贡献锚点、反模板禁用词），从 resources/prompts.md 提炼、不增加脚本步骤。
- 版本 1.3.2-lite → 1.3.3-lite。

## 1.3.4-lite (2026-12-04)

- **gap 两票制**（参考 2168858778-code/paper-intro-skill）：空白须引 ≥2 篇文献；comparison_matrix 中支撑文献须有非空 limitation_quote；空白措辞与局限原文须共享 ≥1 实词，否则 `gap_supported_by=` / `gap_not_derived_from_limitations` fail。
- **禁语四组正则**（参考 bailu-redleave/evidence-grounded-introduction-skill writing_config.json）：vague（空转）/ gap_overclaim（空白夸大）/ contrib_overclaim（贡献夸大）/ placeholder（占位符），中英双语带容差，check 硬拦截。
- SKILL.md 同步：两票制写法说明 + 贡献动词强度如实（propose≠improve）。
- 注：quote 数值/否定极性守卫未移植——我方 quote 校验本来就是逐字命中（严格于 bailu 的 0.85 模糊阈值+守卫），无需额外拦截。

## 1.3.5-lite (2026-12-04)

- **结构先行 + 抽取种子**（参考 Sumnesoon/bohrium-writing-08 与 zxcv905）：prep 用局限指示词正则从每篇全文扫出候选局限句，预填 claim_map.json（原子论断，quote 逐字）与 comparison_matrix.json（limitation_quote 已填）；starter_draft 升级为含真实内容的四段第一稿（背景=开头原句、相关工作=核心句+局限候选、空白=由局限原句拼出的推导句）。
- SKILL.md 改为四轮预算：读（read_guide+种子）→ 核对原子论断 → 从结构渲染正文 → check/finalize；引用编号机械附着，不再靠自觉。
- 种子只写不覆盖（文件已存在则跳过），Agent 职责从「写」变「核对+润色+补全」。
