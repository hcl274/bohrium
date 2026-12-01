# 文献去重与条目归并规则

目标：同一文献的中英文题名、预印本与正式版、期刊与会议版本、不同数据库导出合并成一条；不同文献（尤其同名作者的不同文献）不误合并。

## 合并判据

### 强判据（命中即自动合并，脚本 `cite.py dedup` 执行）

1. **DOI 相同**：去前缀 `https://doi.org/`、大小写归一后相等 → `basis=doi`。
2. **题名、作者和年份一致**：归一后相等，作者和年份均有记录，且不存在 DOI 冲突 → `basis=title_authors_year`。同名且证据缺失或冲突的条目保留为候选。

### 候选判据（不自动合并，写入 `pending_human`）

3. **作者 + 年份 + 题名前 8 词** 三者归一后均匹配 → 候选，需人工确认；在 `dedup_report.md` 列出，`action` 记为候选。

## 不合并（保留为独立条目）

- 同名作者的不同文献（题名不同）→ 不得合并。
- 预印本与正式版的 DOI 不同，保留两条并标为候选。
- 中英文题名：只有 DOI 相同或题名、作者、年份相符且无 DOI 冲突才合并；否则保留两条并标候选。

## 合并记录

每条合并写入 `dedup.json`：`{kept_key, merged_keys[], basis, evidence:[{key,title,doi}]}`；同时更新 `bibliography.json`（合并后条目）与 `ledger.csv`（`action=merge`）。合并后保留 `kept_key` 的元数据，缺失字段从 `merged_keys` 补齐，绝不编造。
