---
name: intro-related-work-writing
description: 基于给定素材写出可直接进论文的英文引言与相关工作。交付优先：先一次写出完整四段引言（背景→相关工作→研究空白→贡献，段落按 case.json required_sections 为准），再跑脚本机械核验；脚本只校验 claim 溯源与结构，不代写正文。预算紧张时优先保证三个案例引言完整、无编造。适用于引言写作、相关工作、研究空白、贡献表述任务。触发词：引言、相关工作、related work、introduction、literature review。
version: 1.3.2-lite
license: MIT
---

# 引言与相关工作写作（Lite）

**交付优先**：先产出完整引言，再跑核验。脚本 `intro.py` 只做机械校验（claim 溯源、段落结构与编号），**绝不代写正文**；正文由 Agent 亲自写。预算（64 次模型请求 / 900 秒）紧张时，**优先保证每个案例的引言完整且无编造**，核验跑一轮即收尾。

## 工作流（三步）

1. **读契约与素材**：`python3 <skill_root>/scripts/intro.py prep`。先逐条读 `/input/case.json` 的 `output_contract`（确切文件名 / JSON key）与 `task.md` 的体裁、受众、引用格式；`result.json` 必须原样回填 output_contract 全部键，`case_id` 从输入递归定位、绝不写死。prep 自动建 `work/sources.json`（编号来源清单）与 `work/task_spec.json`。

2. **直接写出完整英文引言**：按 case.json `required_sections` 的顺序写 `work/manuscript.json`（`{"text":"…"}`），一次性写完全文，四段即 背景→相关工作→研究空白→贡献（英文案例如 Background / Related Work / Research Gap / Contributions）。写的时候同时落实四条：
   - 他人工作论断逐句带 `[N]`（编号来自 sources.json）；本文观点自指用 this paper / we propose（脚本只认小写，This paper 会被误判为无引用断言）。
   - 相关工作按 问题/方法/数据 分组比较（用 unlike / whereas / in contrast + ≥2 种路线词），不按年份罗列。
   - 研究空白由已引文献的明确局限推出，用 among the reviewed… 限定范围，避免 no prior work has addressed 类绝对断言。
   - 每条贡献带正文锚点（Section / Figure / Table / 实验 / 结果），不夸大范围。
   同步写 `work/claim_map.json`：每条带引用论断一条 `{"claim":…, "source_numbers":[N], "anchor":…, "quote":"该文献原文逐字片段"}`；quote 逐字来自被引文献自己的原文文件，无原文就留空、不编造。空白基于跨文献比较时，写 `work/comparison_matrix.json`（每行 quote / limitation_quote 逐字可核）与 `work/gap_response_map.json`（basis_ids 指向矩阵局限行）。

3. **check + finalize 收尾**：`python3 <skill_root>/scripts/intro.py check` 只校验 claim 溯源与 gap 依据，读 `work/verification.json` 修 fail 项（挂空引用 / 缺段 / 无分组 / 空白无引用 / 贡献无锚点 / quote 未命中），fail_count=0 后 `python3 <skill_root>/scripts/intro.py finalize` 组装 `manuscript.md`、`sources_used.md`、`claim_source_map.md` 并回填 `result.json`（status=ok 需 fail_count=0 且 missing_information=[]）。删文献后 `renumber N` 统一重编号；每轮模型请求后 `tick <requests> <seconds>` 记预算。

## 铁律

1. 只用素材：文献、作者、年份、数字、引句只来自给定材料，缺失如实标 unknown。
2. 编号一致：正文 `[N]` 与 sources.json 连续、无挂空。
3. 无引用不断言：关于他人工作的论断必有 `[N]`。
4. 空白要推出、贡献可对照：贡献一一对应本文方法/图表/结果锚点。
5. 引句逐字：quote 命中只证明文本存在，语义支撑仍需对照原文上下文复核。

## 预算与状态

接近 780 秒或 56 次请求时停止扩写，直接 `finalize` 收尾；已写内容不删。缺素材时如实交付 partial 并注明原因，绝不编造文献或引句。
