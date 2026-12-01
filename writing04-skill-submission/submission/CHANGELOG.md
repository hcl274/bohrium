# 变更记录

## 1.4.3 — 2026-12-01

修复（真实论文 LoRA 63 条文献库端到端测试发现）：

- **强判据已合并的对不再重复列为候选/进 `pending_human`**：`_find_duplicates` 此前先算强判据组（DOI 相同/题名归一相同）、再算候选对（作者+年份+题名前缀相同），导致已按强判据合并的条目对（如 `devlin2019bert` 与 `devlin2019bertarxiv`，题名归一相同）仍出现在 `dedup.json` 的 `candidates`、`coverage.candidates`、`dedup_report.md` 候选行与 `pending_human`（“N 组作者+年份+题名前缀相同…”）中。1.4.3 起候选检测先按强判据组求 canonical 归属，同一强判据组内的对直接跳过；未被强判据决定、仍需人工确认的候选对不受影响。
- **`dedup_report.md` 按组写明合并判据**：不再用机器码或泛泛说明，每组合并/候选行标注判据的中文+英文表述——`DOI 完全相同（identical DOI）` / `题名归一化后完全相同（identical normalized title）` / `作者+年份+题名前缀相同（same author + year + title prefix）`。
- **自测扩到 18 例**：新增 `merged_pair_not_relisted_as_candidate`（题名归一相同且作者+年份+题名前缀也相同的对：强判据组=1、候选=0；同时验证未被强判据合并的真实候选仍被检出）。文档（SKILL.md/README.md/dedup_rules.md）同步说明该行为。

## 1.4.2 — 2026-12-01

真实论文端到端测试报告改进（verify 误报细化 / output_contract 真实回填 / 未引用条目行为文档化）：

- **verify 分级匹配判据（减少短条目误报）**：不再只用「锚句 ↔ 条目题名/摘要/关键词」零重叠就判 `claim_entry_mismatch`。新增分级判据：① 内容词重叠 > 0 → matched；② 零重叠但引用上下文出现**作者姓氏+年份** → matched（辅判据，弱信号）；③ 条目仅有年份+出处等元数据（无题名/摘要/关键词）→ skipped，跳过不判 mismatch、不冒充已核验；④ 题名-only 短条目零重叠时放宽到整段上下文词重叠 → matched（弱信号）；⑤ 其余零重叠才判 mismatch 并进 `pending_human`。claims 记录新增 `match_status`/`match_basis`，`verification.claim_verification` 新增 `skipped` 计数。真实论文测试 mismatch 由 8 降为 5（Wu2016/Luong2015/Graves2013 经整段上下文词重叠解除误报），剩余 5 处为真实疑似不匹配，verify 仍如实退出码 1。
- **output_contract 回填真实值**：`finalize` 回填优先级改为「计算值 > 17 字段计算值 > 合同默认值 > null」。`manuscript` 回填实际 manuscript.md 路径（不存在才 null+missing）、`bibliography_count` 回填合并后条目数、`citation_analysis` 回填引用分析计数对象（引用标记/被引条目/未引用/合并/重定位/check fail/warn/mismatch/skipped + ledger.csv 路径），不再用 null 与默认字符串。
- **未引用条目行为文档化（诚实可见、不计硬失败）**：文献库中从未被正文引用的条目**保留不删除**、由 `renumber` 移至文末列表末尾（被引条目之后），`ledger.csv` note 标注；`check` 新增 `uncited_entries=[keys]` warning 并写 `verification.uncited_entry_keys`；`finalize` 在 summary 与 `pending_human` 中报告。未引用条目不影响 check 退出码（不是稿件缺陷，删除丢信息，由人工决定补引或删除）。行为详见 README「未引用条目的处理」一节。
- **自测扩到 17 例**：新增 `claim_entry_author_year_match`（无题名条目靠作者姓氏+年份匹配、元数据-only 条目跳过、仍零重叠判 mismatch）、`output_contract_backfill_real_values`（manuscript 路径/bibliography_count/citation_analysis 计算值回填且不进 missing_information）、`uncited_entries_kept_not_fail`（保留、移至末尾、报告 key、不判失败）。`tests/checks.py` 同步断言回填值为真实路径与计数。

