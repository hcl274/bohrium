# Changelog

## 1.5.1 — 2026-12-03

- 第 7 轮新论文自测（DeBERTa 摘要 + 引言前四段真实文本，`w02-deberta-abstract-intro-001`）：prepare→verify→repair→finalize 全链路跑通；未改原文 0 fail（8 段 fail_count=0、finalize status=ok、missing_information 为空）；数字保护 span（`89.9` 被改为 `89.7` 时 `protected_changed=89.9` + `number_fabricated=89.7` 必报并回退）；相似度阈值（整句重写 `rewrite_not_edit(sim=0.24)` + `type_mismatch` 必报并回退，正常 grammar/punctuation/word_choice/terminology 最小编辑不误报）；否定辖域/同义黑名单对照不误报（含 `not only ... but` 加逗号的最小编辑保留否定、6 处良性修改 0 误报）；作者-年份引用保护（`Vaswani et al., 2017` 整体 citation，篡改为 `2018` 时 `protected_changed` 必报并回退，selftest 无逗号 `Devlin et al. 2019` 检测断言通过）；no-change 行（finalize 输出 21 条覆盖度行：5 段级 + 16 句级，`coverage.unchanged_sentences/unchanged_segments` 计数正确）。
- 本轮未发现需改动的功能性缺陷（保守原则：不做无依据的行为变更）；`repair` 确定性回退 3 句、`rejected_changes` 显式记录 3 条（含 reject_reasons），被回退句与良性修改均正确落盘。
- selftest 保持 46/46 负路径全命中、14 对照 0 误报、12 检测断言、3 语域、repair/change/no-change/glossary 端到端断言全通过（`all_passed=true`）。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.5.1。

## 1.5.0 — 2026-12-03

- 修复（无逗号作者-年份引用盲点，r5/r6 遗留 ①）：`Devlin et al. 2019`（无逗号、含 et al./and 与 4 位年）此前只把年份当裸数字保护，作者名改动漏报。`_CITE_AUTHYEAR_RE` 新增多作者无逗号分支（`Author et al. 2019`、`Author and Other 2019`），整体注册为 citation span（内部年份不再落为裸数字）；`et al., 2019`/`et al. (2019)` 兼容保持；单作者无逗号（`Smith 2019`）保守不注册，避免普通专名+数字误当引用。`_JOURNAL_SIGNAL_RE` 同步该形态作为期刊论文信号。
- 修复（年代标签，r5/r6 遗留 ②）：`20s` 被 IGNORECASE 单位表误判为 `number_unit`（秒）；现新增 `_DECADE_RE`（2 位或 16xx–20xx 年段 + 小写 s），上下文无单位（前一“词”非单位/测量动词）时注册为 `number` + `tag=decade`（`2010s/1980s/2020s/Roaring 20s`）；`took 20s`/`3 min 20s` 等测量语境与 `20 ms`/`10 s` 真单位仍按 `number_unit`。保护与新增数字溯源本就按逐字 span 生效，标签修正不改变回退行为。
- 中文材料回归（中文 BERT 摘要+引言全链路，10 段）发现并修复三处中英不均衡：
  - 中文否定辖域对漏报：`negation_scope_pairs` 此前只有英文，且 `_phrase_hit` 的 `\b` 边界在相邻汉字间恒不成立，中文短语永不命中。`_phrase_hit` 现对含中文短语改按字面子串匹配（中文词间无空格，子串即词）；词典新增 `不全是≠都没有`、`并非所有≠没有一个`、`并不总是≠从不`、`未能排除≠已排除`、`未显示≠显示无` 五对（双向，任意方向替换都判 `negation_scope_changed`）。
  - 中文限定阶梯漏报：`应/应当/应该` 不在 L1–L5 阶梯，`应能→可能`、`可能→应能` 双向漏报；现加入 L2。同时新增单字中文限定词同形字护栏（`_CJK_SINGLE_GUARDS`）：`应` 在「应用/适应/对应/响应/效应/应该/应当」等合成词中不命中，`会` 在「会议/学会/大会/委员会/机会/都会」等合成词中不命中——修复「会议→论坛 且新增 可能」这类名词性用法被误判 `hedge_weakened` 的误报（确定性护栏，仅对词典登记的单字术语生效，多字术语不受影响）。
  - 中文数字+单位 span 确认无缺口：`80.5%/86.7%/110M/340M/v1.1/[1]/[12]/L=12/H=768` 等整体注册且篡改必报；中文大写数字（一、二、十一）不在保护范围，保持既有边界不扩展（保守）。
