# paper-to-structured-notes

把科研文献整理成**与论文自身章节对齐、字段齐备、可回链复核、可继续复用**的结构化笔记，而不是通读式摘要。

## 解决什么问题

基础 Agent 做文献总结的四个常见失败，本 Skill 用脚本固定：

1. **骨架错位**——套用通用摘要模板。本 Skill 先按论文自身标题识别章节，笔记骨架与原文章节一一对应。
2. **要素丢失**——结论的前提条件没记。本 Skill 强制论文卡片六字段（研究问题/数据/方法条件/主要发现/局限/结论）齐全，`check` 报告 `paper_card_missing`。
3. **出处笼统**——只给"见原文"。本 Skill 用锚点（`p12` / `§Methods ¶3` / `L120-134`）+ 逐字 quote 回链；页码必须落在实际页范围内，否则判 `not_found`。
4. **无法复用**——笔记无法检索比较。本 Skill 输出 `knowledge.jsonl`（一行一条知识点）与统一的字段模板。

## 方法

单脚本多子命令（`extract / show / check / query / finalize / selftest`）+ 分批写 JSON 草稿 + 先 finalize 再补。`status` 由覆盖率规则自动判定（核心覆盖≥0.75、已笔记≥`min(3, 章节数)`、通过引文≥2），锚点状态分 `verified_page / verified_loose / verified_inline / not_found`，unknown 三分类严格分开。章节识别支持「编号+标题」层级（`level`），疑似自定义标题会写入 `extraction_index.json.heading_uncertainty` 供人工复核。

## 依赖

纯 Python 标准库即可运行；PDF 解析按优先级使用 PyMuPDF（`pymupdf`/`fitz`）→ `pdftotext -layout`。TXT/DOCX/HTML 或 `case.json` 内嵌正文无需第三方依赖。

## 输入 / 输出

- 输入：`/input/`（`case.json`、`task.md`、PDF/TXT/DOCX/HTML 或内嵌正文）
- 输出：`/app/output/`
  - `notes.md` 论文卡片 + 章节对齐表 + 分节笔记 + 证据表
  - `knowledge.jsonl` 一行一条知识点
  - `extraction_index.json` 切分与页映射
  - `result.json` 17 字段结构化结果（`evidence` 带 `id/claim/quote/locator/kind/verified`；`missing_information` 列必填字段缺口）

## 调用步骤

```bash
python3 scripts/notes.py extract     # 解析+切章
python3 scripts/notes.py show        # 看章节骨架
# 分批写 work/part_1.json、part_2.json…（paper_card + section_notes + knowledge_points）
python3 scripts/notes.py check       # 逐字校验 quote/锚点/覆盖率/六字段
# 只改 quote_ok=false / anchor_state=not_found 的条目
python3 scripts/notes.py finalize    # 无条件组装最终产物
python3 scripts/notes.py query -- reading order   # 检索知识点（可复用性入口）
python3 scripts/notes.py selftest    # 端到端 + 空输入负例回归（不触碰 /input）
```

> 复用提示：`knowledge.jsonl` 一行一条知识点，可直接 `grep -i "关键词" output/knowledge.jsonl`，
> 或用 `notes.py query -- 关键词` 做字段化检索；需要并排比较时把两条记录字段对齐即可 diff。

## 限制与失败处理

- `quote` 必须逐字（允许去换行与连字符，不改写/翻译/拼接），否则判 `not_found`。
- 没有页映射就不写页码，绝不估算页码；写了页码但超出实际页范围也判 `not_found`。
- 未报告/未覆盖/无法判断三分类严格分开，不混用。
- 扫描件无文本层：写 degradation 且 `status=failed`，不伪造文字。
- 超长文按章节分批处理，避免一次读整篇耗尽预算。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。

## 终稿证据核验

`finalize` 重新核验当前章节笔记和知识点。带页码的引文必须出现在指定页，带章节的引文还须出现在指定章节。PDF 页码核验依赖本次 `extract` 生成的逐页文本索引。旧工作目录可重跑 `extract` 补齐索引。案例使用数值型 `case_id` 时保留原始类型。
