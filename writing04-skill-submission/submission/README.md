# citation-management

从稿件与文献库出发，完成引用提取（数值 `[N]`、LaTeX `\cite{key}`、著者—出版年、脚注）、确定性去重、按首次出现顺序的编号同步、论断级引用重定位、论断—文献匹配核验与格式转换（GB/T 7714 / 著者-出版年制 / APA），交付可继续编辑的稿件与同步文献表（BibTeX/RIS/CSV 三种导出）。

版本 1.4.0。

## 解决什么问题

基础 Agent 做引用管理的失败模式，本 Skill 用脚本固定：

1. 引用统一插到段末 → `cite.py place` 脚本级重定位：识别「段末整段引用」与「无引用论断句」，按同句优先/关键词最近邻/位置兜底把 `[N]` 落到具体论断句，产出 `citation_placement` 映射（quote + 原文位置 + basis），不确定标 `needs_review` 不硬搬。
2. 只改正文编号、文末列表不同步 → 数值制按首次出现顺序重排正文 `[N]` 与文末列表；LaTeX 按 `\cite{key}` 顺序同步列表；去重合并后正文编号与合并后条目位置同步（1.4.0 修复：合并前序号 ≠ 合并后位置）。
3. 去重误合并 → DOI/题名归一无合并为强判据自动合并并给 basis+evidence；作者+年份+题名前缀（中文题名按前 8 字符）仅候选，不误合并。
4. 字段缺失靠“常见值”补齐/编造 DOI → 缺字段标 `unknown`，DOI 格式校验；`verify` 可选 CrossRef 核验（显式开启、8 秒超时、失败如实降级，不编造核验结果）。
5. 只做格式转换、无来源核验 → 每条引用可回文献库条目，并有论断句 quote 供复核；`verify` 对每条引用做锚句与条目内容词重叠判据，低重叠标 `claim_entry_mismatch` 待复核。
6. 脚本链路过长 → 单脚本多子命令（`prepare / dedup / renumber / place / check / verify / selftest / finalize`），check/verify/selftest 存在问题时退出码 1，便于 Harness 依据 `[exit code]` 探测。

## 边界（重要）

本 Skill **默认不做联网检索与原文全文核验**（离线判据只能检出疑似问题，不能证明匹配）。`WEEKLY_ALLOW_NETWORK=1` 时 `verify` 才会对合法 DOI 做 CrossRef 核验（单条 8 秒超时）。无法判断处标 `pending_human` / `needs_review` / `[CITATION NEEDED]`，不硬搬、不编造。

## 方法

BibTeX/RIS/JSON（含嵌套 `fields` 形态）解析 + 数值 `[N]`/LaTeX `\cite{key}`/著者—出版年（5 种互补形态，跳过图表指引）/`\footnote` 提取 + 按首次出现重排（连续编号压缩为区间 `[1-3]`）+ 论断级引用重定位 + DOI/题名归一去重 + 作者年份题名前缀候选检测 + DOI 格式校验 + 论断—条目内容词重叠核验 + GB/T 7714（含著者-出版年制）/APA 格式转换 + BibTeX/RIS 回导出。单脚本多子命令。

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
  - `result.json` 17 字段结构化结果 + `output_contract` 声明字段回填（未填充字段进 `missing_information`，绝不静默丢弃）

## 调用步骤

```bash
python3 scripts/cite.py prepare     # 解析稿件引用（数值/LaTeX/著者—出版年/脚注）+ 文献库
python3 scripts/cite.py dedup       # DOI/题名确定性合并 + 候选标记
python3 scripts/cite.py renumber    # 按首次出现顺序重排编号与文末列表
python3 scripts/cite.py place       # 论断级重定位（段末整段引用→具体论断句），再按首次出现重排
python3 scripts/cite.py check       # 编号一致 / 无重复 / DOI 格式 / 缺字段标 unknown / 著者—出版年一致性（fail>0 退出码 1）
python3 scripts/cite.py verify      # 论断—条目匹配核验 + 可选 CrossRef DOI 核验（mismatch>0 退出码 1）
python3 scripts/cite.py finalize    # 组装 manuscript.md + bibliography.csv/.bib/.ris + ledger.csv + dedup_report.md + citation_placement.json + result.json
python3 scripts/cite.py selftest    # 负例自测（14 例，漏检退出码 1）
```

端到端自测（临时目录 + 环境变量覆盖 `/input`、`/app/work`、`/app/output`）：

```bash
bash tests/run_tests.sh             # fixtures + 全流程 + 产物断言，全过退出 0
```

## 限制与失败处理

- 默认离线；缺字段标 `unknown`，不编造。
- 文献库缺失/无法解析：写 degradation 且 `status=failed`。
- 作者+年份+题名前缀相同的条目不自动合并，写入 `pending_human` 待人工确认。
- 重定位无目标/多句一引/引用多于论断句：标 `needs_review` 保持原位。
- check/verify/selftest 发现问题时退出码 1；prepare/dedup/renumber/place/finalize 始终退出 0 并保证 result.json 可写。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。

## 版本与来源

见 `CHANGELOG.md`。仓库地址见 `GITHUB_URL.txt`。