- 中文 BERT 全链路回归：良性最小编辑 5 处 verify 0 fail/0 warn、finalize status=ok；篡改版（`80.5%→80.6%`、`不全是→都没有`、`应能→可能`）verify 全部命中（protected_changed/number_fabricated/negation_scope_changed/hedge_weakened），repair 确定性回退 3 句、`rejected_changes` 显式记录、fail_count 归零、tampered 值全部清除；LoRA/RoBERTa/ConvNeXt 三例英文回归 0 fail（ConvNeXt 中 `2010s/1980s/2020s/20s` 现均注册为 `number`+`decade`）。
- selftest 扩展：负路径 39 → 46（新增年代篡改×2、无逗号引用篡改、中文否定辖域×2、中文阶梯应↔可能×2），对照 9 → 14（新增中文同级限定替换、应当↔应该、同形字护栏×2、年代保留），检测断言 10 → 12（无逗号引用整体注册为 citation、年代标签 number+decade 且 `20 ms`/`10 s` 真单位不受影响；检测断言支持可选 `tag` 比对），`all_passed=true`。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.5.0。

## 1.4.5 — 2026-12-03

- 第 6 轮新论文自测（ConvNeXt 摘要 + 引言前四段真实文本，`w02-convnext-abstract-intro-001`）：prepare→verify→repair→finalize 全链路跑通；未改原文 0 fail（8 段 fail_count=0）；数字保护 span（`87.8%`、`2010s/1980s/2012/2020`、`[n]`/`[23, 24, 27, 57]` 编号引用、`ResNet-50` 中的 `50`）整体注册且篡改必报；相似度阈值（整句重写必报、正常 grammar/punctuation/format/word_choice 最小编辑不误报）；否定辖域/同义黑名单对照不误报；作者-年份引用（selftest 检测断言）整体注册为 citation；no-change 行（38 句 + 4 段覆盖度证据）均通过。
- 本轮未发现需改动的功能性缺陷（保守原则：不做无依据的行为变更）；仅版本号与文档同步。遗留观察（不改行为）：`the Roaring 20s` 中的 `20s` 被注册为 `number_unit`（秒）而非 `number`（年代），属标签差异——保护/新增数字溯源均按逐字 span 生效，`20s→2020s/30s` 仍被数字边界匹配正确拒绝。
- selftest 保持 39/39 负路径全命中、对照/检测/语域/repair/change/no-change/glossary 断言全通过（`all_passed=true`）。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.4.5。

## 1.4.4 — 2026-12-03

- 第 5 轮新论文自测（RoBERTa 摘要 + 引言真实文本，`w02-roberta-abstract-intro-001`）：prepare→verify→repair→finalize 全链路跑通，未改原文 0 fail；确认数字 span（88.5/88.4/4/9 与列表编号整体注册不拆碎片）、相似度阈值（整句重写 `rewrite_not_edit`/`type_mismatch` 必报、正常 grammar/punctuation 修改不误报）、否定辖域/同义黑名单对照不误报、作者-年份引用（`Devlin et al., 2019`、`Yang et al. (2019)`、`Lample and Conneau, 2019`）整体注册为 citation 且篡改必报、no-change 行（13 句 + 4 段覆盖度证据）均通过。
- 本轮未发现需改动的功能性缺陷（保守原则：不做无依据的行为变更）；仅版本号与文档同步。
- selftest 保持 39/39 负路径全命中、对照/检测/语域/repair/change/no-change/glossary 断言全通过（`all_passed=true`）。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.4.4。

