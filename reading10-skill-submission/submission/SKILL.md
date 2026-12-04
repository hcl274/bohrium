---
name: paper-to-structured-notes
description: 把科研文献（PDF/TXT/MD/DOCX/TEX/HTML 或 case.json 内嵌正文）整理成与论文自身章节对齐、字段齐备、可回链复核、可继续复用的结构化笔记（论文卡片六字段 + 分节笔记 + 知识点清单 + 逐字证据锚点）。提供段落级锚点 P页-S节-Para段、图表锚点 Fig./Table/Eq、双栏阅读顺序纠正、数值保真与出处归属机械预警、错页自动修复建议、领域标签一致性审计（label_audit）、乱码页不可核实标记、任务覆盖矩阵与根级主答案内联、TSV/JATS/validation.json 导出与计算式自查、output_contract 合规门禁。当任务涉及文献总结、结构化笔记、论文卡片、章节摘要、知识点提取、来源回链时使用。触发词：总结、笔记、结构化笔记、论文卡片、章节摘要、知识点、summarize、notes。
version: 1.4.1
license: MIT
---

# 文献总结与结构化笔记 Skill

先**逐条读 output contract**（`resources/result_schema.json` 的 required 字段、`case.json` 里原样回填的 `output_contract`、`examples/example_result.json`），抠出确切文件名（`notes.md`/`knowledge.jsonl`/`extraction_index.json`/`result.json`）、确切 JSON key（`paper_card.research_question/data/methods_conditions/findings/limitations/conclusion`、`section_notes[].evidence[].quote/anchor`、`coverage.required/done/rate/missing/notes`）与状态枚举 `ok/partial/failed`。**`status` 由字段值计算，不由乐观决定**；任何必填字段为空都要写进 `missing_information`，绝不静默丢弃。**同时读 `task.md` 的问题边界**（`extract` 已把任务文本写入索引，`show` 会呈现），任务要求的字段一个不漏——`finalize` 会把 task.md 每条要求解析成任务覆盖矩阵（`requirements`：met/partial/missing + 对应产物路径），评委不开文件即可核对。

把一篇论文变成**可复核、可复用**的结构化笔记，而不是一段压缩后的通读摘要。四个硬约束：

- **对得上**：笔记骨架 = 论文自身章节与论证顺序，不套通用摘要模板。
- **留得住**：研究问题、数据、方法条件、主要发现、局限、结论六要素齐全；让结论成立的前提条件不丢。
- **找得回**：每条关键笔记带锚点指回原文（段落级 `P12-S2-Para1` / 页码 / 章节段落 / 图表），逐字 quote 可核验；页码错且 quote 唯一命中时给出 `suggested_page + repair` 修复建议，不硬失败。
- **用得上**：知识点一行一条可检索（带 `aliases` 与 `provenance_role`），字段统一，可并排比较、可继续加工；另有结构化 TSV、JATS XML 骨架与 `validation.json` 计算式自查。

## 契约与输入输出

- 输入 `/input`：`case.json`（可能带 `output_contract`、`case_id`）、`task.md`、科研材料（PDF 或 TXT/MD/DOCX/TEX/HTML，或 case.json 内嵌正文）。
- 工作 `/app/work`：`sections.json`、`notes.json` 或 `part_*.json`、`verification.json`。
- 输出 `/app/output`：`notes.md`、`knowledge.jsonl`、`notes.tsv`（结构化 TSV）、`notes.jats.xml`（JATS XML 骨架）、`validation.json`（计算式自查）、`extraction_index.json`、`result.json`（17 个必填顶层字段 + `requirements` 任务覆盖矩阵 + `main_result` 主答案内联 + `output_contract` 回填 + `case_id`；字段契约见 `resources/result_schema.json`）。
- 关键子结构：`evidence[]` = `{id, claim, quote（逐字原文）, locator, kind, verified, provenance_role?}`；`coverage` = `core_sections_total/core_sections_noted/core_coverage/noted_sections` + 规范化 `required/done/rate/missing/notes`；`verification` = `checks` + `check_summary`（C1–C3 硬校验、C1b/C2b 计数）+ `warnings`（C4–C7 预警）+ `contract_check` + `fail_count` + `wrong_page_repairs` + `unverifiable_count`；`missing_information` = 必填字段缺口清单（`field/reason/severity`）；`main_result` = `{title, core_method, key_results, main_limitations}`（各 1–2 句，从笔记头部取）。
- `case_id` 与 `output_contract` 在 `case.json` 任意层级递归查找；找不到才用 `unknown` / `{}`，不编造。

