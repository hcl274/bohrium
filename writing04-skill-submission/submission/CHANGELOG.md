# 变更记录

## 1.6.1 — 2026-12-03

修复（BART 真实论文第七轮全流程自测发现，`skill-tests3/writing04/input-r7`，case `w04-bart-refs-007`，34 条文献（去重后 33）+ 60 处引用标记 + Fig./Table/Sect. 非引用数字与 1 组 arXiv/正式版重复）：

- **否定词冲突误判 contradicts（关键修复）**：`_negation_contradiction` 1.5.4 起方向化（内容词必须在否定词之后）但仍保留 ≤24 字符窗口，把 BART 稿「…there is no easy extractive summary of the document.」（`no` + 两个修饰词 + `summary`，语义上描述 XSum 的高抽象性、并非否定 summary）误判为 `contradicts`（真实论文 1 处硬失败，verify 退出码 1）。1.6.1 起把「字符窗口」改为「夹词数」：否定词与条目内容词之间至多夹 1 个词（约 `does not use X` / `without X` / `uses no X`）才判 contradicts，两个以上夹词降级为 unverified/partial 等诚实档位、不再硬失败。自测新增 `negation_contradiction_intervening_words`（`no easy extractive summary` 不判 contradicts、`does not use attention` 仍判 contradicts）。
- **editor 字段回退 authors**：BibTeX `@proceedings`/`@book` 只有 `editor`（如 BART 稿的 `agirre2007semantic`）时，原实现 `authors` 为空并误报 `missing_authors` warning；1.6.1 起 `editor` 在无 `author`/`authors`/`au` 时回退为 `authors`，不再误报。
- **BART 全链路回归（input-r7）**：34→33 条（`mnli`/`williams2018broad` 同题名同作者不同年份，按 arXiv/正式版自动合并）；编号 1..33 连续、`citation_audit.json` applied（base/after 双哈希 + collision_check/expected_text_check=ok + before/after 快照）；verify 五档 11/24/3/0/36，contradicts 由 1→0（修复后）；DOI 三态 unchecked=1 + skipped=32 **零伪造**（仅 bert 保留原始 DOI `10.18653/v1/N19-1423`，其余无 DOI 不编造）；12 处 Fig./Table/Sect. 非引用整数全部落入 `non_citation_offsets`；anchor 60 处 + insert A000 零宽插入 `[3]`（position 1793，精确定位无漂移）+ 二次 renumber 恒等路由 74 标记；et al./e.g./i.e./Fig. 缩写句点不误拆，place needs_review=0 无裸尾引用；自测 30→31 例全过。
- **版本号 1.6.0→1.6.1**。

## 1.6.0 — 2026-12-03

修复（第四轮遗留缺陷 + SqueezeNet 第六轮全流程回归，`skill-tests3/writing04/input-r3`/`input-r6`）：

- **缩写句点句切分（关键修复）**：`_split_paragraph_sentences` 原把任何 `.` + 空白当作句末，`et al.` 被拆断——`…following Kolesnikov et al. [25].` 被切成 `Kolesnikov et al.` + 裸尾 `[25].`，place 把裸尾引用当「段末整段引用」，产生不存在的 needs_review 决策并传播成 15 处 placement 误标（ViT 稿件真实回归）。1.6.0 起新增**大小写敏感缩写句点表**：SAFE 类（`cf./e.g./i.e./vs./etc./Eq./Eqs./Ref./Refs.`，后随大写词也常见如 `e.g. AlexNet`、`vs. AlexNet`、`i.e. RGB`）恒不判句末；AMBI 类（`et al./Fig./Sec./Sect./no./No./Nos.`）后随 `[`/`(`/数字/小写词不判句末、后随大写词或段落末尾仍判真句末（`et al. We next…` 照常切分，不误吞句末）。`check` 的 uncited_claim_sentences 提示同步改用缩写感知切分器（`_split_sentences_rough` 改为逐段复用）。回归：r3 的 placement needs_review **15 → 0**（2 条决策均为切分假象），正文编号与 verify 五档计数（14/36/2/0/49）不变。
- **placement 决策与位置分离（r4 遗留修复）**：单一 needs_review 决策此前按 `old_number` 全局命中 placement 记录，同一编号被引 7 处时 1 条决策被传播成 7 处 placement 标记，`summary.needs_review`/check warn 与 `pending_human` 决策数不一致。1.6.0 起决策带 `paragraph` 定位，按 `(段落, old_number)` 只在触发它的段末引用位置标一次 `needs_review`，其余同段同编号位置如实登记位置并注明「决策已在其段末触发位置记录」；`_placement_summary` 的 needs_review 计数取决策列表长度，与 `pending_human` 一致（placement 记录新增 `paragraph` 字段，既有字段名不变）。
- **SqueezeNet 全链路回归不劣化（input-r6）**：50 条文献、编号 1..50 连续、`citation_audit.json` applied（base/after 双哈希）、verify 五档 12/35/6/0/28、contradicts=0、DOI 三态 skipped=50 **零伪造**（无 DOI 条目输出仍无 DOI）；与 1.5.5 同输入比对仅 1 处 placement 由 kept_in_place 修正为 same_sentence（`…(e.g. 1x1 and 3x3) [28]` 整句恢复），无新增硬失败。
- **自测扩到 30 例**：新增 `sentence_split_abbreviation_dots`（缩写句点正反例）、`et_al_trailing_citation_kept_whole`（`…Kolesnikov et al. [1].` 不重定位不误标）、`placement_decision_position_separated`（1 条决策只标 1 处位置且标在段末触发处、summary 与决策数一致）。
- **docs/usage-gain.md 并入 1.6.0 数字**：r3 的 needs_review 15→0 对照表、决策/位置分离说明、SqueezeNet r6 全链路实测（含审计哈希与五档计数），并注明自测 27→30 例。
- **版本号 1.5.5→1.6.0**。