## 1.4.3 — 2026-12-03

- 修复（locked 术语缺失不计入 fail，VGG 真实论文文本自测发现）：`status=locked` 术语在原文出现、改文缺失时，`verify` 此前只把 `locked_term_missing` 写进 `issues`，不生成失败 check，导致 `fail_count=0`、`status` 仍可判 `ok`。现为术语失败单独生成 `glossary` check 计入 `fail_count`（`locked_term_missing` 需人工按术语表改回后重跑 verify，`repair` 不做机械回退）。
- 修复（作者-年份引用盲点，VGG 真实论文文本自测发现）：`_CITE_AUTHYEAR_RE` 此前只覆盖 `et al.`/`and` 两种作者-年份引用；`Zeiler & Fergus, 2013`（`&`）与 `Howard, 2014`（单作者）只把年份当裸数字保护，作者名改动（如 `&`→`and`）会漏报。现新增 `&` 多作者与单作者两个分支，整体注册为 `citation` span（内部年份不再落为裸数字）。
- selftest 扩展：检测断言 9 → 10 例（新增 `citation_ampersand_and_single_author`）；新增 1 例术语失败端到端断言（`glossary_cases`：locked 术语缺失必须 `fail_count>0`、issue 必须显式记录、repair 不得机械回退）；`all_passed=true`。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.4.3。

## 1.4.2 — 2026-12-03

- 修复（乘号紧凑数字盲点，ViT 真实论文文本自测发现）：`16x16`（字母 x 两侧都是数字）此前完全不被识别为数字 span，`16x16→14x16` 这类改动 protected_changed 与 number_fabricated 双双漏报；`16×16`（× 符号）也只被拆成两个裸 `16` 碎片。现新增 `_MULTIPLY_NUM_RE`，把 `16x16/16×16/2 × 2/16x16x3` 等紧凑乘号数字整体注册为一个 `number` span（内部数字不再单独注册）；要求两侧都有数字，故 `4× upscaling`、`10,000×` 等单侧乘号仍按裸数字注册，行为不变。
- 修复（否定移除误报，ViT 真实文本自测发现）：`is not necessary → is unnecessary` 这类保留否定的合法形态改写被误判 `negation_removed` 并被 repair 回退。`_NEGATION_RE` 补充 `cannot/without/none 族/n't 缩写/常见形态否定（unnecessary/unable/impossible/insufficient 等）`，改文仍含否定语义时不再误报；`cannot` 被直接删成肯定句则新增可被拒绝。
- selftest 扩展：负路径 37 → 39 例（新增 `multiply_token_tampering`、`cannot_negation_removal`），对照 8 → 9 例（新增 `control_negation_merged_unnecessary`），检测断言 8 → 9 例（新增 `number_multiply_token`），`all_passed=true`。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.4.2；SKILL.md 同步否定标记与乘号数字保护说明。

## 1.4.1 — 2026-12-03

- 修复（保护 span 子串掩盖漏报，SRGAN/CycleGAN 真实论文文本自测发现）：protected_changed 的朴素子串查找会让裸数字 span 被更长数字掩盖——真实用例「`4× upscaling` → `8× upscaling`」与同段引用 `[49, 33, 5]` 并存时，`4` 在 `49` 里被误认为“仍存在”而放行。现按数字边界匹配（span 两侧不得是数字字符），`4` 不再被 `49` 掩盖；图表指向 span 尾部加字母/数字前瞻（`Figure 1` 不被 `Figure 10` 掩盖）；repair 定位与新增数字定位同步使用该匹配，避免回退到错误句子。
- 修复（限定升降格被同级第二词掩盖漏报）：`will … and will not` 中第一处 `will→may` 时最强层级仍为 L1 而不报。阶梯检查新增次数级漂移补漏：同层术语次数减少且更弱/更强层术语新增（单向）判 `hedge_strengthened`/`hedge_weakened`；只删强限定词不加弱词、同级替换（`may→might`、`show→observe`）不报（2 例新对照断言锁定）。
- 修复（repair 后 result.changes 陈旧）：`repair` 对 `result["changes"]` 用 `setdefault`，result.json 残留上一轮值时会与 `work/changes.json` 不一致；改为直接覆盖。
- selftest 扩展：负路径 35 → 37 例（新增 `number_masked_by_citation`、`hedge_masked_by_second_will`），对照 6 → 8 例（新增 `control_strong_removed_alone`、`control_ladder_same_level_show_observe`），`all_passed=true`。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.4.1。

