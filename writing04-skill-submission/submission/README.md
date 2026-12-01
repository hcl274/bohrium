# citation-management

从稿件与文献库出发，完成引用提取、确定性去重、按首次出现顺序的编号同步、格式转换与一致性核验，交付可继续编辑的稿件与同步文献表。

## 解决什么问题

基础 Agent 做引用管理的失败模式，本 Skill 用脚本固定：

1. 引用统一插到段末 → `cite.py place` 脚本级重定位：识别「段末整段引用」与「无引用论断句」，按同句优先/关键词最近邻/位置兜底把 `[N]` 落到具体论断句，产出 `citation_placement` 映射（quote + 原文位置 + basis），不确定标 `needs_review` 不硬搬。
2. 只改正文编号、文末列表不同步 → 数值制按首次出现顺序重排正文 `[N]` 与文末列表；LaTeX 按 `\cite{key}` 顺序同步列表。
3. 去重误合并 → DOI 相同，或题名、作者、年份相符且无 DOI 冲突时为强判据自动合并并给 basis+evidence；作者+年份+题名前缀仅候选，不误合并。
4. 字段缺失靠"常见值"补齐/编造 DOI → 缺字段标 `unknown`，DOI 格式校验。
5. 只做格式转换、无来源核验 → 每条引用可回文献库条目，并有论断句 quote 供复核。
6. 脚本链路过长 → 单脚本多子命令（`prepare / dedup / renumber / check / selftest / finalize`）。

## 边界（重要）

本 Skill **不做联网检索与原文全文核验**（离线做不到），只做"引用提取 + 确定性去重 + 编号同步 + 格式转换 + 一致性校验"。"论断-文献匹配"产出可复核的「引用→条目→论断句 quote」，无法判断时标 `pending_human`。

## 方法

BibTeX/RIS/JSON 解析 + 数值 `[N]`/LaTeX `\cite{key}` 引用提取 + 按首次出现重排 + 论断级引用重定位（同句优先/关键词最近邻/位置兜底 + 重定位后再按首次出现重排）+ DOI/题名归一去重 + 作者年份题名前缀候选检测 + DOI 格式校验 + GB/T 7714/APA 格式转换。单脚本多子命令。

## 依赖

纯 Python 标准库，无第三方依赖。

## 输入 / 输出

- 输入：`/input/`（稿件 `.md/.txt/.tex`、文献库 `.bib/.ris/.json`、`case.json`、`task.md`）
- 输出：`/app/output/`
  - `manuscript.md` 可继续编辑的稿件（数值制编号已同步）
  - `bibliography.csv` 条目 + 格式转换结果（按首次出现顺序）
  - `ledger.csv` 原编号/原 key → 新编号 → 动作 → 依据
  - `dedup_report.md` 去重与候选合并报告
  - `citation_placement.json` 引用→论断句重定位映射（quote + 位置 + basis + needs_review）
  - `result.json` 17 字段结构化结果（含 citations/bibliography/citation_placement/dedup_decisions/ledger/missing_information）

## 调用步骤

```bash
python3 scripts/cite.py prepare     # 解析稿件引用（数值/LaTeX）+ 文献库
python3 scripts/cite.py dedup       # DOI 或兼容元数据确定性合并 + 候选标记
python3 scripts/cite.py renumber    # 按首次出现顺序重排编号与文末列表
python3 scripts/cite.py place       # 论断级重定位（段末整段引用→具体论断句），再按首次出现重排
python3 scripts/cite.py check       # 编号一致 / 无重复 / DOI 格式 / 缺字段标 unknown / 重定位不确定项
python3 scripts/cite.py finalize    # 组装 manuscript.md + bibliography.csv + ledger.csv + dedup_report.md + citation_placement.json + result.json
python3 scripts/cite.py selftest    # 负例（含论断级重定位）
```

## 限制与失败处理

- 不做联网检索；缺字段标 `unknown`，不编造。
- 文献库缺失/无法解析：写 degradation 且 `status=failed`。
- 作者+年份+题名前缀相同的条目不自动合并，写入 `pending_human` 待人工确认。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。

## v1.4.0 回归

自建稿件同时包含数字引用和 LaTeX 引用。归并后按压缩位置重排，核对保留键、原始编号和未知引用。带不同 DOI 的同名记录继续保留。重复运行去重与重排不会改动已生成顺序；终稿会核对当前稿件，两种引用都能报告缺项。内置九项自检通过。正式案例得分待平台评测。
