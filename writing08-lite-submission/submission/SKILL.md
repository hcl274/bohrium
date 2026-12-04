---
name: intro-related-work-writing
description: 基于给定素材写出可直接进论文的英文引言与相关工作。结构先行：prep 抽取每篇文献的核心句与局限句作为 claim/矩阵种子与第一稿，Agent 先核对原子论断结构、再从结构渲染四段正文（引用编号机械附着），最后跑一次机械核验；脚本只校验 claim 溯源、gap 两票制、禁语四组与结构。适用于引言写作、相关工作、研究空白、贡献表述。触发词：引言、相关工作、related work、introduction。
version: 1.3.5-lite
license: MIT
---

# 引言与相关工作写作（Lite v2）

**交付优先**：正文由 Agent 亲自写，脚本 `intro.py` 只做机械校验（claim 溯源、段落结构、编号）。预算（64 请求 / 900 秒）紧张时，优先保证三个案例的引言**四段齐全、逐句有据、无编造**，核验一轮即收尾。

## 工作流（四轮预算：读 → 结构 → 正文 → 核验）

1. **读契约 + 精读指南 + 拿种子**：`python3 <skill_root>/scripts/intro.py prep`。逐条读 `/input/case.json` 的 `output_contract`（确切文件名 / JSON key）与 `task.md`（体裁、受众、引用格式、必写章节）。然后**只读 `work/read_guide.md`**（每篇摘要/开头/结尾窗口/节选，三篇约 12–18KB），**不把 paper/*.md 全文读入上下文**。prep 已生成三样种子：`work/claim_map.json`（原子论断，局限 quote 逐字）、`work/comparison_matrix.json`（局限行，limitation_quote 已填）、`work/starter_draft.md`（含真实内容的四段第一稿）——**核对、删错、补全，不要推倒重写**。

2. **先核对/补全结构化论断**（原子论断五类：背景 / 他人工作 / 局限 / 空白 / 贡献；每条 `{"claim","source_numbers":[N],"anchor","quote"}`）：
   - quote 逐字来自原文（种子已给；自己新增的从 read_guide 窗口原位摘抄，无原文就留空不编造）；
   - 局限论断是 gap 两票制的票源：至少 2 篇不同文献各 ≥1 条非空局限；
   - 补全 comparison_matrix 各行的 dimension / finding / evaluation_scope / quote（finding 与 quote 要同源逐字）。

3. **从结构渲染正文**：把论断按四段（Background → Related Work → Research Gap → Contributions，按 required_sections）组织进 `work/manuscript.json`（`{"text":"…"}`），引用编号从论断**机械附着**，不从记忆补写。总 350–600 词，每段 3–6 句。可在 starter_draft 上改：把 [EDIT] 段落改写成流畅正文，保留下面的真句素材与 [N]。
   - Related Work：按 问题设定 / 方法路线 / 数据与评价 分组比较，用 unlike / whereas / in contrast；
   - Research Gap：由 ≥2 篇的局限推出，用 among the reviewed works 限定；不写 no prior work has addressed；
   - Contributions：对应方法材料能力，每条带锚点（Section / Figure / Table / 实验 / 结果），动词强度如实（propose≠improve）；
   - 补 `work/gap_response_map.json`（basis_ids 指向矩阵局限行，target_file=方法材料）。

4. **check + finalize**：`python3 <skill_root>/scripts/intro.py check` 读 `work/verification.json` 修 fail 项（挂空引用 / 缺段 / 无分组 / 空白两票 / 贡献无锚点 / quote 未命中 / 禁语），fail_count=0 后 `python3 <skill_root>/scripts/intro.py finalize` 组装 `manuscript.md`、`sources_used.md`、`claim_source_map.md` 并回填 `result.json`（status=ok 需 fail_count=0 且 missing_information=[]）。删文献后 `renumber N`；每轮请求后 `tick <requests> <seconds>`。

## 铁律

1. 只用素材：文献、作者、年份、数字、引句只来自给定材料；缺失标 unknown。
2. 编号一致：正文 `[N]` 与 sources.json 连续、无挂空。
3. 无引用不断言：关于他人工作的论断必有 `[N]`；quote 逐字、语义支撑对照原文上下文。
4. 空白要推出、贡献可对照：贡献一一对应方法/图表/结果锚点。
5. 反模板四组禁语（check 正则硬拦截）：空转开头（"In recent years, ... has attracted increasing attention" / "近年来…广泛关注"）、空白夸大（"no prior work has addressed" / "尚无研究" / "首次"）、贡献夸大（"outperforms all baselines" / "彻底解决了" / "revolutionary"）、占位符（TODO / 待补引 / [?] / ××）。

## 预算

接近 780 秒或 56 次请求时停止扩写，直接 `finalize` 收尾；已写内容不删。缺素材时如实交付 partial 并注明原因，绝不编造。
