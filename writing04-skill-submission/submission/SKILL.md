---
name: citation-management
description: 从稿件与文献库（BibTeX/RIS/JSON）出发，完成引用提取（数值 [N]、LaTeX \cite{key}、著者—出版年、脚注，并排除方程号等非引用数字）、确定性去重、事务式编号同步（base_sha256 + 预期文本核验 + 一次性 old→new 映射 + before/after 审计快照，失败非零退出不写主稿）、论断级引用重定位（缩写感知句切分：et al./Fig./e.g./i.e./vs. 等缩写句点不误切，把段末整段引用落到具体论断句并产出 citation_placement 映射，needs_review 决策与位置分离记录）、论断支持五档核验（direct/partial/background/contradicts/unverified + evidence_depth，按主体—条件—方法—方向/数值—适用范围拆句核对）、DOI 三态核验（解析成功但题名不符=mismatch、解析失败=uncertainty，保留原始 DOI 并记录字段级修正）、计划式编辑锚点（零宽插入 + anchor 定位防草稿漂移）、格式转换（GB/T 7714 / 著者-出版年制 / APA）与正文—文献一致性核验，交付可继续编辑的稿件与同步文献表（manuscript.md / bibliography.csv / bibliography.bib / bibliography.ris / ledger.csv / dedup_report.md / citation_placement.json）。当任务涉及参考文献、引用管理、编号更新、文献去重、格式转换、引用核验时使用。触发词：参考文献、引用、citation、reference、bibliography、去重、编号、重定位、核验、GB/T 7714、APA。不适用：纯写作/润色；联网核验仅在 WEEKLY_ALLOW_NETWORK=1 时按需启用（本 Skill 默认离线，不承诺联网核验）。
version: 1.6.1
license: MIT
---

# 参考文献与引用管理 Skill

逐条读 `output_contract`（在 `case.json` 的 `output_contract`/`output_schema`/`contract`、`resources/result_schema.json`、`examples/example_result.json` 里找），抠出确切字段名与 JSON key 再回填：`result.json` 的 17 个顶层 key（`case_id/status/summary/artifacts/primary_result/evidence/sources/coverage/verification/uncertainty/pending_human/errors/degradations/changes/runtime/output_contract/missing_information`），以及 `primary_result.citations[]`、`primary_result.bibliography[]`、`primary_result.citation_placement`、`evidence[]`。`finalize` 会把 `output_contract` 声明的每个字段回填为 result.json 顶层 key，优先级为：**计算值（实际产物路径与计数，如 `manuscript`→manuscript.md 路径、`bibliography_count`→合并后条目数、`citation_analysis`→引用分析计数对象）> 17 个已知字段计算值 > 合同默认值 > null**（null 一律写入 `missing_information`，绝不静默丢弃）。`status` 由实际字段值算出：有条目 + 校验 fail=0 + 必填字段齐全才 `ok`，缺必填字段就进 `missing_information` 并降 `partial`/`failed`。

四个硬约束：