## 1.5.5 — 2026-12-03

修复（SqueezeNet 真实论文第六轮全流程自测发现，`skill-tests3/writing04/input-r6`，case `w04-squeezenet-refs-006`，50 条文献 + 73 处引用 + Sect./Fig./Table 非引用数字与 9 处脚注）：

- **题名归一相同被误当独立强判据（关键修复）**：`_find_duplicates` 原把「题名归一相同」单独作为强判据自动合并，导致恰好同名的**不同文献**被误合并。真实回归：SqueezeNet 的 `.bbl` 中 `randomized-search`（Bergstra & Bengio, JMLR 2012）与 `simulated-annealing`（Ludermir et al., IEEE Trans. Neural Networks 2006）两篇独立论文题名同为 “An optimization methodology for neural network weights and architectures”，1.5.4 会把后者并入前者（49 条），文末列表静默丢失一篇真实文献、`[4]`/`[36]` 两处引用被压到同一条目。1.5.5 起题名归一相同**不再单独作为强判据**：只有「题名归一相同且（作者归一相同或年份相同）」才按 `title_normalized` 自动合并；题名相同但作者与年份均不同的条目对降级为候选 `basis=identical_title_conflict`，写入 `pending_human`/`dedup_report.md`，不自动合并、不丢条目。预印本与正式版（同题名且同年份或同作者）仍正常自动合并；`dedup_rules.md`/SKILL/README 同步。
- **自测扩到 27 例**：新增 `identical_title_different_paper_not_merged`（题名相同但作者与年份均不同 → strong=0、candidate=1 且 basis=identical_title_conflict）。既有 `merged_pair_not_relisted_as_candidate`（同题名同年份同作者）不受影响。
- **版本号 1.5.4→1.5.5**。

## 1.5.4 — 2026-12-03

修复（DenseNet 真实论文第五轮全流程自测发现，`skill-tests3/writing04/input-r5`，case `w04-densenet-refs-005`，43 条文献 + 76 处引用 + Sect./Fig./Table/Eq. 非引用数字）：

- **contradicts 否定冲突误判（关键修复）**：`_negation_contradiction` 原按「同一从句内否定词与条目内容词相距 ≤40 字符」**双向**匹配，导致否定词修饰的其实是别的成分、条目内容词出现在否定词**之前**时也被判 `contradicts`（硬失败退出码 1）。真实回归：DenseNet 稿中「Nesterov momentum [39] … **without dampening**」（`without` 修饰 dampening，内容词 `momentum` 在否定词之前）与「…(**without data augmentation**) … 引 FractalNet: … networks **without residuals**」（两个 `without` 短语语义无关）被误判为 2 处 `claim_entry_mismatch`。1.5.4 起改为**方向化**：只有条目内容词出现在否定词**之后**、且相距 ≤24 字符（约 3 词）才判为否定该内容的冲突信号（否定语义修饰其后成分）；自测 `five_tier_support_status` 的「does not use attention → contradicts」仍通过。
- **版本号 1.5.3→1.5.4**。

## 1.5.3 — 2026-12-03

修复（VGG 真实论文第四轮全流程自测发现，`skill-tests3/writing04/input-r4`，case `w04-vgg-refs-004`，34 条文献 + 93 处引用 + Sect./Table/Appendix 非引用数字）：

