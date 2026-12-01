---
name: paper-to-structured-notes
description: 把科研文献（PDF/TXT/DOCX/HTML 或 case.json 内嵌正文）整理成与论文自身章节对齐、字段齐备、可回链复核、可继续复用的结构化笔记（论文卡片六字段 + 分节笔记 + 知识点清单 + 逐字证据锚点）。当任务涉及文献总结、结构化笔记、论文卡片、章节摘要、知识点提取、来源回链时使用。触发词：总结、笔记、结构化笔记、论文卡片、章节摘要、知识点、summarize、notes。
version: 1.3.0
license: MIT
---

# 文献总结与结构化笔记 Skill

先**逐条读 output contract**（`resources/result_schema.json` 的 required 字段、`case.json` 里原样回填的 `output_contract`、`examples/example_result.json`），抠出确切文件名（`notes.md`/`knowledge.jsonl`/`extraction_index.json`/`result.json`）、确切 JSON key（`paper_card.research_question/data/methods_conditions/findings/limitations/conclusion`、`section_notes[].evidence[].quote/anchor`、`coverage.required/done/rate/missing/notes`）与状态枚举 `ok/partial/failed`。**`status` 由字段值计算，不由乐观决定**；任何必填字段为空都要写进 `missing_information`，绝不静默丢弃。

把一篇论文变成**可复核、可复用**的结构化笔记，而不是一段压缩后的通读摘要。四个硬约束：

- **对得上**：笔记骨架 = 论文自身章节与论证顺序，不套通用摘要模板。
- **留得住**：研究问题、数据、方法条件、主要发现、局限、结论六要素齐全；让结论成立的前提条件不丢。
- **找得回**：每条关键笔记带锚点指回原文（页码/章节/段落），逐字 quote 可核验。
- **用得上**：知识点一行一条可检索，字段统一，可并排比较、可继续加工。

## 契约与输入输出

- 输入 `/input`：`case.json`（可能带 `output_contract`、`case_id`）、`task.md`、科研材料（PDF 或 TXT/DOCX/HTML，或 case.json 内嵌正文）。
- 工作 `/app/work`：`sections.json`、`notes.json` 或 `part_*.json`、`verification.json`。
- 输出 `/app/output`：`notes.md`、`knowledge.jsonl`、`extraction_index.json`、`result.json`（17 个顶层字段 + `output_contract` 回填 + `case_id`；字段契约见 `resources/result_schema.json`）。
- 关键子结构：`evidence[]` = `{id, claim, quote（逐字原文）, locator, kind, verified}`；`coverage` = `core_sections_total/core_sections_noted/core_coverage/noted_sections` + 规范化 `required/done/rate/missing/notes`；`verification` = `checks` + `check_summary`（C1–C3）+ `fail_count`；`missing_information` = 必填字段缺口清单（`field/reason/severity`）。
- `case_id` 与 `output_contract` 在 `case.json` 任意层级递归查找；找不到才用 `unknown` / `{}`，不编造。

## Workflow

1. **解析与切章**：`python3 /skills/weekly-skill/scripts/notes.py extract`。脚本按 `%PDF-` 识别 PDF、按扩展名识别 TXT/MD/HTML、回退 `case.json` 内嵌正文；纠正双栏阅读顺序、按标题识别章节，写 `work/sections.json` 与 `output/extraction_index.json`，并落早期 partial `result.json`。
2. **看骨架**：`python3 /skills/weekly-skill/scripts/notes.py show`。读 `sections[]`（`id`、`heading`、`page`、`char_count`、`is_core`、`level`、`preview`）与 `heading_uncertainty`。
3. **分批写笔记草稿**：按章节顺序写 `work/part_1.json`、`part_2.json`、…，每批 2–4 节、写完即落盘；`part_N.json` 可含 `paper_card` / `section_notes` / `knowledge_points` 的任意子集：

   ```json
   {
     "paper_card": {"research_question":"…","data":"…","methods_conditions":"…","findings":"…","limitations":"…","conclusion":"…"},
     "section_notes": [{"id":"sec-003","heading":"Methods","purpose":"…","methods":"…","results":"…","conclusion":"…","evidence":[{"claim":"…","quote":"…逐字…","anchor":"p3 §Methods ¶2"}]}],
     "knowledge_points": [{"id":"k1","concept":"…","definition":"…","anchor":"p2 §Introduction","quote":"…"}]
   }
   ```

4. **写笔记的规则**：
   - 每节笔记的 `purpose/methods/results/conclusion` 都要写；无相关内容写 `〔未报告〕`，读不到写 `〔未覆盖〕`，看不清写 `〔无法判断〕`——三者绝不混用。
   - `evidence[].quote` 必须是原文**逐字**片段（允许去换行与连字符，但不改写、不翻译、不拼接），否则 check 判 `quote_ok=false`。
   - 锚点优先级：能定位到页写 `p12`；能定位到章节段落写 `§Methods ¶3`；只有行号写 `L120-134`；**没有页映射就不写页码**，绝不估算。**页码必须落在实际页范围内**，否则 check 判 `anchor_state=not_found`。
   - `paper_card` 六字段从摘要/引言/方法/结果/结论/局限里抽取，宁可标 `〔未报告〕` 也不编造；check 按六键计数并报告 `paper_card_missing`。
   - `knowledge_points` 一条一个概念/变量/方法/结论，处理缩写与同义表述，避免条目重复或矛盾。
