---
name: intro-related-work-writing
description: 基于给定素材写出可直接进论文的英文引言与相关工作。交付优先：先按精读指南读摘要/引言/局限窗口（绝不倾倒全文），一次写出完整四段引言（Background/Related Work/Research Gap/Contributions，段落按 case.json required_sections），再跑一次机械核验；脚本只校验 claim 溯源、gap 两票制、禁语四组与结构，不代写正文。适用于引言写作、相关工作、研究空白、贡献表述。触发词：引言、相关工作、related work、introduction。
version: 1.3.4-lite
license: MIT
---

# 引言与相关工作写作（Lite v2）

**交付优先**：正文由 Agent 亲自写，脚本 `intro.py` 只做机械校验（claim 溯源、段落结构、编号）。预算（64 请求 / 900 秒）紧张时，优先保证三个案例的引言**四段齐全、逐句有据、无编造**，核验一轮即收尾。

## 工作流（三步）

1. **读契约 + 精读指南**：`python3 <skill_root>/scripts/intro.py prep`。逐条读 `/input/case.json` 的 `output_contract`（确切文件名 / JSON key）与 `task.md`（体裁、受众、引用格式、必写章节）。然后**只读 `work/read_guide.md`**——每篇文献的摘要、开头窗口（引言）、结尾窗口（局限/未来工作）与任务节选，三篇合计约 12–18KB。**不要把 paper/*.md 全文（可达 300KB）读入上下文**，否则预算烧穿、引言写不完。

2. **一次写完全部产物**：
   - `work/manuscript.json`（`{"text":"…"}`）：四段 = Background → Related Work → Research Gap → Contributions（按 case.json `required_sections`，英文案例用英文标题）。总 350–600 词，每段 3–6 句。
   - `work/claim_map.json`：每条带引用论断一条 `{"claim","source_numbers":[N],"anchor","quote"}`；quote 从 read_guide 窗口**原位逐字摘抄**（无原文就留空，绝不编造）。
   - 空白基于跨文献比较时：`work/comparison_matrix.json`（每行 quote / limitation_quote 逐字）与 `work/gap_response_map.json`（basis_ids 指向矩阵局限行，target_file 用我们的方法材料）。

   **四段写作规格**：
   - Background：领域共性动机 → 具体问题（预训练表征/生成能力）→ 数据高效约束；**禁用空转开头**（"In recent years, ... has attracted increasing attention" 类直接删）。
   - Related Work：按 **问题设定 / 方法路线 / 数据与评价** 三个维度分组比较（如降噪自编码、统一文本到文本、排列语言建模三条路线），每组 2–3 句，用 unlike / whereas / in contrast + ≥2 种比较词；**不是按年份逐篇摘要**。
   - Research Gap：由已引文献的**明确局限**推出（跨文献共同的未覆盖场景），用 among the reviewed works 限定范围；**不写 no prior work has addressed 类绝对断言**。**两票制**：空白须引 ≥2 篇文献，且 comparison_matrix 中这两篇都要有非空 limitation_quote（原句摘抄），空白措辞与这些局限原文须共享 ≥1 个实词（如 data / pretraining / scale）——写不出来的空白会被 check 判 fail。
   - Contributions：对应我们的方法材料的具体能力（数据高效预训练），每条带正文锚点（Section / Figure / Table / 实验 / 结果），不夸大范围；2–4 条。**动词强度如实**：propose≠improve，做了实验才写 achieve/report，只提出构想只写 propose/present。
   - 相邻段共享关键词衔接；他人工作论断逐句带 `[N]`；本文自指用 this paper / we propose（小写，脚本只认小写）。

3. **check + finalize**：`python3 <skill_root>/scripts/intro.py check` 读 `work/verification.json` 修 fail 项（挂空引用 / 缺段 / 无分组 / 空白无引用 / 贡献无锚点 / quote 未命中），fail_count=0 后 `python3 <skill_root>/scripts/intro.py finalize` 组装 `manuscript.md`、`sources_used.md`、`claim_source_map.md` 并回填 `result.json`（status=ok 需 fail_count=0 且 missing_information=[]）。删文献后 `renumber N` 重编号；每轮请求后 `tick <requests> <seconds>`。

## 铁律

1. 只用素材：文献、作者、年份、数字、引句只来自给定材料；缺失标 unknown。
2. 编号一致：正文 `[N]` 与 sources.json 连续、无挂空。
3. 无引用不断言：关于他人工作的论断必有 `[N]`；quote 逐字、语义支撑对照原文上下文。
4. 空白要推出、贡献可对照：贡献一一对应方法/图表/结果锚点。
5. 反模板四组禁语（check 正则硬拦截）：空转开头（"In recent years, ... has attracted increasing attention" / "近年来…广泛关注"）、空白夸大（"no prior work has addressed" / "尚无研究" / "首次"）、贡献夸大（"outperforms all baselines" / "彻底解决了" / "revolutionary"）、占位符（TODO / 待补引 / [?] / ××）。

## 预算

接近 780 秒或 56 次请求时停止扩写，直接 `finalize` 收尾；已写内容不删。缺素材时如实交付 partial 并注明原因，绝不编造。
