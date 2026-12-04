---
name: paper-to-structured-notes
description: 把科研文献（PDF/TXT/MD/DOCX/TEX/HTML 或 case.json 内嵌正文）整理成字段齐备、可回链复核、可复用的结构化笔记：论文卡片六字段+分节笔记+知识点+逐字证据锚点（P页-S节-Para段/Fig/Table/Eq）。触发词：总结、笔记、结构化笔记、论文卡片、章节摘要、知识点、summarize、notes。
version: 1.3.7-lite
license: MIT
---

# 文献总结与结构化笔记 Skill（Lite）

**交付优先**：先一次性写完完整笔记，再跑脚本；脚本只做机械校验与组装，**绝不代写内容**。
预算紧张时优先保证三个固定案例的笔记完整（论文卡片六字段+核心章节+≥2 条核验通过的证据+知识点），宁 partial 不 failed。

## 工作流（4 步；脚本命令与 v1.3.7 相同）

**① 读契约与材料**
`python3 /skills/weekly-skill/scripts/notes.py extract`，然后 `python3 /skills/weekly-skill/scripts/notes.py show` 看章节骨架。
逐条读 `/input/case.json` 的 `output_contract`（required 字段、`*_path` 产物名）与 `/input/task.md` 的问题边界，必填字段一个不漏。

**② 一次性写完整 `work/notes.json`**（v1.3.7 的「extract→show→分批 part_N 草稿」合并为 extract/show 后一次成稿，命令不变）：
- `paper_card` 六要素 `research_question/data/methods_conditions/findings/limitations/conclusion`；无信息写 `〔未报告〕`、读不到 `〔未覆盖〕`、看不清 `〔无法判断〕`，三者不混用；结论带成立条件（数据规模、M=7、patch 4×4、超参等）。
- `section_notes[]` 按 `show` 的章节清单与 `task.md` 要求的章节逐节写 `purpose/methods/results/conclusion`；extract 切章不足时按论文自身标题补节。
- `evidence[]` 每条带逐字 `quote`（不改写/不翻译/不拼接）+ `anchor`：优先段落级 `P页-S节-Para段`（须命中 `extraction_index.json` 的 `anchor_map`），次 `Fig./Table/Eq`（须在 `float_refs` 中存在）或 `pN` 页码。
- `knowledge_points[]` 一行一条，带 `aliases`；带引用标记（`[12]`、`et al.`）的论断标 `provenance_role: "cited_prior_work"`。

**③ 机械校验**
`python3 /skills/weekly-skill/scripts/notes.py check`。只修 `quote_ok=false` 与 `anchor_state=not_found` 的条目再重跑；已通过的不动；C5/C6 advisory 预警逐条核对（数值位数颠倒必须回原文改）。

**④ 无条件收尾**
`python3 /skills/weekly-skill/scripts/notes.py finalize`。组装 `notes.md`/`knowledge.jsonl`/`result.json`（17 顶层字段+`output_contract` 回填+`case_id`）；`status` 由 `missing_information` 计算：ok 需覆盖达标、`verified_citations>=2`、`fail_count==0`、六字段齐全、有知识点；output_contract 门禁不过则降 `partial`。

## 关键子结构
- `evidence[]` = `{id, claim, quote, locator, kind, verified, provenance_role?}`
- `coverage` 归一化 `required/done/rate/missing/notes`；`verification` 含 `checks/check_summary/warnings/fail_count`
- 契约见 `resources/result_schema.json`；最小示意见 `examples/example_result.json`