- **非引用数字排除漏判「Sect.」缩写（关键修复）**：`_NON_CITATION_PRE_RE` 的英文窗口只收录 `sec`/`section`，未收录 LaTeX `\sref` 惯用的 `Sect.` 缩写（`\bsec\b` 在 `Sect.` 后遇 `t` 无词边界），导致正文「Sect. [2]」「Sect. [4]」等节号被当作文献引用提取并参与重编号/check，污染编号（真实回归：VGG 稿中 9 个整数节号 `[2]/[3]/[4]/[5]` 被误当引用，`renumber` 会改写节号）。1.5.3 起在非引用前缀词表中加入 `sect`，与 `eq/figure/table/sec/section/appendix` 等同判为非引用数字；自测 `non_citation_equation_marker_skipped` 断言同步覆盖 `Sect. [2]`（仍 26 例）。
- **版本号 1.5.2→1.5.3**。

## 1.5.2 — 2026-12-03

修复（ViT 真实论文第三轮全流程自测发现，`skill-tests3/writing04/input-r3`，case `w04-vit-refs-001`）：

- **BibTeX 引号字段值解析错误（关键修复）**：`_parse_bib_fields` 用同一个 `depth` 计数器处理 `{...}` 与 `"..."` 两种字段值，当 `open_ch == close_ch == '"'` 时，闭合引号先命中 `if ch == open_ch` 分支被当作「再开一层」，`elif` 的终止分支永远到不了，导致引号字段值吞掉条目剩余全部字段。真实影响：`devlin19-bert`/`wang2019-preLN`（题名与作者均为引号值）被解析成 title=整段剩余文本、authors/year/venue 全空（check 报 `missing_authors`），`parkhi2012-pets` 的 author 吞掉 title/year（静默损坏，无警告），`abnar2020quantifying` 的 venue 残留尾部引号。1.5.2 起引号值按「第一个不在 `{...}` 花括号组内的 `"` 为终止」解析（`brace_depth` 单独计数，`{BERT}` 这类题名内花括号不受影响），花括号值逻辑不变。自测/文档同步。
- **版本号 1.5.1→1.5.2**。

## 1.5.1 — 2026-12-03

修复（DCGAN 真实论文全流程自测发现，`skill-tests3/writing04/input-new`，case `w04-dcgan-refs-001`）：

- **已重排列表上的再次 renumber 编号错位（关键修复）**：首次 renumber 后文末列表已按首次出现顺序重排、正文编号指当前列表位置；此时再跑 renumber（如 `insert` 新引用之后，SKILL 步骤 9）仍用 `dedup.json` 的合并前原始索引 `canonical_of` 路由，且 first_seen 读取 `citations.json` 的旧标记快照（编号空间已过期），把新插入的编号映射到错误条目并静默调换文末列表（真实回归：插入 `[29]` 后 renumber 将其当作 sohl2015deep 而非 deng2009imagenet，正文零改写、列表 28/29 调换；修复路由后进一步暴露 Fig `[1]` 被改写成 `[3]` 的错位，由 place 兜底重排才恢复）。1.5.1 起 `_renumber_routing` 检测 bibliography.json 的 `renumbered`/`placed` 标志：已重排时按当前列表位置**恒等路由**（合并已在首轮解析完毕），首轮（未重排）仍走原始索引路由处理去重合并错位；`_first_seen_positions` 一律从**当前稿件正文**的实际标记建立首次出现顺序（跳过非引用数字），不再读 citations.json 旧快照；ledger 的 `original_key` 标注同步改用当前列表 key。
- **自测扩到 26 例**：新增 `renumber_final_order_identity_routing`（已重排=恒等路由、首轮=原始索引路由的对照断言）与 `renumber_first_seen_from_current_text`（first_seen 取自当前正文、非引用数字跳过）。README/SKILL 同步说明该行为。
- **result.json 的 `pending_human` 写盘去重**：同一会话重复执行 verify/place/dedup 等子命令会追加相同提示信息（本案例两次 verify 产生两条相同的 unverified 汇总），`_common.write_result` 写盘前按内容去重并保持首次出现顺序。

## 1.5.0 — 2026-12-03

新增能力（竞争情报提炼：事务式编号更新 / 论断支持五档 / DOI 三态 / 计划式编辑 / 真实案例 A/B 对照）：

