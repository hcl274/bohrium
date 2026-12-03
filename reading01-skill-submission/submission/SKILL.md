---
name: scientific-pdf-evidence-extractor
description: 科研 PDF 文献解析、结构化与可核验问答；触发场景包括「解析这篇论文/PDF」「提取全文与阅读顺序」「恢复双栏/多栏顺序」「表格/公式/参考文献提取」「按页码给出原文依据」。用于多栏阅读顺序、复杂表格、公式与编号、章节/图表/参考文献、页眉页脚/脚注、扫描件 OCR，以及基于原文的提取、翻译、比较和数值推理；输出带物理页码、区块定位和逐字引用的 result.json。
version: 1.11.0
license: MIT
---

# 科研 PDF 解析：先答完题，再让每条答案可回查

先读取 `/input/case.json` 与 `/input/task.md`。逐条抄出 output contract 的文件名、JSON key、层级、允许值和必需结构；题面要求高于本文件的示例。不要先写解析报告再猜问题，也不要从文件名、领域标签或相似论文补造正文。

## Workflow

1. **锁定交付合同。** 找到 `output_contract.required_keys`（或 JSON-Schema 的 `required`）、`notes_path`、`required_files` 及题面额外文件。把每个必填答案列成清单；区分直接提取、翻译、比较、派生计算和“原文未报告”。
2. **建立确定性解析底座。** 运行：
   ```bash
   SKILL_ROOT="${SKILL_ROOT:-/skills/weekly-skill}"
   python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" run
   ```
   它会写 `/app/work/parsed.json`、`/app/output/extracted_text.md`、`/app/output/extracted_chrome.md` 和带 19 个基础字段的 `result.json` 草稿。页眉、页脚、独立页码和脚注与正文分离；双栏按视觉阅读顺序重排。
   **解析预算（先答完题，再让每条答案可回查）：** 题目只问前几页时，用页码范围解析，把请求留给作答而不是读无关页：
   ```bash
   python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" run --pages 1-8      # 只解析物理页 1-8
   python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" run --max-pages 6    # 只解析前 6 页
   python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" run --pages 2,5-9    # 列表与区间可混用
   ```
   页码是 PDF 物理页（pdfinfo 顺序，1 基）；`--pages` 与 `--max-pages` 取交集。全文档总页数仍保留在 `source.pages` 与 `parse.pages`，证据页码校验依旧对全文档生效；`parse.page_scope` 记录实际解析范围。若题目要求全文档结构（如参考文献总数），不要用页码范围。
3. **核对结构清单。** 打开 `result.json` 的 `primary_result.document_structure`，检查标题、作者、单位、摘要、章节、表、图、公式、参考文献、脚注、页眉页脚是否都有页码。对复杂表格、跨页续表、多块公式和扫描页，用环境提供的 PDF 渲染工具抽查对应物理页；解析器的几何推断不能代替目视核对。正文中的 `[16]`、`[Vaswani et al., 2017]` 是引用，不是参考文献条目；只有 `References`/`参考文献` 章节之后的内容才进入 `references`。表格必须有 `Table N`/`表 N` 题注，或至少三个数值单元组成的网格；`Figure` 题注不能当作表格。
4. **模型复审 change_log（解析异常项）。** 打开 `result.json` 的 `changes`：解析器把异常项（乱码页、OCR 兜底、表格几何重建与 span 推断、公式符号修复、重叠文本去重、原生库后备）列为 `status:"pending_review"`。逐条复核（渲染对应物理页/查看 `raw_text`/`cells`），把状态改为 `confirmed`、`corrected`（附 `correction` 说明修正了什么）或 `dismissed`，并填 `decided_by`。不要删除条目，也不要未复核就改状态。`finalize.py` 以 C8 报告复核进度：未复核项只计 warning，不判失败，但提交前应清零。
5. **完成题目，而不是只交解析。** 把答案写入 `primary_result` 的合同路径；生成的 Markdown、CSV、notes 等文件必须真实存在且非空。每个答案配 `evidence`：
   ```json
   {"field":"answer","page":3,"locator":"paper p.3 [B0042]",
    "quote":"原文中连续出现的一句话或一个表格标签","kind":"direct","claim":"该证据支持什么"}
   ```
   `field` 优先精确指向答案叶节点，例如 `answer`、`scores.control`、`answers.0.text`；同一对象的成组答案也可用父路径，但该 quote 必须覆盖组内全部数字。页码是 PDF 物理页，不是 PDF 阅读器标签。