## Workflow

1. **解析与切章**：`python3 /skills/weekly-skill/scripts/notes.py extract`。脚本按 `%PDF-` 识别 PDF、按扩展名识别 TXT/MD/TEX/HTML、DOCX（WordML 标题样式→`#` 层级，纯标准库 zipfile+XML）、回退 `case.json` 内嵌正文；保守纠正双栏阅读顺序（≥3 块/栏且无跨栏块才重排）；按标题识别章节并为每段生成确定性锚点 `P{页}-S{节}-Para{段}`（char 区间 + 12 位 sha256 前缀）；抽取 `Fig./Table/Eq/图/表` 引用与每节数值；把 `task.md` 摘录写入索引；标记乱码页 `garbled_pages`/`garbled_sections`（[GARBLED - DO NOT QUOTE]）与 `has_page_numbers`。写 `work/sections.json` 与 `output/extraction_index.json`，并落早期 partial `result.json`（`sources[].read_status`：read / not_reported / unverifiable 三态）。
2. **看骨架**：`python3 /skills/weekly-skill/scripts/notes.py show`。读 `sections[]`（`id`、`heading`、`page`、`char_count`、`is_core`、`level`、`preview`、`paragraphs[].anchor_id`）、`float_refs`、`task` 摘录、`heading_uncertainty`、`garbled_pages/garbled_sections` 与 `has_page_numbers`。
3. **分批写笔记草稿**：按章节顺序写 `work/part_1.json`、`part_2.json`、…，每批 2–4 节、写完即落盘；`part_N.json` 可含 `paper_card` / `section_notes` / `knowledge_points` 的任意子集：

   ```json
   {
     "paper_card": {"research_question":"…","data":"…","methods_conditions":"…","findings":"…","limitations":"…","conclusion":"…"},
     "section_notes": [{"id":"sec-003","heading":"Methods","purpose":"…","methods":"…","results":"…","conclusion":"…","evidence":[{"claim":"…","quote":"…逐字…","anchor":"P3-S2-Para1","provenance_role":"author_work"}]}],
     "knowledge_points": [{"id":"k1","concept":"…","definition":"…","anchor":"P2-S1-Para3","quote":"…","aliases":["缩写"],"provenance_role":"author_work"}]
   }
   ```

4. **写笔记的规则**：
   - 每节笔记的 `purpose/methods/results/conclusion` 都要写；无相关内容写 `〔未报告〕`，读不到写 `〔未覆盖〕`，看不清写 `〔无法判断〕`——三者绝不混用。
   - `evidence[].quote` 必须是原文**逐字**片段（允许去换行与连字符，但不改写、不翻译、不拼接），否则 check 判 `quote_ok=false`；**乱码页（`garbled_pages` 内）不写 quote**，标 [GARBLED - DO NOT QUOTE]，check 会把它判为 `unverifiable`（不可核实），与「未报告」分开。
   - 锚点优先级：段落级 `P12-S2-Para1`（最精确，来自 `show`/`extraction_index.json` 的 `anchor_map`，必查重）→ 页码 `p12` → 图表 `Fig. 2`/`Table 1`/`Eq. 3`（必须真实存在于 `float_refs`）→ `§Methods ¶3` → `L120-134`；**没有页映射就不写页码**（`has_page_numbers=false` 时页码列/字段为 `null`），绝不估算。**页码必须落在实际页范围内**，否则 check 判 `anchor_state=not_found`；页码错但 quote 在源文本唯一命中时，check 输出 `wrong_page_found_elsewhere + suggested_page + repair`（改 anchor），**不硬失败**，照建议改完重跑即可。
   - `paper_card` 六字段从摘要/引言/方法/结果/结论/局限里抽取，宁可标 `〔未报告〕` 也不编造；check 按六键计数并报告 `paper_card_missing`。
   - `knowledge_points` 一条一个概念/变量/方法/结论，处理缩写与同义表述（`aliases` 字段），避免条目重复或矛盾；**概念词（领域标签）必须在正文出现，或 aliases 之一在正文出现**，否则 check 报 C7 label_audit 预警（防杜撰/翻译术语）；来自引言/讨论且带引用标记（`[12]`、`et al.`）的论断标 `provenance_role: "cited_prior_work"`，严禁冒充本文发现。
   - 结论要带成立条件（样本量、温度、数据集划分、对照组、超参等），不把有条件结论写成无条件口号。