## 1.4.0 — 2026-12-03

- 新增（rejected_changes 显式输出）：`repair` 回退的编辑不再静默丢弃——每条被回退的修改写入 `verification.rejected_changes`（含 `reject_reasons`）与 `work/rejected_changes.json`，`coverage.rejected_changes` 计数；`verify`/`finalize` 对已有 rejected_changes merge 保留。
- 新增（number_fabricated 检查）：改文中出现的数字/单位 span 必须逐字存在于原文同段，凭空出现的新数字判 `number_fabricated`（fail，可被 repair 回退）；数字在段内换位不误报。
- 明确（单位大小写不折叠）：单位 span 逐字检查保证 `mM`≠`mm`，selftest 新增 `10 mM→10 mm` 与 `10 mm→10 mM` 双向负路径锁定该行为。
- 新增（相似度阈值）：difflib.SequenceMatcher 整句相似度 <0.30 判 `rewrite_not_edit`（fail）；`type=grammar` 且相似度 <0.75 判 `type_mismatch`（fail）；修改位置映射到单句时用整句对照，否则退化为原文/改文字段对比，<10 字符片段跳过（防单介词/标点替换误报）。
- 新增（限定词五级阶梯）：`resources/hedging_lexicon.json` 增加 `hedge_ladder`（L1 最确定→L5 最弱，中英双语），同一句子最强层级任何方向漂移判 `hedge_strengthened`/`hedge_weakened`（含层级详情）；同级替换（may→might）不报，`weak_hedging`/`strong_definite` 旧词表保留兼容。
- 新增（双向因果升降格）：`causal_pairs`（associated with/linked to/correlated with ↔ cause/causes/leads to/results in）一侧被删且另一侧新出现判 `causal_strengthened`/`causal_weakened`（fail，可回退）。
- 新增（否定辖域精确对）：`negation_scope_pairs` 双向检查 `not all`≠`none`、`not always`≠`never`、`did not show`≠`showed no`、`cannot be excluded`≠`is excluded` 等，判 `negation_scope_changed`（fail，可回退）；短语整词匹配（`is excluded` 不会命中 `cannot be excluded` 内部）。
- 新增（同义替换黑名单）：`resources/synonym_blacklist.json`（validate≠verify、estimate≠calculate、significant≠important、accuracy≠precision、reliability≠validity、sensitivity≠specificity，双向），判 `synonym_blacklist`（fail，可回退）。
- 新增（no-change 覆盖度行）：finalize 在 changes.csv 附录与 before_after.md 附录输出未改句/未改段（`type=no_change`，不进 result.changes），`coverage.unchanged_sentences/unchanged_segments` 计数；`edit_types` 增加 no_change 词条并校验 no_change 行原文==改文。
- selftest 扩展：负路径 21 → 35 例（新增单位大小写、阶梯升降、因果升降格、否定辖域、同义替换、凭空新增数字），新增 6 例对照断言（0 误报：同级限定替换、否定改写保留否定、数字换位、普通同义替换等）、2 例相似度阈值端到端断言（rewrite_not_edit/type_mismatch 必报 + 正常语法修改不误报）、1 例 no-change 行断言；repair 端到端断言新增 rejected_changes 必须显式记录；`all_passed=true` 才视为无回归。
- 新增 `docs/usage-gain.md`：真实材料（skill-tests3/writing02 的 LoRA 草稿）A/B 对照——无护栏通用改写 13 处违规/5 项检查失败/数字保真 15/17 vs 本包 0 违规/0 失败/17/17（基线材料与逐处记录在 `docs/usage-gain/baseline/`，基线稿来源与口径如实披露）。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.4.0；`resources/result_schema.json` 增加 rejected_changes/reverted_*/unchanged_* 可选字段说明。

