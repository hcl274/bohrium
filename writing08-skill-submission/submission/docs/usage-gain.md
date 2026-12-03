# usage-gain：无校验基线 vs 本包（v1.4.0）

用真实测试案例 skill-tests3/writing08（case_id `writing08-bert-e2e-20261201`，ACL 期刊、中文四段式、BERT 素材：paper/bert.txt + refs.json + evidence/*.txt，renumber 后 7 条来源）跑对照，量化本包机械校验的拦截增益。所有数字来自 2026-12-03 实际运行（`python3 scripts/intro.py check` 输出），方法可复现。

## 方法

- 管线按 SKILL.md 用法：`prep → renumber 2 →（写 manuscript.json / claim_map.json / comparison_matrix.json / gap_response_map.json）→ check → finalize`，环境变量 `WEEKLY_INPUT_DIR/WEEKLY_WORK_DIR/WEEKLY_OUTPUT_DIR` 指向案例 input/新 work/新 output 目录。
- **无校验基线稿**：同一素材下模拟「无校验护栏」的典型 Agent 输出——保留四段结构，但带空转铺垫、无引用断言、按年份罗列、空白无两票支撑、绝对化贡献、占位符、弱来源标 direct 等本领域高频失败模式（基线稿为构造的代表性对照稿，不是另一次模型推理产物；其每一条问题均由 check 真实识别）。
- **本包校验稿**：同一案例下按 SKILL.md 约束写成的稿件（manuscript 四段 + claim_map 14 条 + comparison_matrix 2 行 + gap_response_map 1 链接）。
- 两种稿件用同一个 `check`（`_run_checks`，check 与 selftest 共用）跑分，统计 `verification.json` 的 issues。

## 结果

| 指标 | 无校验基线 | 本包校验稿 |
|---|---|---|
| check `fail_count` | **18** | **0** |
| `warn_count` | 4（来源未引用 ×4） | 1（`claim_7_quote_source_not_provided=[4]`，Dai and Le 原文不在输入，如实告警） |
| finalize `status` | partial（未直接交付） | ok，`missing_information=[]` |

基线稿 18 项 fail 的分布（真实 issue 输出逐类统计）：

| 校验类别 | 拦截数 | 示例 issue |
|---|---|---|
| 空转铺垫（VAGUE 组，7 条容差正则） | 2 | `banned_phrase_in=近年来，自然语言处理领域受到广泛关注。`、`banned_phrase_in=随着深度学习的发展，模型规模越来越大。` |
| 无引用断言 | 1 | `unsourced_claim_in=预训练语言模型达到了当时最佳水平。` |
| 贡献夸大（CONTRIBUTION_OVERCLAIM 组） | 1 | `contribution_overclaim_in=本文彻底解决了语言理解问题，…` |
| 占位符（PLACEHOLDER） | 1 | `placeholder_in=待补引` |
| 相关工作无分组比较 | 1 | `related_work_no_grouping` |
| 空白两票制（v1.4 新增） | 1 | `gap_under_supported=[0/2] ELMo [1] 未覆盖深度双向预训练。` |
| 空白夸大（GAP_OVERCLAIM 组） | 1 | `gap_overclaims_literature=尚无研究探索联合左右语境，…` |
| access 纪律（v1.4 新增） | 2 | `claim_1_direct_support_unavailable=[1]`（second_hand）、`claim_3_direct_support_unavailable=[4]`（metadata_only） |
| 论断未挂到带引用正文句 | 2 | `claim_1_not_linked_to_cited_statement`、`claim_3_not_linked_to_cited_statement` |
| 引用无映射 / 映射缺失 | 5 | `citation_without_claim=1`、`citation_without_claim=3`、`citation_occurrence_without_claim=[1] …` ×3 |
| 空白引用缺原文摘录 | 1 | `gap_citation_missing_source_excerpt=[1] …` |

## 单测级拦截（selftest，正/负例夹具）

同一 `check` 函数在包内 selftest 覆盖的 v1.4 新增拦截（2026-12-03 运行全过）：

- **quote 数值篡改**：引句 "achieves **94** percent accuracy" vs 原文 "achieves **95** percent accuracy" → 模糊匹配相似度 0.875（≥0.70）但引句数字 94 未出现在源窗口 → `claim_1_quote_number_mismatch`。
- **quote 否定极性翻转**：引句 "does require labels" vs 原文 "does **not** require labels" → 极性相反 → `claim_1_quote_polarity_flip`。
- **一致的非逐字引句**："95% accuracy" vs 原文 "95 percent accuracy" → 数字一致、极性一致 → 模糊命中接受（`match=fuzzy_weak`），不误报。
- **空白两票制**：单票 `[1]` → `gap_under_supported`；双票但词面零交集 → `gap_not_derived`；经 comparison_matrix 行取 limitation 的两票正例通过。
- **access 纪律**：second_hand 来源标 `support=direct` → 拦截；relevant_excerpt 标 direct → 放行。

## 本包校验稿为什么不误报（同案例 0 fail）

- 空白句 "上述工作 [1-2] 均只在单向语言模型上得到上下文表示…均未覆盖…深度双向预训练" 引用 ELMo [1] 与 GPT [2]，comparison_matrix 两行均有非空 `limitation`（"浅层拼接独立训练的两个单向语言模型，非深度双向"/"左到右架构使每个 token 只能关注前文"）→ 两票满足；词面交集含 浅层拼接/单向语言模型/左到右架构/关注前文 等 ≥2 个实词 → 不判「推不出来」。
- 正文无空转/夸大/占位表述；"当时最佳"等相对表述带引用与锚点，不触发贡献夸大组。
- 14 条 claim 引句全部逐字命中各自来源文件（连字符容差），无篡改信号；Dai and Le（原文不在输入）如实标 `source_not_provided` 告警而非 fail。
- prep 自动 access 分级：evidence/*.txt 标注「该文献自身全文不在输入中/并非来源论文自身文本」→ 6 条 second_hand、dai2015 → metadata_only；旧 claim_map 未标 `support=direct`，不触发 direct 拦截（新写作按 SKILL.md 只在 access ≥ abstract_only 时标 direct）。

## 结论与边界

- 无校验基线 18 项 fail 中，v1.4 新增检查（两票制、四组正则、access 纪律）直接拦截 5 项，其余为既有引用/映射检查拦截；本包校验稿 0 fail、status=ok，证明新检查在真实案例上不误报。
- 机械校验只证明「结构、引用、词面、数字与极性一致」；转述语义是否真正被引文支撑仍须按 SKILL.md 审稿模式清单人工/Agent 复核（second_hand 来源尤其如此）。