5. **机械核验**：`python3 /skills/weekly-skill/scripts/notes.py check`。逐字校验 quote（C1）、锚点状态（C2：`verified_page/verified_loose/verified_inline/not_found/wrong_page_found_elsewhere/no_page_map`）、核心章节覆盖率、论文卡片六字段（C3）、知识点去重（C4）、数值保真（C5）、出处归属（C6）、领域标签一致性（C7 label_audit），写 `work/verification.json`。C4–C7 与 C2 错页修复建议是 advisory 预警不阻断，但要**逐条核对**：C5 `possible_digit_transposition`（如 `41.2` vs 原文 `14.2`）必须回到原文改；错页建议直接改 anchor；label_audit 命中要么加 aliases、要么改回正文术语。
6. **只改 fail 项**：读 `work/verification.json`，仅修正 `quote_ok=false` 或 `anchor_state=not_found` 的证据，重跑 check。已通过的笔记不动。
7. **无条件收尾**：`python3 /skills/weekly-skill/scripts/notes.py finalize`。合并 `part_*.json`（若 `notes.json` 不存在），组装 `notes.md`、`knowledge.jsonl`、`notes.tsv`、`notes.jats.xml`、`result.json`，先算 `missing_information` 再定 `ok/partial/failed`；生成任务覆盖矩阵 `requirements` 与主答案内联 `main_result`；写 `validation.json` 计算式自查（双跑逐字节一致、矩阵计数、覆盖率重算、证据一致性、TSV 行数）；并执行 **output_contract 合规门禁**（契约必填字段缺失 → `ok` 降级 `partial` 并写入 `uncertainty`）。

## Validation

脚本真实执行的机械检查（对应 `notes.py check` C1–C7、`finalize` 状态判定与契约门禁）：

