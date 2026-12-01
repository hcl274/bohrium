# citation-management

从稿件与文献库出发，完成引用提取（数值 `[N]`、LaTeX `\cite{key}`、著者—出版年、脚注）、确定性去重、按首次出现顺序的编号同步、论断级引用重定位、论断—文献匹配核验与格式转换（GB/T 7714 / 著者-出版年制 / APA），交付可继续编辑的稿件与同步文献表（BibTeX/RIS/CSV 三种导出）。

版本 1.4.3。

## 解决什么问题

基础 Agent 做引用管理的失败模式，本 Skill 用脚本固定：

1. 引用统一插到段末 → `cite.py place` 脚本级重定位：识别「段末整段引用」与「无引用论断句」，按同句优先/关键词最近邻/位置兜底把 `[N]` 落到具体论断句，产出 `citation_placement` 映射（quote + 原文位置 + basis），不确定标 `needs_review` 不硬搬。
2. 只改正文编号、文末列表不同步 → 数值制按首次出现顺序重排正文 `[N]` 与文末列表；LaTeX 按 `\cite{key}` 顺序同步列表；去重合并后正文编号与合并后条目位置同步（1.4.0 修复：合并前序号 ≠ 合并后位置）。
3. 去重误合并 → DOI/题名归一无合并为强判据自动合并并给 basis+evidence；作者+年份+题名前缀（中文题名按前 8 字符）仅候选，不误合并；**已被强判据合并的条目对不再重复列为候选/写入 `pending_human`（1.4.3）**，`dedup_report.md` 每组写明合并判据。
4. 字段缺失靠“常见值”补齐/编造 DOI → 缺字段标 `unknown`，DOI 格式校验；`verify` 可选 CrossRef 核验（显式开启、8 秒超时、失败如实降级，不编造核验结果）。
5. 只做格式转换、无来源核验 → 每条引用可回文献库条目，并有论断句 quote 供复核；`verify` 分级离线判据（1.4.2）：内容词重叠为主，零重叠时作者姓氏+年份辅判据、题名-only 短条目放宽到整段上下文，仅年份+出处等元数据的条目跳过不判，仍零重叠才标 `claim_entry_mismatch` 待复核。
6. 脚本链路过长 → 单脚本多子命令（`prepare / dedup / renumber / place / check / verify / selftest / finalize`），check/verify/selftest 存在问题时退出码 1，便于 Harness 依据 `[exit code]` 探测。
7. 文献库有条目但正文从未引用 → **不删除、不计硬失败**：条目保留并移至文末列表末尾（在被引条目之后），在 `verification.uncited_entries`/`uncited_entry_keys`、`coverage.uncited`、check warnings、`ledger.csv` 与 `pending_human` 中如实报告，由人工决定补引或删除（见下文专节）。

## 边界（重要）

本 Skill **默认不做联网检索与原文全文核验**（离线判据只能检出疑似问题，不能证明匹配）。`WEEKLY_ALLOW_NETWORK=1` 时 `verify` 才会对合法 DOI 做 CrossRef 核验（单条 8 秒超时）。无法判断处标 `pending_human` / `needs_review` / `[CITATION NEEDED]`，不硬搬、不编造。

## 未引用条目（uncited entries）的处理（自 1.4.2 明确文档化）

文献库中**从未被正文引用**的条目（例如真实测试中注入的 Gehring2017 / Hochreiter2001 / Kingma2015）：

- **保留、不删除**：未引用条目不是稿件缺陷，删除会丢信息；条目按 `renumber` 规则移至文末列表末尾（在被引条目之后，保持原相对顺序），`ledger.csv` 中以 note「未被正文引用，保留并移至文末列表末尾（不删除，不计硬失败）」标注；
- **如实报告**：`check` 记 `uncited_entries=[keys]` warning（只影响 warn_count，**不影响退出码**），`verification.uncited_entries`（编号）/`uncited_entry_keys`（key）、`coverage.uncited`、finalize 的 summary 与 `pending_human` 均列出；
- **不计硬失败**：check 的 fail 只来自 `citation_without_entry` / `key_without_entry` / `number_gap` / `duplicate_entries`；未引用条目保持“诚实可见但不判错”，由人工决定补引或删除。

## 方法