- **挂得对**：引用插到真正需要来源支撑的论断句；`cite.py place` 用确定性规则把「段末整段引用」重定位到具体论断句，并逐条产出「引用标记 → 条目 → 论断句 quote + 原文位置」的 `citation_placement` 映射（不确定标 `needs_review`，不硬搬）。句切分按大小写敏感缩写句点表跳过 `et al./Fig./Eq./cf./e.g./i.e./vs./Sec./Sect./Ref./no.`（1.6.0），`…Kolesnikov et al. [14]` 这类引用不会再被拆成裸尾引用；needs_review 决策与位置分离记录（1.6.0）：每条决策只在触发它的段末位置标一次，summary/warn 计数与 `pending_human` 决策数一致。
- **编得顺**：插入/删除/调序后，正文编号与文末列表同步、连续、样式一致（数值制 `[N]` 按首次出现重排，连续编号压缩为区间 `[1-3,5]`；LaTeX `\cite{key}` 按首次出现同步文末列表并校验 key 存在；去重合并后按合并后条目位置编号）。**renumber 为事务式更新（1.5.0）**：重编号前对稿件算 `base_sha256`，逐条 old→new 映射经**预期文本核验**后**一次性应用**（禁连续全局替换防编号碰撞），应用后核验每个新标记落在预期偏移处，生成 before/after 审计快照 `work/citation_audit.json`（+历史 `citation_audit.jsonl`）；任一步失败**非零退出且不写主稿**。**未被正文引用的条目不删除**：保留并移至文末列表末尾（在被引条目之后），在 `verification.uncited_entries`/`uncited_entry_keys`、`coverage.uncited`、warnings、`ledger.csv`（note 标注）与 `pending_human` 中如实报告，**不计为硬失败**（未引用条目不是稿件缺陷，删除反而丢信息，由人工决定补引或删除）。
- **收得净**：同一文献的中英文题名/预印本与正式版/不同数据库导出合并成一条并给依据；DOI 相同 / 题名归一相同（且作者或年份一致）为强判据自动合并，题名相同但作者与年份均不同仅候选（同名不同文献，1.5.5），作者+年份+题名前缀（中文题名按前 8 字符）仅候选，不自动合并；已被强判据合并的条目对不再重复列为候选（1.4.3）。
- **对得上**：每条引用可回文献库条目，DOI 格式校验，缺失字段标 `unknown`，不编造；`cite.py verify` 用**论断支持五档**（1.5.0：direct/partial/background/contradicts/unverified + evidence_depth metadata/abstract/fulltext，离线仅前两者）核验每条引用：按「主体—条件—方法—方向/数值—适用范围」拆句，内容词重叠（带轻量前缀容错、排除 task/model 等通用词）+ 首字母缩写对齐（GELU↔Gaussian Error Linear Units）+ 数值对齐 + 否定词冲突检测分级判定；`contradicts`（否定词之后、且与条目内容词之间至多夹 1 词时出现条目内容词，1.5.4 起方向化、1.6.1 起夹词数收紧）判 `claim_entry_mismatch` 硬失败并退出码 1，`unverified`（无任何离线证据）只进 `pending_human` 待人工复核、不判失败，元数据-only 条目跳过不判；`WEEKLY_ALLOW_NETWORK=1` 时追加 CrossRef DOI **三态核验**（verified/mismatch/uncertainty，单条 8 秒超时，保留原始 DOI 字符串与字段级修正记录，任何失败降级离线并记入 `degradations`）。离线判据只能检出疑似问题、不能证明匹配，逐句判定以人工复核为准——无法核验的引用在产物中标 `[CITATION NEEDED]`。

## 每条引用的核验流程（自 1.4.0，1.5.0 起五档判定）

对正文每个引用标记按固定流程走，任一步失败即标注、不静默：

1. **定位**：引用插到具体论断句（`place`），产出 quote + 原文位置。
2. **回录**：每个 `[N]` / `\cite{key}` / 著者—出版年标记必须能回文献库条目（`check`）；方程号/图表号等**非引用数字**（如 equation [7]）由 `prepare` 排除并记录在 `citations.json` 的 `non_citation_offsets`（1.5.0）。
3. **匹配（五档）**：按「主体—条件—方法—方向/数值—适用范围」拆句，输出 direct / partial / background / contradicts / unverified + evidence_depth（`verify`，1.5.0 起替换 1.4.x 内容词重叠二元判定）。
4. **元数据**：DOI 格式校验 + 字段缺失标 `unknown`；网络开启时 CrossRef 三态核验（verified/mismatch/uncertainty，保留原始 DOI 字符串与字段级修正）。
5. **标注**：离线无法判定真实性的条目在报告与 `pending_human` 中明确标注，不冒充已核验。

## 运行契约（Harbor）

- 输入 `/input`：稿件（`.md/.txt/.tex/.docx` 或 `case.json` 内嵌正文；**`task.md`/`README` 不是稿件，脚本已排除**；`.docx` 用 python-docx 抽纯文本后处理）、文献库（`.bib/.ris/.json`，含嵌套 `fields` 形态的 JSON 导出）、目标规范（GB/T 7714 / GB/T 7714 著者-出版年制 / APA，从 `case.json` 的 `citation_style`/`style` 读取）、`case.json`、`task.md`。
- 工作 `/app/work`：`citations.json`、`bibliography.json`、`manuscript.json`、`dedup.json`、`ledger.json`、`citation_placement.json`、`verification.json`、`verification_claim.json`。
- 输出 `/app/output`：`manuscript.md`、`bibliography.csv`、`bibliography.bib`、`bibliography.ris`、`ledger.csv`、`dedup_report.md`、`citation_placement.json`、`result.json`（17 字段 + `output_contract` 回填 + `case_id` + `missing_information`）。