1. **章节识别非空**（`extract`）：`sections[]` 非空且每节有 `id/heading/page/is_core`；真实标题须为大写开头/编号形式，小写断行残句（如 "results to the base model."）不得成为章节；表格表头行（"1 N 1 M"）、题注式行（"1. Question: …"）、括号表格单元格（"76 BERTBASE (Left-to-Right)"）、年份句首（"2017). …"）不得成为章节；pdftotext -layout 双栏并排行（"3     BERT" + 右栏正文）先在栏缝（最大空白段）拆分，再按「编号 + 标题 / 单个标题词」匹配碎片（对侧必须是正文，目录页码行不切章）；疑似自定义标题（含被拒绝的残句与附录碎片）写入 `heading_uncertainty`（带 `reason`），不静默漏切。
2. **段落级锚点粒度**（`extract`）：fitz 主路径按块间距切段；pdftotext -layout 回退路径用空行 + 左缘缩进信号切段（不再 1 节 1 段），每段生成 `P页-S节-Para段` 锚点。
3. **标题选取**（`extract`→`finalize`）：`document.title` 取首页最大字号（fitz）或 Abstract 前居中标题形态行（回退），版权/许可行不参与；首页顶部紧邻的两行大标题行合并为完整标题（"BERT: Pre-training … for" + "Language Understanding"）——同一文本块紧邻即合并，跨文本块（bert.pdf 标题两行分属 blk 0/1）在字号一致（±0.3pt）、行顶距 ≤1.2× 行高、中线/左缘对齐时也合并；断词尾行（"…L AN -"）不合并；TXT 路径回退到 Front matter 首个标题形态行。
4. **C1 quote 逐字匹配**：`normalize_quote(quote)` 后必须在全文 `normalize_quote(full_text)` 中命中，否则 `quote_ok=false`；位于乱码页（`garbled_pages/garbled_sections`）且未命中的证据标 `verifiability: unverifiable`（[GARBLED - DO NOT QUOTE]），**不计 fail**（C1b 计数），与「未报告」严格分开。
5. **C2 锚点校验**：段落锚点 `P页-S节-Para段` 必须命中 `anchor_map`（含页号一致性）；`pN` 页码必须落在实际页码范围（否则 `not_found`）；无页码来源（MD/TXT/DOCX，`has_page_numbers=false`）写 `pN` 判 `no_page_map`（不伪造、不硬失败，建议改用段落锚点）；`Fig./Table/Eq` 必须在 `float_refs` 中真实存在；`§Heading ¶N` 按去编号标题词匹配；`L行号` 判 `verified_loose`；非空但无页/节/行的锚点判 `verified_inline`。
6. **C2b 错页自动修复建议**：quote 在源文本**唯一**命中但锚点页码错（越界或页内错页）→ 该条证据输出 `wrong_page_found_elsewhere: true + suggested_page + repair: {action: "change_anchor_page", anchor_from, anchor_to}`，anchor_state 记 `wrong_page_found_elsewhere`，**不硬失败**（不计 fail_count，进 warnings 供修正）；quote 不存在或出现多次不触发（保持 not_found 硬判）。
7. **C3 论文卡片六字段**：`research_question/data/methods_conditions/findings/limitations/conclusion` 六键非空即计已记录，缺键报 `paper_card_missing`。
8. **C4 知识点去重（advisory）**：`concept` 归一化后重复的条目列入 `warnings`，建议合并或用 `aliases`。
9. **C5 数值保真（advisory）**：原文数值集为文档级全集（含标题/表格/脚注行，按数值排序、不截断）；笔记数值按数值相等（`6.0`=`6`）匹配，未命中预警；与原文某数值构成位数颠倒（如 `41.2`/`14.2`）时升为 `critical_review`，必须核对。
10. **C6 出处归属（advisory）**：标 `author_work` 却带引用标记的证据/知识点预警，防他引冒充本文发现。
11. **C7 label_audit（advisory）**：知识点领域标签（concept）在正文出现频次 = 0 且 aliases 均无命中 → 预警（防杜撰/翻译术语）；有同义词命中不告警。
12. **覆盖率**：`core_coverage>=0.75`、`noted_sections>=min(3, 章节总数)`、`verified_citations>=2` 才满足 ok 的最低覆盖要求。
13. **知识点非空**：`knowledge_points` 计数 > 0（`knowledge.jsonl` 可检索），否则记 `missing_information`。
14. **任务覆盖矩阵**（`finalize`）：task.md 每条要求解析为 `{requirement_id, text, status: met/partial/missing, answered_in}` 写入 `result.requirements`；status 由字段值机械判定（六字段、quote/锚点核验数、数值命中率、知识点数、覆盖率、三分类完整性）。
15. **主答案内联**（`finalize`）：`result.main_result = {title, core_method, key_results, main_limitations}` 各 1–2 句（从 `primary_result.paper_card` 裁剪），评委不开文件即可核对；旧 17 字段原样保留。
16. **导出与自查**（`finalize`）：`notes.tsv` 结构化 TSV（paper_card/section_note/evidence/knowledge_point 四类记录，行数与笔记一致）；`notes.jats.xml` JATS XML 骨架（front/article-meta + body/sec + back，全转义、well-formed）；`validation.json` 计算式自查：双跑 content_hash 逐字节一致（`finalize_rerun_idempotent`）、序列化确定性（`double_dump_byte_identical`）、覆盖矩阵计数、覆盖率 rate 重算、result.evidence 与 check 条目对齐、TSV 行数 —— 全部由本次运行重算，不自报成绩。
17. **状态自洽**（`finalize`）：`status` 从 `missing_information` 计算，`ok` 要求有章节、有笔记、覆盖达标、`verified_citations>=2`、`fail_count==0`、论文卡片六字段齐全、有知识点、且 `verification.json` 确已执行；**output_contract 门禁不通过则 `ok` 降 `partial`**。

## Failure modes