## 1.3.3 — 2026-12-01

- 修复（存储单位盲点，LoRA 材料复现）：`_UNIT_RE` 单位表新增字节族 `B/KB/MB/GB/TB/PB/EB`、`KiB/MiB/GiB/TiB/PiB/EiB`、bit 族（`bit/Kbit/Mbit/Gbit/Tbit`）与 bps 族（`Kbps/Mbps/Gbps/Tbps`），`175B`/`350GB`/`35MB`/`1.2TB` 现整体注册为 `number_unit`，`1.2TB` 不再拆出裸 "1"；单位前必须紧跟数字（正则结构性要求，裸 "B" 不受影响），多字母单位被单字母前缀部分匹配时会被尾部 `(?![A-Za-z\d])` 拒绝并继续匹配更长备选（`350GB` 不会停在 "G"），与既有 `M`/`K`/`A` 等单字母单位不冲突。
- 修复（千分位逗号拆分）：`_NUMBER_RE` 数字部分接受 `\d{1,3}(,\d{3})+` 千分位形式，"10,000×"、"12,288" 现作为**一个** number token 注册（逗号保留在 span 文本），不再拆成 "10"+"000"、"12"+"288"；`_UNIT_RE` 数字部分与 `_SLASH_PAIR_RE` 的 `_NUM_PART` 同步支持千分位（如 `1,024 GB`、`12,288/16,384` 整体注册）。
- selftest 扩展：负路径 15 → 21 例（新增 175B/350GB/35MB/1.2TB/12,288/10,000× 篡改），span 检测断言 6 → 8 例（存储单位整体 number_unit、千分位数字整体 number），新增 verify/repair 端到端断言：含全部六个新 token 的草稿逐处篡改后 verify 必须全部拒（protected_changed）、repair 必须整句确定性回退原文；`all_passed=true` 才视为无回归。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.3.3。

## 1.3.2 — 2026-12-01

- 修复（语域识别）：标题含 "abstract" 的期刊论文草稿（如 `Polish BERT draft text (introduction and abstract sections)`）不再误判为"英文摘要"。判定改为信号优先级：审稿回复/基金/学位论文任务型信号 → 期刊论文结构性信号（作者/venue/章节标题/引用编号/作者-年份引用/期刊·投稿·manuscript 字样，含稿件正文）→ 明确的摘要任务信号（英文摘要/摘要/write·generate·polish 等与 abstract 搭配）→ paper/article 兜底 → 孤立 "abstract" 一词；语域检测移入 `_checks.py` 并新增 selftest 断言（journal 压过 abstract、摘要任务、孤立 abstract 三个用例）。
- 修复（span 注册边界）：
  - `80.5%` 现在注册为 `number_unit` 而非 `number`（`_UNIT_RE` 尾部 `\b` 在两个非单词字符之间不成立导致百分数漏配，改为 `(?![A-Za-z\d])`）；
  - `110M`/`340M` 注册为整体 `number_unit`（单位表新增 M=百万，置于多字母单位之后不抢占 mM/mL/mW），不再回溯出 "11"/"34" 碎片（`_NUMBER_RE` 尾部加 `(?![A-Za-z\d])` 挡住部分匹配）；
  - 斜杠数字对 `110M/340M`、`v1.1/v2.0` 整体注册一次（`_SLASH_PAIR_RE`），绝不把数字 token 从斜杠处拆开；版本号 token（`v1.1`）整体注册，不再出现 "1"/"0" 碎片；
  - 作者-年份引用允许 `et al.,` 后逗号（`_CITE_AUTHYEAR_RE`），`(Peters et al., 2018a)` 整体为 citation span；裸露的年份+字母后缀（`2018a`）不再被 IGNORECASE 下 "A" 误判为单位，按 number 整体注册。
