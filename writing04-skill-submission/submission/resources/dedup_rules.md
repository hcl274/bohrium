# 文献去重与条目归并规则

目标：同一文献的中英文题名、预印本与正式版、期刊与会议版本、不同数据库导出合并成一条；不同文献（尤其同名作者的不同文献）不误合并。

## 合并判据

### 强判据（命中即自动合并，脚本 `cite.py dedup` 执行）

1. **DOI 相同**：去前缀 `https://doi.org/`、大小写归一后相等 → `basis=doi`。
2. **题名归一相同且（作者归一相同或年份相同）**：NFKC 归一 + 大小写归一 + 空白折叠 + 引号/破折号统一 + 去尾部句点后相等，且组内任意两两作者归一相同或年份相同 → `basis=title_normalized`（不做括号注记剥离，避免误合并）。**1.5.5**：题名相同但作者与年份均不同的同名不同文献**不**按此判据自动合并，降级为候选。

### 候选判据（不自动合并，写入 `pending_human`）

3. **作者 + 年份 + 题名前 8 词** 三者归一后均匹配 → 候选，需人工确认；在 `dedup_report.md` 列出，`action` 记为候选。
4. **题名归一相同但作者与年份均不同** → `basis=identical_title_conflict`，候选，需人工确认（同名不同文献，如随机搜索与模拟退火两篇同名论文），不自动合并。

> **1.4.3**：已被强判据（DOI 相同 / 题名归一相同且作者或年份一致）合并的条目对**不再重复列为候选**，也不写入 `pending_human`；只有未被强判据决定、仍需人工确认的对才进候选。

## 不合并（保留为独立条目）

- 同名作者的不同文献（题名不同）→ 不得合并。
- 预印本与正式版：题名相同且作者或年份一致但 venue/DOI 不同 → 按题名归一相同自动合并，保留先出现条目、用其余条目的非空字段补齐缺失字段，并在 `merged_from` 记录被合并 key。
- 同名不同文献：题名相同但作者与年份均不同 → 保留两条并标候选（1.5.5）。
- 中英文题名：只有 DOI 相同或题名归一相同（且作者或年份一致）才合并；否则保留两条并标候选。

## 合并记录

每条合并写入 `dedup.json`：`{kept_key, merged_keys[], basis, evidence:[{key,title,doi}]}`；同时更新 `bibliography.json`（合并后条目）与 `ledger.csv`（`action=merge`）。合并后保留 `kept_key` 的元数据，缺失字段从 `merged_keys` 补齐，绝不编造。`dedup_report.md` 每组写明合并判据的中文+英文表述：`DOI 完全相同（identical DOI）` / `题名归一化后完全相同且作者或年份一致（identical normalized title with same authors or year）` / `题名相同但作者与年份均不同（identical title but different authors and year）` / `作者+年份+题名前缀相同（same author + year + title prefix）`（1.4.3、1.5.5）。