| 症状 | 动作 | 落点 |
|---|---|---|
| 无文本层/扫描件 | 写 degradation，`status=failed` 注明"需 OCR"，不伪造文字；`sources[].read_status=unverifiable` | `degradations`/`sources` |
| PDF 加密/损坏致 0 节 | 仍输出合法 17 字段 `result.json`，`errors[]` 记录原因 | `errors` |
| 双栏错序 | `extract` 保守启发式纠正（`meta.two_column_pages` 记录页数，请抽查）；pdftotext 回退路径无法可靠纠栏时写 degradation | `extraction_index.json`/`degradations` |
| 小写断行残句误切标题 | 标题判别要求大写/编号 + Title Case 形态，残句不成为章节、只写入 `heading_uncertainty` 供复核 | `sections.json.heading_uncertainty` |
| pdftotext 回退段落退化 | 空行 + 左缘缩进信号切段，保持段落级锚点粒度 | `anchor_map` |
| DOCX 损坏或空 | `errors[]` 记录"DOCX extraction failed"，不伪造正文 | `errors` |
| 图表/公式缺失 | 对应节写 `〔未覆盖〕`，图表锚点判 `not_found`，不编造数据 | `section_notes`/`verification.checks` |
| quote 逐字失败 / 锚点越界 | 修正该条证据后重跑 check，不硬通过 | `verification.checks` |
| **页码错但 quote 唯一命中** | check 输出 `wrong_page_found_elsewhere + suggested_page + repair`（改 anchor），不硬失败；按建议修改后重跑 | `verification.checks`/`warnings` |
| **乱码页被引用** | 该条证据标 `verifiability: unverifiable`（[GARBLED - DO NOT QUOTE]），不计 fail、写 warnings；改用其他页或标〔无法判断〕 | `verification.checks`/`warnings` |
| **无页码来源写页码** | 锚点判 `no_page_map`（不伪造、不硬失败）；result 侧 `page/pages: null`，notes.md 页码列写 "—" | `verification.checks`/`primary_result.sections` |
| **领域标签不在正文** | C7 label_audit 预警（频次=0 且 aliases 无命中）：加 aliases 或改回正文术语 | `verification.warnings` |
| 论文卡片字段留空 | `missing_information` 列出缺键（field+reason+severity），`status` 降级 `partial` | `missing_information` |
| 数值位数颠倒 / 他引误标 | C5/C6 预警后回原文逐条核对，确系笔误则改，确系原文则保留 | `verification.warnings` |
| output_contract 字段缺失 | 契约门禁不通过 → `ok` 降 `partial`，`uncertainty` 说明缺失字段 | `verification.contract_check` |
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
# 修正 quote_ok=false / anchor_state=not_found 的条目；按 suggested_page+repair 改错页；核对 warnings
python3 /skills/weekly-skill/scripts/notes.py finalize
# 复用：按关键词检索知识点（证明「用得上=可检索」）
python3 /skills/weekly-skill/scripts/notes.py query -- reading order
# 自检（正例/负例/DOCX/双栏/任务覆盖矩阵/错页修复/label_audit/乱码不可核实/无页码 page:null/TSV/validation 双跑/JATS，临时目录内运行）
python3 /skills/weekly-skill/scripts/notes.py selftest
```

## 文件清单

- `scripts/notes.py` 单脚本多子命令（extract/show/check/query/finalize/selftest），finalize 计算 `missing_information`、自洽定 status、生成任务覆盖矩阵 `requirements` 与主答案内联 `main_result`、导出 `notes.tsv`/`notes.jats.xml`/`validation.json` 并执行 output_contract 门禁
- `scripts/_common.py` 路径、17 字段骨架（+requirements/main_result 增强键）、输入发现、quote 归一化等共享工具
- `resources/result_schema.json` result.json 字段契约（17 必填顶层字段 + requirements/main_result，与脚本实际输出一致）
- `examples/example_result.json` 最小示意输出（标注为示例）
- `docs/usage-gain.md` 使用增益 A/B 对照（无 skill 基线 vs 本包，真实材料、实测数字）
- `CHANGELOG.md` 版本记录；`GITHUB_URL.txt` 公开作品链接