BibTeX/RIS/JSON（含嵌套 `fields` 形态）解析 + 数值 `[N]`/LaTeX `\cite{key}`/著者—出版年（5 种互补形态，跳过图表指引）/`\footnote` 提取 + 按首次出现重排（连续编号压缩为区间 `[1-3]`）+ 论断级引用重定位 + DOI/题名归一去重 + 作者年份题名前缀候选检测 + DOI 格式校验 + 论断—条目分级匹配核验（内容词重叠/作者姓氏+年份/元数据-only 跳过）+ GB/T 7714（含著者-出版年制）/APA 格式转换 + BibTeX/RIS 回导出。单脚本多子命令。

## 依赖

纯 Python 标准库，无第三方依赖（`.docx` 抽取可选 python-docx，失败降级并标注）。

## 输入 / 输出

- 输入：`/input/`（稿件 `.md/.txt/.tex/.docx`、文献库 `.bib/.ris/.json`、`case.json`、`task.md`；`task.md`/`README` 不作为稿件）
- 输出：`/app/output/`
  - `manuscript.md` 可继续编辑的稿件（编号已同步、段末整段引用已重定位）
  - `bibliography.csv` 条目 + 格式转换结果（按首次出现顺序）
  - `bibliography.bib` / `bibliography.ris` 同步文献库导出（可复用）
  - `ledger.csv` 原编号/原 key → 新编号 → 动作 → 依据
  - `dedup_report.md` 去重与候选合并报告
  - `citation_placement.json` 引用→论断句重定位映射（quote + 位置 + basis + needs_review）
  - `result.json` 17 字段结构化结果 + `output_contract` 声明字段回填真实值（1.4.2：`manuscript`→实际稿件路径、`bibliography_count`→合并后条目数、`citation_analysis`→引用分析计数对象；计算值优先于合同默认值，仍无法计算的字段进 `missing_information`，绝不静默丢弃）

## 调用步骤

```bash
python3 scripts/cite.py prepare     # 解析稿件引用（数值/LaTeX/著者—出版年/脚注）+ 文献库
python3 scripts/cite.py dedup       # DOI/题名确定性合并 + 候选标记
python3 scripts/cite.py renumber    # 按首次出现顺序重排编号与文末列表
python3 scripts/cite.py place       # 论断级重定位（段末整段引用→具体论断句），再按首次出现重排
python3 scripts/cite.py check       # 编号一致 / 无重复 / DOI 格式 / 缺字段标 unknown / 著者—出版年一致性 / 未引用条目 warning（fail>0 退出码 1）
python3 scripts/cite.py verify      # 论断—条目分级匹配核验 + 可选 CrossRef DOI 核验（mismatch>0 退出码 1）
python3 scripts/cite.py finalize    # 组装 manuscript.md + bibliography.csv/.bib/.ris + ledger.csv + dedup_report.md + citation_placement.json + result.json
python3 scripts/cite.py selftest    # 负例自测（18 例，漏检退出码 1）
```

端到端自测（临时目录 + 环境变量覆盖 `/input`、`/app/work`、`/app/output`）：

```bash
bash tests/run_tests.sh             # fixtures + 全流程 + 产物断言，全过退出 0
```

## 限制与失败处理

- 默认离线；缺字段标 `unknown`，不编造。
- 文献库缺失/无法解析：写 degradation 且 `status=failed`。
- 作者+年份+题名前缀相同的条目不自动合并，写入 `pending_human` 待人工确认；已被强判据（DOI/题名归一相同）合并的对不再重复列为候选（1.4.3）。
- 重定位无目标/多句一引/引用多于论断句：标 `needs_review` 保持原位。
- 未引用条目：保留并移至文末列表末尾，warning + `pending_human` 报告，不计硬失败（见上文专节）。
- 论断—条目离线匹配为分级判据（内容词重叠/作者姓氏+年份/元数据-only 跳过），只能检出疑似不匹配，不能证明匹配；mismatch 记 `pending_human` 并退出码 1。
- check/verify/selftest 发现问题时退出码 1；prepare/dedup/renumber/place/finalize 始终退出 0 并保证 result.json 可写。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。

## 版本与来源

见 `CHANGELOG.md`。仓库地址见 `GITHUB_URL.txt`。