## Workflow

1. **读契约与输入**：读 `case.json`/`task.md` 的 `output_contract` 与 `citation_style`/`style`，确定必填字段与目标规范（缺省 GB/T 7714；含“著者-出版年/author-year”提示则 GB/T 7714 著者-出版年制）；`_find_manuscript` 发现稿件（排除 `task.md`/`README`，`.docx` 用 python-docx 抽文本），`_load_bibliography` 解析 `.bib/.ris/.json` 文献库。
2. **解析**：`python3 /skills/weekly-skill/scripts/cite.py prepare`。提取正文引用（数值 `[N]`、LaTeX `\cite{key}`、著者—出版年 5 种形态、`\footnote`，按首次出现顺序）与文献条目，写 `work/citations.json`（含 `style`）+ `work/bibliography.json`，并落盘早期 partial result。
3. **去重**：`python3 /skills/weekly-skill/scripts/cite.py dedup`。按 `resources/dedup_rules.md` 确定性合并：DOI 相同 / 题名归一相同（且作者或年份一致）→ 合并并给 `basis`+`evidence`；题名相同但作者与年份均不同 → 仅候选，写入 `pending_human`，不误合并（同名不同文献，1.5.5）；作者+年份+题名前缀相同 → 仅候选，写入 `pending_human`，不误合并；**已被强判据合并的条目对不再重复列为候选/写入 `pending_human`（1.4.3）**。
4. **编号同步（事务式）**：`python3 /skills/weekly-skill/scripts/cite.py renumber`。数值制按正文首次出现顺序重排文末列表并改写正文 `[N]`（一句多引/区间引用都处理，合并后条目用合并后位置编号；方程号等非引用数字不改写并在审计中记录）；LaTeX 保留 `\cite{key}` 源码、按首次出现同步文末列表；缺条目 key 记 `key_without_entry`。**1.5.0 事务护栏**：先对稿件算 `base_sha256`，逐条 old→new 映射经预期文本核验后一次性应用，检测编号碰撞（不同 canonical 条目不得映射到同一新编号，合并组除外），应用后核验预期文本，写 `work/citation_audit.json`（before/after 标记快照 + 双哈希）；失败**退出码 1 且不写主稿**（result.json 仍落盘 error），修复后重跑。
5. **论断级引用重定位**：`python3 /skills/weekly-skill/scripts/cite.py place`（**必须在 renumber 之后执行**）。识别「段末整段引用」与「无引用论断句」，按同句优先 → 关键词最近邻 → 位置兜底把 `[N]` 落到具体论断句；随后再按首次出现重排；不确定（无目标/多句一引/引用多于论断句）标 `needs_review` 并保持原位。句切分按缩写句点表执行（1.6.0：`et al./Fig./Eq./cf./e.g./i.e./vs./Sec./Sect./Ref./no.` 不是句末，`et al.` 后随大写词仍按真句末切分），needs_review 决策与位置分离（每条决策只标触发位置，`summary.needs_review`=决策数）。
6. **机械核验**：`python3 /skills/weekly-skill/scripts/cite.py check`。跑 `## Validation` 里的全部检查；读 `verification.json` 的 `issues[]`，只改 fail 项后重跑 check。**check 存在 fail 时退出码 1**——看到 `[exit code: 1]` 就修复后重跑。
7. **来源核验（对得上，五档）**：`python3 /skills/weekly-skill/scripts/cite.py verify`。论断支持五档（direct/partial/background/contradicts/unverified + evidence_depth）+ 可选 CrossRef DOI 三态核验（`WEEKLY_ALLOW_NETWORK=1` 时启用）；存在 `contradicts`（判 `claim_entry_mismatch`）或网络核验失败时退出码 1，问题写入 `pending_human`/`degradations`；`unverified` 只进 `pending_human` 不退出非零。
8. **无条件收尾（状态自洽）**：`python3 /skills/weekly-skill/scripts/cite.py finalize`。组装 `manuscript.md` + `bibliography.csv/.bib/.ris` + `ledger.csv` + `dedup_report.md` + `citation_placement.json`，回填 `output_contract` 字段，汇总 `missing_information`，由 `entry_count/fail_count/missing_information` 算 `ok/partial/failed`，写 `result.json`。`dedup_report.md` 每组合并写明合并判据（DOI 完全相同 / 题名归一化后完全相同且作者或年份一致 / 题名相同但作者与年份均不同 / 作者+年份+题名前缀相同），不再用泛泛说明（1.4.3、1.5.5）。
9. **计划式编辑（可选，1.5.0）**：改稿/插入新引用用 `cite.py anchor` 生成 quote+offset 锚点（`work/anchor_map.json`），外部改稿后 `cite.py anchor --reapply` 按 quote 重定位标记并报告漂移（drift）清单；`cite.py insert <anchor_id> <number>` 在锚点处零宽插入新引用 `[N]`（锚点无法精确定位则退出码 1 且不改稿），插入后重跑 `renumber` 恢复编号连续。
10. **负路径自测**：`python3 /skills/weekly-skill/scripts/cite.py selftest`（编号缺条目/编号断裂/重复条目/去重合并重排/已合并对不再列为候选/DOI 格式/论断级重定位与不确定不硬搬/著者-出版年提取/脚注提取/区间压缩/嵌套字段 JSON 解析/中文题名前缀/作者年份辅判据匹配/output_contract 真实回填/未引用条目保留不判失败/事务式重编号与碰撞检测/非引用数字排除/五档论断支持/DOI 三态/锚点防漂移/已重排列表再重编号恒等路由/first_seen 取自当前正文/题名相同但作者与年份均不同的不同文献不合并/缩写句点句切分（et al. 正反例）/et al. 尾引用保持整句/placement 决策与位置分离/否定词夹词数（no easy extractive summary 正反例），31 例，漏检退出码 1）。端到端可用 `bash /skills/weekly-skill/tests/run_tests.sh`。