6. **组装并验证。** 运行：
   ```bash
   python3 -B "$SKILL_ROOT/scripts/finalize.py"
   ```
   脚本保留 Agent 写入的答案，补全解析结构、`document_structure`、证据核验、状态、根镜像和产物清单；不会代填答案，也不会把缺失内容写成成功。
7. **只修真实失败。** 若合同字段为空、文件为空、页码越界或 quote 找不到，修正后再次运行。不要为了把 `partial` 改成 `ok` 而改小结论、删除反例或伪造引用。

## 答案与证据规则

- **直接提取**：`kind="direct"`。答案中的每个数字和含数字标识符（如 `GPT-4`、`v42`）都必须出现在同一 `field` 的已验证 quote 中；单位、正负号、百分号和数量级不得改写。
- **翻译**：`kind="translation"`。quote 用原文，不把译文冒充逐字原文；数字允许语言中的等价写法，但页码与语义由 Agent 负责。
- **派生计算**：`kind="derived"`，并给 `operands`、`value` 与只含数字、括号、正负号和 `+ - * /` 的 `derivation`。操作数必须能在 quote 中找到；不要用“大约”“约等于”掩盖无法精确复算的结果。
- **表格**：证据同时给 `table`、`row`、`column`、`value`。行列优先写唯一标签，0 基索引仅在标签缺失时使用；跨页续表要写清 part 和 page。每张表的 `cells` 与 `rows` 平行，保留空单元格语义：有文本=文本；有框但无文本=`""`；该行不存在此单元格=`null`（几何推断，字段说明见 `cell_semantics`）。引用空单元格时按 `cells` 网格取位，不要用 `""` 与 `null` 互替。
- **原文未报告**：答案写 `{"status":"not_reported","reason":"...","search_scope":"...","search_terms":["..."]}`；证据用 `kind="absence"`、空 quote、明确 locator 和相同检索词。它只证明“在声明范围内未检索到”，不是语义上绝对不存在的证明。无法判断则用 `cannot_determine` 并附实际直接证据。
- **冲突材料**：并列报告两个值和各自页码，不要擅自选一个；在 `uncertainty` 说明冲突。
- 一个答案有多条证据时分别给相同 `field`；父级证据只能覆盖其子路径，不能拿一条泛泛的“全文总结”替代具体页码证据。`finalize.py` 会把合同答案镜像到结果根，但不会覆盖系统字段。
- `finalize.py` 会为通过逐字校验的答案证据自动补 `context`（所在 block 的原文摘要与 bbox，由脚本回查得到，不是模型自述）；证据写不清时优先引用所在 block 的连续原文。

## 输出状态

`parse.status` 与 `case_status` 必须分开：

- `parse.status=ok|partial|failed`：文档是否读得出、是否有降级；它不表示题目是否答完。
- `case_status=complete|incomplete|blocked|failed`：合同答案和文件是否齐备，且必填答案证据是否通过校验。
- 顶层 `status` 是二者的保守组合：只有解析成功且案例完成才是 `ok`；有内容但未完成是 `partial`；完全无文本层是 `failed`。

`result.json` 必须保留 17 个基础字段，并包含 `parse`、`case_status`。`primary_result.document_structure` 是完整性清单，不是答案本身；`primary_result.document` 保存未截断的块、表格网格、公式片段和定位信息。`artifacts` 只列真实存在的文件。

## Validation

`finalize.py` 必须逐项报告，不能用“解析看起来不错”代替：

1. **合同字段**：每个 required key 都有非空值；数字 0 和布尔 false 是合法值，空串、空容器和 null 不是。
2. **合同文件**：`notes_path` 和每个 `required_files` 都在输出目录内、非空且真实存在。
3. **页码**：每个证据页码在 1..总页数内；locator 与 `page` 不矛盾。
4. **逐字引用**：quote 在声明页的原始 block 内连续命中；允许空白折叠、NFKC、引号/破折号和断词连字符差异，不允许跨 block 拼接或改写。
5. **数字溯源**：答案数字/标识符来自关联 quote；派生计算可精确复算，表格值等于对应单元格。
6. **表格一致性**：`table`、`row`、`column`、`value` 指向同一网格位置。
7. **缺失声明**：`not_reported`/`cannot_determine` 具备 reason、scope、terms 和对应证据，不用空答案冒充“没有”。
8. **change_log 复核**（C8）：解析异常项的状态应为 `confirmed`/`corrected`/`dismissed`；`pending_review` 只计 warning 不计失败，但提交前应清零。

