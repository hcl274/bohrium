# paper-to-structured-notes

把科研文献整理成**与论文自身章节对齐、字段齐备、可回链复核、可继续复用**的结构化笔记，而不是通读式摘要。

## 解决什么问题

基础 Agent 做文献总结的四个常见失败，本 Skill 用脚本固定：

1. **骨架错位**——套用通用摘要模板。本 Skill 先按论文自身标题识别章节（含 DOCX 标题样式、Markdown `#` 层级），笔记骨架与原文章节一一对应。
2. **要素丢失**——结论的前提条件没记。本 Skill 强制论文卡片六字段（研究问题/数据/方法条件/主要发现/局限/结论）齐全，`check` 报告 `paper_card_missing`；写笔记规则要求结论携带成立条件（样本量、温度、数据集划分、对照组、超参）。
3. **出处笼统**——只给"见原文"。本 Skill 用锚点回链：段落级 `P12-S2-Para1`（char 区间 + 12 位 sha256 前缀，防篡改可核验）> 页码 `p12` > 图表 `Fig. 2`/`Table 1`/`Eq. 3` > `§Methods ¶3` > `L120-134`，加上逐字 quote；页码必须落在实际页范围内、段落锚点必须命中 `anchor_map`、图表必须真实存在于 `float_refs`，否则判 `not_found`。
4. **无法复用**——笔记无法检索比较。本 Skill 输出 `knowledge.jsonl`（一行一条知识点，带 `aliases` 与 `provenance_role`）与统一的字段模板。

## 方法

单脚本多子命令（`extract / show / check / query / finalize / selftest`）+ 分批写 JSON 草稿 + 先 finalize 再补。机械核验六项：C1 quote 逐字、C2 锚点（页/段/图表）、C3 六字段、C4 知识点去重、C5 数值保真（文档级数值集按数值匹配，位数颠倒检测）、C6 出处归属（他引不冒充本文发现）。`status` 由覆盖率规则自动判定（核心覆盖≥0.75、已笔记≥`min(3, 章节数)`、通过引文≥2），且 `output_contract` 合规门禁不通过时 `ok` 自动降级 `partial`。unknown 三分类严格分开。章节识别支持「编号+标题」层级（`level`）；真实标题须大写/编号形态，小写断行残句只进 `heading_uncertainty`（带 `reason`）供人工复核，不误切章节；双栏 PDF 做保守的阅读顺序纠正（`meta.two_column_pages` 记录纠正页数）。`document.title` 自动取首页最大字号/居中标题形态行（版权许可行不参与）。pdftotext 回退路径用空行 + 左缘缩进信号切段，保持段落级锚点粒度。

## 创新点与边界

- **相对基础 Agent 的增量**：段落级确定性锚点 + 逐字 quote + 图表引用存在性校验，把「出处」从口头承诺变成机器可判定字段；数值位数颠倒与出处归属是机器能稳定查出、模型容易犯的两类硬错。
- **相对普通摘要模板的增量**：不重写中间专有草稿，直接组装 `notes.md`/`knowledge.jsonl`/`result.json`；`part_*.json` 断点续写保证超时也有可合并 partial。
- **边界**：锚点核验依赖文本层（扫描件判 failed 而非伪造）；双栏纠正只在证据充分时启用（≥3 块/栏且无跨栏块），pdftotext 回退路径不能可靠纠栏会如实写 degradation；C4–C6 是预警不是裁决，最终语义判断由人/Agent 回原文确认。

## 依赖

纯 Python 标准库即可运行；PDF 解析按优先级使用 PyMuPDF（`pymupdf`/`fitz`）→ `pdftotext -layout`。TXT/MD/TEX/DOCX/HTML 或 `case.json` 内嵌正文无需第三方依赖（DOCX 用 zipfile+XML 解析并保留 WordML 标题层级）。

## 输入 / 输出

- 输入：`/input/`（`case.json`、`task.md`、PDF/TXT/MD/DOCX/TEX/HTML 或内嵌正文）
- 输出：`/app/output/`
  - `notes.md` 论文卡片 + 章节对齐表 + 分节笔记 + 证据表
  - `knowledge.jsonl` 一行一条知识点（可 `grep -i 关键词`）
  - `extraction_index.json` 切分、段落锚点（anchor_map/char 区间/sha256）、图表引用、task 摘录与页映射
  - `result.json` 17 字段结构化结果（`evidence` 带 `id/claim/quote/locator/kind/verified`；`missing_information` 列必填字段缺口；`verification.warnings` 与 `verification.contract_check`）

## 调用步骤

```bash
python3 scripts/notes.py extract     # 解析+切章+段落锚点+图表引用+task 摘录
python3 scripts/notes.py show        # 看章节骨架与锚点（写笔记的依据）
# 分批写 work/part_1.json、part_2.json…（paper_card + section_notes + knowledge_points）
python3 scripts/notes.py check       # C1–C3 硬校验 + C4–C6 预警
# 只改 quote_ok=false / anchor_state=not_found 的条目，逐条核对 warnings
python3 scripts/notes.py finalize    # 无条件组装最终产物 + output_contract 门禁
python3 scripts/notes.py query -- reading order   # 检索知识点（可复用性入口）
python3 scripts/notes.py selftest    # 端到端 + 负例 + DOCX + 双栏（不触碰 /input）
```

> 复用提示：`knowledge.jsonl` 一行一条知识点，可直接 `grep -i "关键词" output/knowledge.jsonl`，
> 或用 `notes.py query -- 关键词` 做字段化检索（未命中时自动回退搜索 notes.md）；需要并排比较时把两条记录字段对齐即可 diff。

## 限制与失败处理

- `quote` 必须逐字（允许去换行与连字符，不改写/翻译/拼接），否则判 `not_found`。
- 没有页映射就不写页码，绝不估算页码；写了页码但超出实际页范围也判 `not_found`；段落锚点必须命中 `anchor_map`。
- 未报告/未覆盖/无法判断三分类严格分开，不混用。
- 扫描件无文本层：写 degradation 且 `status=failed`，不伪造文字。
- 超长文按章节分批处理，避免一次读整篇耗尽预算。
- 所有脚本退出码恒 0，异常写入 `result.json.errors`，正式交付前必须 `check` + `finalize` 闭环。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。变更记录见 `CHANGELOG.md`；公开作品链接见 `GITHUB_URL.txt`。