- **renumber 事务式更新（防编号碰撞与串级错位）**：重编号前对稿件算 `base_sha256`；逐条 old→new 映射构建为带预期文本的编辑计划，应用前逐条核验 `text[start:end] == old_text`、检测编号碰撞（不同 canonical 条目的旧编号不得映射到同一新编号，去重合并组除外）、编辑区间必须不相交；全部编辑**一次性单遍应用**（禁连续全局替换，杜绝 `[5]→[1]` 后又被 `[1]→[3]` 改写的串级错位），应用后再核验每个新标记落在预期偏移处；任一步失败**退出码 1 且不写主稿**（manuscript.json/bibliography.json/ledger.json 均不动，result.json 记 error）。每次运行写 `work/citation_audit.json`（before/after 标记快照 + base/after 双哈希 + 排除的非引用数字清单）与 `work/citation_audit.jsonl` 历史。真实案例（BERT 稿件 21 标记）：naive 顺序全局替换误改 5–8 个标记，本包 0 误改（`docs/usage-gain.md`）。
- **verify 论断支持五档（替换 1.4.x 内容词重叠二元判定）**：`direct / partial / background / contradicts / unverified`（+ 元数据-only 条目 `skipped` 保留），每条附 `evidence_depth`（metadata/abstract/fulltext，离线仅前两者）。判定按「主体—条件—方法—方向/数值—适用范围」拆句（`_claim_facets`，确定性词表 + 数值正则）：内容词重叠带轻量前缀容错（questions≈question）并排除 task/model/language 等通用词；首字母缩写对齐（GELU↔Gaussian Error Linear Units、ULMFiT↔Universal Language Model Fine-Tuning）；数值对齐；否定词与条目内容词同句同从句（±40 字符）判 `contradicts`。语义变化：`contradicts` 判 `claim_entry_mismatch` 硬失败（退出码 1）；`unverified` 只进 `pending_human` 待人工复核、不判失败。真实案例：旧版 7 处硬 mismatch（其中 GELU、SQuAD QA 句等为误报）→ 新版 0 contradicts + 7 处 unverified 人工复核清单，correct 引用不再被误判失败。
- **DOI 三态语义 + 原始字符串与字段级修正**：CrossRef 核验输出 `verified / mismatch / uncertainty`（解析成功且题名一致=verified、解析成功但题名相似度 <0.35=mismatch、404/网络失败等任何解析失败=uncertainty，年份不符只记 `year_mismatch` 不作 mismatch）；条目保留原始 DOI 字符串（`doi_raw`）并在解析时记录字段级修正（`doi_field_corrections`，如去掉 `https://doi.org/` 前缀）；离线模式也输出逐条 DOI 状态（`unchecked`/`uncertainty`(格式非法)/`skipped`），不冒充已核验。
- **计划式编辑（anchor/insert 子命令）**：`cite.py anchor` 为每个引用生成「quote 窗口 + marker_offset」锚点（`work/anchor_map.json`），外部改稿后 `cite.py anchor --reapply` 按 quote 重定位标记并报告漂移清单（`work/anchor_report.json`）；`cite.py insert <anchor_id> <number>` 在锚点处**零宽插入**新引用 `[N]`，仅接受原始文本精确定位（归一化近似定位一律拒绝），锚点无法定位时退出码 1 且不改稿。
- **非引用数字排除（non_citation_offsets）**：`prepare/renumber/place/check/verify/finalize` 一致跳过方程号/图表号等非引用方括号数字（如 `equation [7]`、`图 3 [7]`），被排除标记记录在 `citations.json` 的 `non_citation_offsets`（含原文位置）与 renumber 审计快照，供人工复核。
- **docs/usage-gain.md 真实案例 A/B 对照**：以 skill-tests3/writing04（case_id `w04-bert-refs-001`，BERT 稿件 21 标记 + 20 条文献 + 1 组重复 + 1 处越界 `[42]`）跑「无校验基线（naive1/naive2 顺序全局替换，不跑 check/verify）vs 本包」：基线误改 5/8 个标记、漏检 8 处缺陷；本包 0 误改、8 处缺陷全部检出（`[42]` 由 check 硬捕获退出码 1，7 处可疑对由 verify 五档列 unverified），复现脚本 `docs/baseline_sim.py`（纯标准库）。
- **自测扩到 24 例**：新增 `renumber_transactional_apply_and_abort`（预期文本核验 + 失败不改原文）、`renumber_collision_detection`（不同 canonical 碰撞检出、合并组放行）、`non_citation_equation_marker_skipped`、`five_tier_support_status`（五档 + acronym + evidence_depth）、`doi_tri_state_and_raw_preserved`（三态 + 原始 DOI + 修正记录）、`anchor_build_locate_drift_insert`（锚点定位/漂移检测/零宽插入）；`claim_entry_author_year_match` 迁移到五档语义（author_year→partial、零证据→unverified）。`tests/run_tests.sh` 增加 citation_audit 断言，`tests/checks.py` 断言五档计数存在。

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