## Validation

1. **引用有对应条目**：每个正文 `[N]` 数值在 `1..len(entries)` 内（否则 `citation_without_entry=N` fail）；LaTeX `\cite{key}` 的每个 key 在文献库中存在（否则 `key_without_entry=key` fail）。
2. **编号连续无缺口**：已引用集合 `1..max` 无缺失（否则 `number_gap=[...]` fail）；重定位后仍按首次出现重排，编号不被关键词匹配打乱。
3. **无未合并重复**：`_find_duplicates` 的强判据组（DOI 相同 / 题名归一相同且作者或年份一致）必须已合并（否则 `duplicate_entries=N` fail）；题名相同但作者与年份均不同为候选不自动合并（同名不同文献，1.5.5）；候选组只进 `pending_human`；**已被强判据合并的条目对不再列为候选/写入 `pending_human`（1.4.3）**。
4. **DOI 格式**：存在 DOI 的条目用 `^10\.\d{4,9}/[-._;()/:+a-zA-Z0-9]+$` 校验，非法记 `malformed_doi` warning（DOI 缺失不算失败，但标 `unknown` 不编造）。条目保留原始 DOI 字符串（`doi_raw`）与字段级修正记录（1.5.0：如去掉 `https://doi.org/` 前缀记 `doi_field_corrections`）。
5. **著者—出版年一致性**：正文 (作者, 年) 的姓氏+年份须能落回文献库条目（否则 `author_year_unmatched=[...]` warning）；脚注计数写入 `verification.footnote_markers`。
6. **条目内部一致性（warning）**：年份非 4 位数字记 `year_format_anomaly`；缺作者记 `missing_authors`。
7. **论断级引用核验**：读 `citation_placement.json`，`relocated` 计入 checks、`needs_review` 计入 warnings（计数取决策列表长度，与 `pending_human` 一致，1.6.0）；重定位后仍无引用的论断句记 `uncited_claim_sentences` warning（用缩写感知句切分器，`et al./i.e./e.g.` 不拆碎片）。
8. **论断支持五档（verify，1.5.0）**：按「主体—条件—方法—方向/数值—适用范围」拆句核对 → direct（内容词重叠 ≥3，或 2 重叠+方法词命中，或缩写/数值对齐）/ partial（1-2 重叠，或作者姓氏+年份辅判据）/ background（锚句零重叠、整段上下文重叠 ≥2）/ contradicts（否定词之后、且与条目内容词之间至多夹 1 词时出现条目内容词 → 判 `claim_entry_mismatch`、进 `pending_human`、**退出码 1**，1.6.1）/ unverified（无任何离线证据 → 进 `pending_human` 待人工复核，不判失败）；元数据-only 条目（无题名/摘要/关键词）→ skipped 不判；每条记录 `evidence_depth`（metadata/abstract/fulltext，离线仅前两者）。网络核验失败记 `degradations`，绝不冒充已核验。
9. **必填字段自洽（finalize）**：`case_id`（不得 `unknown`）、`summary`、`artifacts`（含 `bibliography.csv`，有稿件时含 `manuscript.md`）、`primary_result.document`、`primary_result.bibliography`、`coverage`、`verification`、`sources` 任一缺失 → 写入 `missing_information[{field,reason}]` 并把 `status` 降 `partial`/`failed`。
10. **未引用条目（1.4.2）**：`check` 把从未被正文引用的条目记 `uncited_entries=[keys]` warning 并写入 `verification.uncited_entries`/`uncited_entry_keys`；`renumber` 已把它们移至文末列表末尾（`ledger.csv` note 标注），`finalize` 在 summary 与 `pending_human` 中报告。**不删除、不计硬失败**——未引用条目不是稿件缺陷，由人工决定补引或删除。
11. **output_contract 真实回填（1.4.2）**：`manuscript`→实际 manuscript.md 路径（不存在则 null+missing）、`bibliography_count`→合并后条目数、`citation_analysis`→引用分析计数对象（引用标记/被引条目/未引用/合并/重定位/fail/warn/mismatch（contradicts）/unverified/skipped/五档计数/DOI 三态计数 + ledger.csv 路径）；计算值优先于合同默认字符串。

