---
name: scientific-pdf-evidence-extractor
description: 科研 PDF 文献解析与可核验结构化提取。读取 /input/case.json 与 task.md 的 output_contract，直接提取标题/作者/摘要/章节/公式/表/图/参考文献并逐题作答，答案配物理页码+逐字引用，输出 result.json。触发词：文献解析、论文阅读、PDF 解析、结构化提取。
version: 1.8.0-lite
license: MIT
---

# 科研 PDF 解析 Skill（Lite）

**交付优先**：先按契约一次性提取完所有结构化结果（标题/作者/摘要/章节/公式/表/图/参考文献 + `answers`）并写齐证据，再跑脚本；脚本只做确定性解析与机械校验，**绝不代写结论**。预算紧张时优先保证三个案例的结构化字段与 `answers` 齐全，宁 `partial` 不 `failed`。

## 工作流（4 步；脚本命令与 v1.8.0 相同）

**① 读契约与 PDF**
读 `/input/case.json` 的 `output_contract`（`required_keys`、`notes_path`、`required_files`）与 `/input/task.md` 的问题清单；确认 `/input` 里的 PDF。把每个必填字段列成清单，一个不漏。

**② 按契约直接提取结构化结果**（先完成提取，再跑脚本）
```bash
SKILL_ROOT="${SKILL_ROOT:-/skills/weekly-skill}"
python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" run
```
它写 `/app/work/parsed.json`、`/app/output/extracted_text.md`、`extracted_chrome.md` 与 `result.json` 草稿。随后在 `result.json` 的 `primary_result` 按契约写入标题/作者/单位/摘要/章节/表/图/公式/参考文献及 `answers`（逐题作答，数字可溯源）；`document_structure` 由脚本自动回填。每个答案配 `evidence`：`{"field","page","quote","locator":"paper p.N [Bxxxx]","kind","claim"}`，数字必须出现在同一 quote 中。合同文件（如 `notes.md`）必须真实写出且非空。

**③ 跑一次 finalize 校验并回填**
```bash
python3 -B "$SKILL_ROOT/scripts/finalize.py"
```
它保留 Agent 答案，回填 `document_structure`、证据核验（页码/区块/逐字引用）、状态与产物清单。只修真实失败——quote 未逐字命中、页码越界、必填字段为空、文件缺失——后再重跑一次，不伪造。

**④ 诚实标注缺失**
原文没有/读不到的内容写 `{"status":"not_reported","reason","search_scope","search_terms":[...]}`（或 `cannot_determine`），配 `kind="absence"` 空 quote 证据，不用空答案冒充完成。`status=ok` 需 `parse.status=ok` 且契约字段、证据、文件全部通过，否则如实保留 `partial`/`blocked`。

`SKILL_ROOT` 默认 `/skills/weekly-skill`；本地可用 `WEEKLY_INPUT_DIR`/`WEEKLY_WORK_DIR`/`WEEKLY_OUTPUT_DIR` 隔离。可选演示（仅题面要求时）才跑 `build_deck.py`/`render_preview.py`。