验证结果写入 `verification.checks`（C1–C8），并保留 `fail_count` 与 `warn_count`。结构清单中的空项只是诊断：原文没有公式或表格时，不应因此把整题判失败。

## Failure modes

| 症状 | 动作 |
|---|---|
| 只有解析清单、合同答案为 null | 回到 task.md 逐题作答；保持 `case_status=blocked`，不要用 `status=ok` 掩盖 |
| quote 在全文有、但在声明页找不到 | 改正页码或换同页连续片段；不得删掉限定词来凑匹配 |
| 数字只在计算结果中出现、quote 中没有 | 改引包含原始数值的句子；若为计算，补 operands 与 derivation |
| 表格答案是拼接出的整行 | 改引单元格或 caption，并给 table/row/column/value |
| 双栏串行、页眉混入正文 | 查看 `extracted_chrome.md` 与块坐标；对问题页渲染复核，不要按文本文件行号猜栏。页眉页脚只在外缘 8% 高度带内且同文重复 ≥2 页才标记；标记保留坐标、不删除块 |
| 扫描页无文字 | 让解析器尝试 300 dpi OCR（OCR 块带 `ocr:true`，与原生文字分离存储，正文 dump 加 [OCR 页面] 标记）；仍失败则写 `degradations` 和 `pending_human`，不得编造正文 |
| 乱码（缺 ToUnicode） | 检查 `degradations` 的 `parse.garbled` 与 `changes` 待复核项；受影响页渲染复核，保留原码位不“修复” |
| 加密 PDF | 检查 `errors` 的 `parse.encrypted`；报告无法读取，不得声称成功 |
| 跨页续表 | 看表格的 `continuation_group`/`continuation_part`/`continuation_pages`；行不合并，引用时分部注明页码 |
| 空单元格引用 | 按表的 `cells` 网格取位：`""`=有框无文本，`null`=该行无此单元格；不要互替 |

## 自查与对照基准

提交或改版后先跑回归（全部走确定性脚本，数字可复现）：

```bash
python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" selftest
R01_FORCE_PDFTOTEXT=1 python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" selftest
```

`selftest` 覆盖双栏阅读顺序（含稀疏右栏栏沟回归 `sparse_column_gutter_ok`）、2 列表格网格（含空单元格语义）、同基线散文+内联表侧向救援（`mixed_baseline_table_rescued`）、公式编号与无编号展示公式（`unlabeled_formula_detected`）、参考文献条目完整性（`references_complete`）、`--pages` 解析预算与 17 基础字段的正反例。真实案例的「裸 pdftotext 基线 vs 本包」量化对照见 `docs/usage-gain.md`（gpt3.pdf 75 页实测）。`characterization.json` 记录方法覆盖范围、失效模式与证据工件；均为可复现自查材料，不冒充平台正式案例结果。

## 最小调用示例（示意，不是正式案例）

输入：`/input/case.json` 的合同要求 `answer`，`task.md` 要求给出论文报告的准确率；实际 PDF 已放入 `/input`。

```bash
python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" run
# Agent 在 result.json 的 primary_result 写 {"answer": 0.97}，
# 并在 evidence 写 {"field":"answer","page":2,"quote":"Ours achieves 0.97.",
# "locator":"paper p.2 [B0042]","kind":"direct","claim":"准确率"}
python3 -B "$SKILL_ROOT/scripts/finalize.py"
```

示意输出的关键部分：

```json
{"status":"ok","parse":{"status":"ok"},"case_status":"complete",
 "primary_result":{"answer":0.97,"document_structure":{"pages":2}},
 "evidence":[{"field":"answer","page":2,"quote":"Ours achieves 0.97.","verified":true}]}
```

数字和论文文本均为示意；实际运行必须以输入 PDF 与 `result.json` 为准。

## 预算与完成标准

总预算 900 秒、最多 64 次模型请求。到 780 秒或第 56 次请求时停止扩展阅读，先提交当前最佳答案并运行 `finalize.py`。省请求的两个手段：① 题面只问局部内容时用 `--pages/--max-pages` 解析预算（见步骤 2）；② 只读 `extracted_text.md`/`parsed.json` 的结构化产出，不为每个问题重读原文。完成标准不是“文件很多”，而是：合同每个字段有值、每个关键值有页码与逐字证据、要求的文件可打开、验证结果与自述一致。

题面明确要求演示文稿时，Agent 可自行产出并保证 `required_files` 真实存在；本包解析主路径不附带 PPT 构建脚本。