## Failure modes

| 症状 | 动作 |
|---|---|
| 文献库缺失/无法解析（0 条目） | `prepare` 记 `error`，`finalize` 后 `status=failed`；`missing_information` 记 `bibliography.entries` |
| 正文编号越界 / LaTeX key 无条目 | check 报 `citation_without_entry`/`key_without_entry`（退出码 1）→ 补条目或改回有效引用，重跑 check |
| 编号有缺口（如 [1,3] 缺 2） | check 报 `number_gap` → `renumber` 按首次出现重排补齐连续编号 |
| 去重合并后正文编号与合并后条目位置不同步 | renumber 把旧编号经 `old_to_canonical → canon_to_merged` 路由到合并后位置（1.4.0 修复） |
| 重复条目未合并 | check 报 `duplicate_entries` → `dedup` 强判据合并并记 `basis+evidence`；作者+年份+题名前缀相同只进 `pending_human` |
| 段末整段引用 `[1,2,3]` 该落到论断句 | `place` 按同句优先/关键词最近邻/位置兜底重定位并再重排；无目标/多句一引/引用多于论断句标 `needs_review` 保持原位 |
| 正文著者—出版年引用无对应条目 | check 报 `author_year_unmatched` warning，逐条人工核对 |
| 正文引用与所引文献疑似不匹配 | verify 五档：direct/partial/background 判有支撑；contradicts（否定词之后、且与条目内容词之间至多夹 1 词时出现条目内容词）判 `claim_entry_mismatch` 退出码 1、进 `pending_human`；unverified（离线证据不足）进 `pending_human` 待人工复核；元数据-only 条目 skipped 不判；离线判据不证明匹配，标 `[CITATION NEEDED]` |
| renumber 事务护栏失败（预期文本不符/编号碰撞/并发改写） | `renumber` 退出码 1、不写主稿，`work/citation_audit.json` 记 `aborted` + 错误原因；修复输入后重跑 |
| 文献库有条目但正文从未引用 | 不删除：移至文末列表末尾（ledger note 标注），check 报 `uncited_entries` warning、finalize 进 `pending_human`，**不计硬失败**；由人工决定补引或删除 |
| 字段缺失（DOI/卷期页/年份） | 标 `unknown`，不靠“常见值”补齐，绝不编造 DOI；DOI 非法只 warning；DOI 三态核验里解析失败记 `uncertainty`（保留原始 DOI 字符串） |
| output_contract 声明字段无计算值 | finalize 回填 null 并写入 `missing_information`，不静默丢弃 |
| 必填字段缺失（`case_id` unknown / 无 `summary` / 无 `artifacts` / `primary_result.bibliography` 空） | finalize 写 `missing_information[{field,reason}]`，`status` 降 `partial`/`failed`，空字段不静默丢弃 |
| CrossRef 网络失败/超时 | verify 记 `degradations` 并降级离线，不重试不编造（DOI 记 `uncertainty`） |
| 外部改稿后锚点漂移 | `cite.py anchor --reapply` 按 quote 重定位并报告 drift 清单；`insert` 遇到无法精确定位的锚点退出码 1 且不改稿 |
| 逼近预算（约 780 秒 / 56 次请求） | 立即 `finalize`，已写内容不删，落盘诚实 partial |