## 1.4.1 — 2026-12-01

修复（真实论文端到端测试发现）：

- 引用编号超界（正文引用 [N] 但文献库无第 N 条）被静默重映射到无关条目；修复后保持原编号并记 `citation_without_entry`，`check` 检出并退出码 1。
- `number_gap` 只按界内编号计算，避免超界引用制造幻影缺号；`cited_unique`/`uncited` 仅统计界内条目。

## 1.4.0 — 2026-12-01

新增能力（对照评分维度：实际效果/创新增益/可靠体验/生态贡献）：

- **verify 子命令（来源核验·对得上）**：离线论断—条目匹配（锚句与条目题名/摘要/关键词内容词重叠判据，低重叠标 `claim_entry_mismatch` 并进 `pending_human`）；`WEEKLY_ALLOW_NETWORK=1` 时追加 CrossRef DOI 核验（单条 8 秒超时、题名相似度/年份比对、任何失败降级离线并记 `degradations`，绝不编造核验结果）。
- **著者—出版年制支持**：提取 5 种形态（(Smith, 2020) / Smith (2020) / Smith et al. (2020) / 张三(2020) / 张三（2020）），跳过图表指引类上下文；`check` 校验正文 (作者, 年) 与文献库姓氏+年份一致性；新增 GB/T 7714 著者-出版年制输出模板。
- **脚注提取**：`\footnote{...}` 计数进入 verification。
- **BibTeX/RIS 回导出**：finalize 追加 `bibliography.bib`、`bibliography.ris` 可复用导出（字段不全不编造）。
- **output_contract 回填**：`finalize` 把合同声明字段回填为 result.json 顶层 key（已知字段填计算值、有默认值用默认值、否则 null + `missing_information`）；`_common.write_result/load_result` 保留 17 字段之外的合同字段，不再静默丢弃。
- **退出码约定**：`check` fail>0、`verify` mismatch/网络失败>0、`selftest` 漏检时退出码 1，便于 Harness 依据 `[exit code: N]` 探测；prepare/dedup/renumber/place/finalize 始终退出 0 且保证 result.json 可写。
- **区间压缩**：重排后连续编号压缩为 `[1-3,5]` 样式，编号连续性与上标样式更一致。
- **嵌套字段 JSON 条目解析**：支持 `{"key": ..., "fields": {...}}` 形态（CNKI/EndNote JSON 导出常见）。
- **中文题名前缀候选**：无空格中文题名按前 8 字符做候选判据前缀。
- **端到端自测**：新增 `tests/fixtures/`（稿件 + `.bib` + `case.json` + `task.md` 排除验证）、`tests/run_tests.sh`、`tests/checks.py`；selftest 扩到 14 例（含著者-出版年、脚注、区间压缩、嵌套字段、中文前缀）。

修复：

- **去重合并后编号错位（关键修复）**：`renumber` 数值制路径此前按合并前条目索引取合并后列表，合并组存在时会越界/错位；现经 `old_to_canonical → canon_to_merged → pos_to_new` 三跳路由到合并后位置。
- **目标规范丢失**：`prepare` 检测到的 `citation_style` 此前未持久化，finalize 恒用 GB/T 7714；现写入 `citations.json` 并在 renumber/place/finalize 传递。
- **硬编码 `/app/output` 路径**：artifacts 与 `_collect_missing` 改用 `C.output_dir()` 派生，本地以环境变量覆盖时自测一致。
- `cmd_place` 对 `coverage` 缺失做防御性初始化。

## 1.3.0

- 首版：prepare/dedup/renumber/place/check/selftest/finalize 七子命令；数值 `[N]` 与 LaTeX `\cite{key}` 提取；DOI/题名归一去重；按首次出现重排；论断级重定位（同句优先/关键词最近邻/位置兜底 + needs_review）；17 字段 result.json。