- selftest 扩展：负路径 12 → 15 例（新增百分数/斜杠对/版本号篡改）+ 6 个 span 检测行为断言 + 3 个语域判定断言，全部通过（`all_passed=true`）才视为无回归。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.3.2。

## 1.3.1 — 2026-12-01

- 修复：`artifacts[].path` 不再硬编码 `/app/output/*`，改由实际输出目录（`WEEKLY_OUTPUT_DIR`，未设置时默认 `/app/output`）推导；`missing_information` 对产物路径的检查同步使用实际输出目录。
- 修复：保护 span 检测不再把引用括号（`[13]`、`[35, 2, 5]`）内的数字重复注册为 number span；公式/图表指向/数字单位 span 内部的数字同样不重复注册，同一内容不再产生重复告警。数字正则加 `(?<!\d)` 前瞻，避免 `P100` 之类 token 的数字片段被误注册。
- 修复：`selftest` 结果改为 merge 保留——`verify`/`repair` 重写 `verification` 时携带此前 `result.verification.selftest` 与 `work/verification.json` 里的 selftest，`selftest` 本身同时写 `work/verification.json`，`finalize` 兜底合入；无论 selftest 在 finalize 前还是后运行，最终 `result.json` 都保留 `verification.selftest`。
- 修复：包内默认术语表（`resources/glossary.json`）条目仅在原文/改文实际命中时进入 `term_table`（并标 `default=true`），0/0 命中的默认术语不再混入结果（术语表回扫/锁定检查不受影响）。
- README 相应更新（产物路径随环境变量、selftest 落盘与保留语义、默认术语过滤说明）。

## 1.3.0 — 2026-12-01

- 拆分脚本：`polish.py`（入口编排 + prepare/finalize）与新增 `_checks.py`（verify/repair/selftest 与全部机械校验），单文件更小、评测链路更稳。
- `finalize`：任务要求双语但缺 `bilingual.md` 时，按段落自动生成原文/改文并列兜底对照稿并标注需人工补译（完整性）。
- `finalize`：`case_id` 取不到时回退输入目录名（`input:<目录名>`），不再直接 `unknown`（契约一致性）。
- `finalize`：从 `case.json`/`task.md` 识别目标文体（期刊/学位/基金/审稿回复/摘要），未明说时按默认中性学术语域处理并写 `uncertainty`（可靠体验）。
- `prepare`：检测中英日等多文种混排，写 `degradations`，日文内容原样保留（异常处理）。
- `selftest`：用例扩到 12 例（新增单位篡改、图表指向改动、中文限定削弱、中文数字篡改），结果落盘 `result.verification.selftest`（增益可验证性）。
- `_common.read_json` 支持 UTF-8 BOM（utf-8-sig 优先）；`runtime.script_versions` 记录各脚本版本。
- 扩展 `resources/hedging_lexicon.json`：weak/strong 各补充中英条目（如 plausibly/reportedly/tentatively、proven/conclusively、初步/推测/尚待、毫无疑问/确凿）。
- `resources/result_schema.json`：verification 增加可选 `selftest` 属性。
- 新增本文件与 `GITHUB_URL.txt`。

## 1.2.0

- 17 字段 result.json 骨架 + `output_contract` 原样回填 + `missing_information` 与 status 自洽。
- 保护 span（数字/单位/引用/公式/图表指向）、限定强度守恒（双向）、否定范围保持、术语 locked 回扫、修改记录五要素、repair 句子级确定性回退、负路径 selftest。

## 1.1.0

- 术语表加载（case.json 内嵌 / resources 兜底 / glossary 文件）、缩写首次出现检查、无术语表轻量一致性回扫。

## 1.0.0

- 首个版本：prepare/verify/repair/selftest/finalize 单脚本多子命令骨架。