## 预算

- 64 次模型请求 / 900 秒 / 单次 16384 token。
- 约 780 秒或 56 次请求时立即 `finalize`，先保存诚实 partial 交付物，再增量改进。
- 纯 Python 标准库，无第三方硬依赖；`.docx` 抽取可选 python-docx，失败降级为空并如实标注。

## 最小示例

输入：稿件 + `.bib` 文献库。调用：

```bash
python3 /skills/weekly-skill/scripts/cite.py prepare
python3 /skills/weekly-skill/scripts/cite.py dedup
python3 /skills/weekly-skill/scripts/cite.py renumber   # 事务式：失败退出码 1 不写主稿，审计见 work/citation_audit.json
python3 /skills/weekly-skill/scripts/cite.py place
# 可选（计划式编辑，1.5.0）：
python3 /skills/weekly-skill/scripts/cite.py anchor               # 生成 quote+offset 锚点
python3 /skills/weekly-skill/scripts/cite.py anchor --reapply     # 外部改稿后重定位锚点、报告漂移
python3 /skills/weekly-skill/scripts/cite.py insert A000 3        # 锚点处零宽插入新引用 [3]，漂移则退出码 1
python3 /skills/weekly-skill/scripts/cite.py renumber             # 插入后恢复编号连续
python3 /skills/weekly-skill/scripts/cite.py check
python3 /skills/weekly-skill/scripts/cite.py verify   # 五档论断支持；contradicts/网络失败退出码 1
python3 /skills/weekly-skill/scripts/cite.py finalize
python3 /skills/weekly-skill/scripts/cite.py selftest
```

## 文件清单

- `scripts/cite.py` 单脚本多子命令（prepare/dedup/renumber/place/anchor/insert/check/verify/selftest/finalize）
- `scripts/_common.py` 路径、17 字段骨架、输入发现、quote 归一化、`missing_information` 追加工具、额外合同字段保留
- `resources/styles.json` GB/T 7714 / GB/T 7714 著者-出版年制 / APA 格式模板
- `resources/dedup_rules.md` 去重判据与合并记录规则
- `resources/result_schema.json` result.json 字段说明（17 顶层字段 + 枚举 status）
- `examples/example_result.json` 最小示意输出（标注为示例）
- `docs/usage-gain.md` + `docs/baseline_sim.py` 真实案例「无校验基线 vs 本包」对照（误改/漏检量化，1.5.0）
- `tests/fixtures/` + `tests/run_tests.sh` + `tests/checks.py` 端到端自测夹具与断言
- `CHANGELOG.md` 版本变更；`GITHUB_URL.txt` 仓库地址

工作目录（`/app/work`）额外产物：`citation_audit.json`（renumber before/after 审计快照）、`citation_audit.jsonl`（审计历史）、`anchor_map.json`/`anchor_report.json`（计划式编辑锚点）。
