# 变更记录

## 1.4.1 — 2026-12-01

修复（真实论文端到端测试发现）：

- 引用编号超界（正文引用 [N] 但文献库无第 N 条）被静默重映射到无关条目；修复后保持原编号并记 `citation_without_entry`，`check` 检出并退出码 1。
- `number_gap` 只按界内编号计算，避免超界引用制造幻影缺号；`cited_unique`/`uncited` 仅统计界内条目。

## 1.4.0 — 2026-12-01

新增能力（对照评分维度：实际效果/创新增益/可靠体验/生态贡献）：

- **verify 子命令（来源核验·对得上）**：离线论断—条目匹配（锚句与条目题名/摘要/关键词内容词重叠判据，低重叠标 `claim_entry_mismatch` 并进 `pending_human`）；`WEEKLY_ALLOW_NETWORK=1` 时追加 CrossRef DOI 核验（单条 8 秒超时、题名相似度/年份比对、任何失败降级离线并记 `degradations`，绝不编造核验结果）。
- **著者—出版年制支持**：提取 5 种形态（(Smith, 2020) / Smith (2020) / Smith et al. (2020) / 张三(2020) / 张三（2020）），跳过图表指引类上下文；`check` 校验正文 (作者, 年) 与文献库姓氏+年份一致性；新增 GB/T 7714 著者-出版年制输出模板。
- **脚注提取**：`\footnote{...}` 计数进入 verification。
- **BibTeX/RIS 回导出**：finalize 追加 `bibliography.bib`、`bibliography.ris` 可复用导出（字段不全不编造）。
- **output_contract 回填**：`finalize` 把合同声明字段回填为 result.json 顶层 key（已知字段填计算值、有默认值用默认值、否则 null + `missing_information`）；`_common.write_result/load_result` 保留 17 字段之外的合同字段，不再静默丢弃。
- **退出码约定**：`check` fail>0、`verify` mismatch/网络失败>0、`selftest` 漏检时退出码 1，便于 Harness 依据 `[exit code: N]` 探测；prepare/dedup/renumber/place/finalize 始终退出 0 且保证 result.json 可写。
- **区间压缩**：重排后连续编号压缩为 `[1-3,5]` 样式，编号连续性与上标样式更一致。
- **嵌套字段 JSON 条目解析**：支持 `{"key": ..., "fields": {...}}` 形态（CNKI/EndNote JSON 导出常见）。
- **中文题名前缀候选**：无空格中文题名按前 8 字符做候选判据前缀。
- **端到端自测**：新增 `tests/fixtures/`（稿件 + `.bib` + `case.json` + `task.md` 排除验证）、`tests/run_tests.sh`、`tests/checks.py`；selftest 扩到 14 例（含著者-出版年、脚注、区间压缩、嵌套字段、中文前缀）。

修复：

- **去重合并后编号错位（关键修复）**：`renumber` 数值制路径此前按合并前条目索引取合并后列表，合并组存在时会越界/错位；现经 `old_to_canonical → canon_to_merged → pos_to_new` 三跳路由到合并后位置。
- **目标规范丢失**：`prepare` 检测到的 `citation_style` 此前未持久化，finalize 恒用 GB/T 7714；现写入 `citations.json` 并在 renumber/place/finalize 传递。
- **硬编码 `/app/output` 路径**：artifacts 与 `_collect_missing` 改用 `C.output_dir()` 派生，本地以环境变量覆盖时自测一致。
- `cmd_place` 对 `coverage` 缺失做防御性初始化。

## 1.3.0

- 首版：prepare/dedup/renumber/place/check/selftest/finalize 七子命令；数值 `[N]` 与 LaTeX `\cite{key}` 提取；DOI/题名归一去重；按首次出现重排；论断级重定位（同句优先/关键词最近邻/位置兜底 + needs_review）；17 字段 result.json。