5. **机械核验**：`python3 /skills/weekly-skill/scripts/notes.py check`。逐字校验 quote（C1）、锚点状态（C2：`verified_page/verified_loose/verified_inline/not_found`）、核心章节覆盖率、论文卡片六字段（C3）、知识点计数，写 `work/verification.json`。
6. **只改 fail 项**：读 `work/verification.json`，仅修正 `quote_ok=false` 或 `anchor_state=not_found` 的证据，重跑 check。已通过的笔记不动。
7. **无条件收尾**：`python3 /skills/weekly-skill/scripts/notes.py finalize`。合并 `part_*.json`（若 `notes.json` 不存在），组装 `notes.md`、`knowledge.jsonl`、`result.json`，先算 `missing_information` 再定 `ok/partial/failed`。

## Validation

脚本真实执行的机械检查（对应 `notes.py check` C1–C3 与 `finalize` 状态判定）：

1. **章节识别非空**（`extract`）：`sections[]` 非空且每节有 `id/heading/page/is_core`；疑似自定义标题写入 `heading_uncertainty`，不静默漏切。
2. **C1 quote 逐字匹配**：`normalize_quote(quote)` 后必须在全文 `normalize_quote(full_text)` 中命中，否则 `quote_ok=false`。
3. **C2 锚点校验**：`pN` 页码必须落在实际页码范围（否则 `not_found`）；`§Heading ¶N` 按去编号标题词匹配；`L行号` 判 `verified_loose`；非空但无页/节/行的锚点判 `verified_inline`。
4. **C3 论文卡片六字段**：`research_question/data/methods_conditions/findings/limitations/conclusion` 六键非空即计已记录，缺键报 `paper_card_missing`。
5. **覆盖率**：`core_coverage>=0.75`、`noted_sections>=min(3, 章节总数)`、`verified_citations>=2` 才满足 ok 的最低覆盖要求。
6. **知识点非空**：`knowledge_points` 计数 > 0（`knowledge.jsonl` 可检索），否则记 `missing_information`。
7. **状态自洽**（`finalize`）：`status` 从 `missing_information` 计算，`ok` 要求有章节、有笔记、覆盖达标、`verified_citations>=2`、`fail_count==0`、论文卡片六字段齐全、有知识点、且 `verification.json` 确已执行。

## Failure modes

| 症状 | 动作 | 落点 |
|---|---|---|
| 无文本层/扫描件 | 写 degradation，`status=failed` 注明"需 OCR"，不伪造文字 | `degradations` |
| PDF 加密/损坏致 0 节 | 仍输出合法 17 字段 `result.json`，`errors[]` 记录原因 | `errors` |
| 双栏错序 | 章节按标题聚合、正文按块顺序保留；页码锚点仍可回链 | `extraction_index.json` |
| 图表/公式缺失 | 对应节写 `〔未覆盖〕`，不编造数据 | `section_notes` |
| quote 逐字失败 / 锚点越界 | 修正该条证据后重跑 check，不硬通过 | `verification.checks` |
| 论文卡片字段留空 | `missing_information` 列出缺键（field+reason+severity），`status` 降级 `partial` | `missing_information` |
| 超长文 | 按 `show` 章节清单分批处理，避免一次读整篇耗尽预算 | `part_*.json` |
| 输出目录不可写 / 依赖缺失 | 所有脚本退出码恒 0，异常写入 `result.json.errors`；fitz→`pdftotext -layout` 降级 | `errors`/`degradations` |

## 预算与断点

- 硬预算：**64 次模型请求 / 900 秒 / 单次 16384 token**（含 reasoning）。
- 到约 **780 秒或 56 次请求**时停止写新节，直接 `check` + `finalize`；已写草稿不删。
- 每批 2–4 节写一个 `part_N.json`，确保超时/被杀也有可合并的 partial 结果。

## 最小示例

输入 `case.json`：`{"case_id":"demo"}`；材料为一篇 3 节论文 PDF/TXT。调用：

```bash
python3 /skills/weekly-skill/scripts/notes.py extract
python3 /skills/weekly-skill/scripts/notes.py show
# 分批写 work/part_1.json、part_2.json…（示意输出见 examples/example_result.json，仅示例）
python3 /skills/weekly-skill/scripts/notes.py check
# 修正 quote_ok=false / anchor_state=not_found 的条目
python3 /skills/weekly-skill/scripts/notes.py finalize
# 复用：按关键词检索知识点（证明「用得上=可检索」）
python3 /skills/weekly-skill/scripts/notes.py query -- reading order
```

## 文件清单

- `scripts/notes.py` 单脚本多子命令（extract/show/check/query/finalize/selftest），finalize 计算 `missing_information` 并自洽定 status
- `scripts/_common.py` 路径、17 字段骨架、输入发现、quote 归一化等共享工具
- `resources/result_schema.json` result.json 字段契约（17 顶层字段，与脚本实际输出一致）
- `examples/example_result.json` 最小示意输出（标注为示例）
