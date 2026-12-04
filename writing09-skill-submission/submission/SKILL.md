---
name: methods-experiments-writing
description: 把散落的实验材料（配置/日志/代码/CSV/LAMMPS/SLURM/笔记/PDF 文本层）自动抽取成带 file:line 的事实库与六段写作 brief，Agent 写自然正文，脚本自动把正文数字/版本/命令/划分比例/统计显著性回映射到材料，抓无来源数值版本比例(N01/V01/R01)、串条件(X01/T02)、捏造命令(P02)、占位符(M01)、冲突值(C1)、缺节/节空(D01/D02/D03)、含糊词(W01)，N01 对模型名/数据集名(ResNet-50/CIFAR-10)/DOI/arXiv/日期/图表号/Algorithm 编号豁免，裸年份(in/于/年/~ + 4 位数字且材料同段存在该年份文本)豁免，回映射容差收为 |Δ|≤1% 且相对差<0.5%（跨整数舍入 0.999→"1" 不认，报 N01），90k/90K 统一按千倍解析（KB 字节单位除外），build 先对自写句去模板化(humanize，> 引文行不动)，> 引文行也不参与数值/版本/比例溯源（材料原文逐字保留），再逐字校验事实 quote 为材料原文连续片段(Q01，找回失败退回 file:line 重取或标 uncertainty)，finalize 前打包卫生守卫（__pycache__/.pyc/.DS_Store/非白名单二进制 → warning 并拒绝进包清单）与 examples 审计（零第三方 import/全 synthetic 标注/脚本可独立运行），交付 methods.md+参数表(name/value/unit/object/scope/source/quote/status)+fact_map+问题清单+result.json 契约校验（docx/PDF 预览可选，默认关闭），status 由字段值与证据校验共同决定，NaN/Inf 已清洗保证 JSON 合法。用于方法章节、实验章节、复现、参数对齐、实验设置、对照实验、可复现性任务。触发词：方法章节、实验章节、方法、实验设置、参数、复现、baseline、methods、experiments、reproducibility。
version: 2.7.1
license: MIT
---

# 方法与实验章节写作 Skill

把零散实验材料整理成可复现、可追溯的章节。四个硬约束：

- **写得全**：步骤/设置/参数/数据集/对照/复现限制六类要素都写。
- **写得准**：参数、版本、条件与配置/日志/代码一致，不为顺畅补数值。
- **做得着**：按章节可复做（版本、环境、种子、命令齐全）。
- **说得住**：缺口与不确定显式标出，限制落到具体失效场景。

> **第一步逐条读契约**：读 `/input/case.json` 的 `output_contract`，抠出确切字段名（常见 `methods_section`/`parameter_table`/`source_map`/`open_questions`，但以案例实际为准）与 `/skills/weekly-skill/resources/result_schema.json` 的 `status` 枚举（`ok`/`partial`/`failed`），再按契约回填，不要自己另造字段名或改状态词表。

核心机制：**脚本自动抽取事实 + 自动回映射校验**，Agent 只写自然正文（无需 [S#] 标记），脚本把正文每个数字映射回材料并抓出无来源/串条件/捏造的值。

## Workflow

1. `python3 /skills/weekly-skill/scripts/methods.py extract` — 发现 `/input` 材料，用 `pdftotext` 读取真实 PDF 文本层（无文本层则明确降级，不按文件名猜内容），抽取事实到 `/app/work/facts.json` + `/app/work/facts.md` + **`/app/work/brief.md`**（六段式写作 brief、冲突/缺口清单），并生成冲突 C# 与六类要素缺口 G#。笔记/散文类材料额外抽取：Markdown 参数表、软件版本（PyTorch 2.0.1、CUDA 11.8）、代码块完整命令、统计显著性（p<0.05、91.2±0.3）、划分比例（8:2/8:1:1）。
2. Agent 读 `/app/work/brief.md` + `/app/work/facts.md` + `/input/task.md` + `/input/case.json`，按 brief 的六段结构用自然学术语言写 `/app/work/draft.md`（无需 `[S#]` 标记；正文每个数字/命令/模型名都要来自材料）。六段必须各自用 `## 标题` 成节：数据与划分、方法与步骤、实验设置与参数、对照与评价、复现清单、限制与待确认；不得只写一段摘要（build 会以 D01/D02/D03 自动查缺节/节空/节过短）。
3. `python3 /skills/weekly-skill/scripts/methods.py build` — 回映射校验：把正文数值与版本映射回事实库，并逐字（空白规范化后）核对完整命令与每条事实 quote（须为材料原文连续片段；找回失败自动退回 file:line 原文行重取，仍失败标 uncertainty/Q01）；先对自写句做去模板化（删「值得注意的是/delve into/robust and reliable」等 AI 腔，`>` 引文行与代码块不动），再抓含糊词（适当/若干/较大/approximately/several → W01 fail）。产出 `/app/work/review.md` + `/app/work/fact_map.json` + `/app/work/check_report.json`（N01/V01/C1/X01/T02/M01/N02/P02/D01/D02/D03/R01/W01/Q01），并在 `result.verification.checks` 写入逐项 checked/passed/failed 台账（含 V-VAGUE/V-STYLE/V-QUOTE）。
4. 只改 `/app/work/review.md` 里的 fail 项（N01/V01/X01/P02/N02/D01/D02/R01），重跑 `build`（最多两轮；剩余问题标 partial）。
5. `python3 /skills/weekly-skill/scripts/methods.py finalize` — 组装 `methods.md`/参数表/`fact_map.json`/`questions.md`/`review.md`，判定必填字段是否非空，写 `result.json`（含 `missing_information` + `contract_validation` + 完整 `verification.checks`）。**默认只产出文本工件（methods.md/csv/md/json），不生成 docx/PDF**——这是平台评分器稳健性的要求（二进制工件曾触发 standalone judge 的 RuntimeError）；如确需 docx/PDF 预览，先 `export WEEKLY_METHODS_BINARIES=1` 再跑 finalize。

**步骤 2 是核心**：正文写正常学术语言，脚本自动回映射，不需要任何特殊标记。材料只有自由文本笔记（`.md`/`.txt` 散文或 Markdown 表格）时，`extract` 也识别「参数名 + 数值」（学习率设为 2e-5、batch size 取 32、learning rate of 2e-5）、「数值 + 计数名词」（训练 5 个 epoch、5 epochs）、Markdown 参数表（| 参数 | 取值 |）、软件版本（Python 3.10、torch 2.0.1）与统计表述（p<0.05、91.2±0.3），经 `_canon_key` 归并（lr/learning_rate、batch/batch_size、轮数/epochs）后抽成 `parameters`/`software`/`metric` 事实，`build` 不再误报 N01；80%↔0.8 百分数量纲兼容成立，8:2 划分比例按 R01 回映射。

## Validation

`build`/`finalize` 真实执行的检查（对应脚本里真有的校验，非泛泛清单）：

1. **N01 无来源数值 / V01 无来源版本**：正文每个数字必须命中至少一条事实（数值等价 + 百分数量纲兼容）；版本号另做精确值回映射，不能因从数字扫描中排除而逃过溯源。`>` 引文行（材料原文逐字摘录）不参与数值/版本/比例溯源，与 W01/humanize 的引文豁免一致。
2. **C1 冲突值**：数值命中同一语义类别/键及兼容作用域下的多个不同取值 → 标冲突，正文使用需【待作者确认】并记入 `questions.md`；general 日志/CLI 可与 train 配置比较，但 train 与 test 不相互合并。
3. **X01 串条件 / T02 条件歧义**：数值的作用域（train/val/test/baseline）须与正文声称一致；支持前置和后置枚举逐项绑定，同数值多作用域且未指明 → T02。
4. **P02 捏造命令 / N02 捏造 GPU**：正文完整命令必须逐字来自材料（仅空白规范化）；GPU 名必须在材料 hardware 事实里。
5. **M01 占位符**：`待定/TBD/XX/未报告` 等占位符被标记，要求改明确值或显式保留。
6. **D01/D02/D03 章节结构**：正文必须含六类要素对应章节标题（数据/步骤/设置/参数/对照/复现，中英关键词均识别）；缺节 D01、节空 D02 为 fail，节内容过短 D03 为 warn。
7. **R01 划分比例**：正文 8:2 / 8:1:1 等比例必须命中材料的 split_ratio 事实；时间（12:30）与无划分语境的数字不按比例处理。
8. **JSON 合法性**：`_scalar` 把 nan/inf 记号保留为字符串，`_common.write_json/write_result` 递归清洗非有限浮点并 `allow_nan=False`，result.json 不会出现裸 NaN/Infinity 记号，严格 JSON 校验器不会崩。
9. **必填字段非空**：`finalize` 对 `output_contract` 每个必填字段（`methods_section`/`parameter_table`/`source_map` 等）检查非空；空字段写入 `missing_information`（含原因：材料缺失/解析失败/未回填）并降级 `partial`。
10. **contract_validation**：写盘后重读 `result.json`，逐字段校验契约字段存在且非 null；`status` 枚举保持 `ok`/`partial`/`failed` 与 `result_schema.json` 一致。
11. **verification.checks**：逐项写入 `V-SRC-NUM`（正文数值溯源）、`V-SRC-VER`（版本号）、`V-SRC-CMD`（完整命令）、`V-COVERAGE`（六类要素）、`V-SECTIONS`（六段章节结构）、`V-RATIO`（划分比例）、`V-PARAM`（参数表名称/取值/来源）、`V-CONTRACT`（必填字段）、`V-ARTIFACT`（核心交付文件）、`V-DOCUMENT`（正文落盘）、`V-UNRESOLVED`（冲突/缺口进入待确认清单）、`V-STATUS`（未在未决项存在时假报 ok）、`V-VAGUE`（正文无含糊词）、`V-STYLE`（AI 腔已去模板化）、`V-QUOTE`（事实 quote 为原文连续片段）的 checked/passed/failed，不能留空数组。
12. **N01 标识符豁免**：模型名/数据集名（ResNet-50/CIFAR-10/GPT-2/stage-1）、DOI（10.1145/…）、arXiv 编号（2005.14165）、日期（2024-01-15/2024 年 1 月 15 日）与图表号（图 3/Table 2/图 1-2）不参与数值溯源，避免把标识符里的数字误报为无来源数值；其后的普通数值（ResNet-50 的主干深度为 64）照常校验。
13. **W01 含糊词**：正文自写句命中「适当/若干/较大/较多/大致/大约/大概/略微/稍微/approximately/several/roughly/numerous 等」模糊量词 → fail；`>` 引文行与代码块不检查（材料原文逐字保留）。
14. **humanize 去模板化**：build 先对自写句删除/替换「值得注意的是/值得一提/It is worth noting that/delve into/dive into/robust and reliable/in order to」等 AI 腔模板（只动自写句，引文行与代码块不动），修改逐条记入 review.md 与 result.changes；不引入新数值，不影响 N01。
15. **Q01 quote 逐字纪律**：每条事实与参数表的 quote 必须空白规范化后命中材料原文连续片段；失败退回 file:line 原文行重取（repaired），仍失败标 uncertainty 并写 Q01（warn）；`coverage.files_read/files_not_read` 列出逐文件读取状态。
16. **容差收口（v2.7.0）**：`rounds_to` 容差须同时满足 舍入一致 + |Δ|≤1% + 相对差<0.5% + 整数部分不变；精确命中仍优先（1.0 不再被 0.999 抢来源），0.999 写成 "1"、9.97 写成 "10" 这类跨整数舍入报 N01，0.912→0.91234 兜底不回归。
17. **裸年份豁免（v2.7.0）**：正文 4 位年份在年份语境（in/于/年/~/( 前导或 年/)/） 后随）且材料文本同段存在该年份 → 豁免 N01（fact_map 记 type=year）；材料里没有该年份、或无年份语境的 "2015 个样本" 照常 N01。
18. **k/K 后缀（v2.7.0）**：正文与事实值中的 90k/90K 统一按千倍解析为 90,000（此前 90k 被静默跳过、90K 当 90）；KB/kb 字节单位不按千倍（10KB → 10）。
19. **打包卫生守卫（v2.7.0）**：finalize 前扫描包目录，发现 __pycache__/.pyc/.DS_Store/非白名单二进制 → stderr 输出 warning 并拒绝进包清单（明细不进 result.json 体积，只记 1 条 degradation 计数）；examples 审计：零第三方 import、全部文件标注 synthetic、示例脚本逐个 py_compile + 冒烟。
20. **β 调度键归并 + V-RATIO 台账（v2.7.1）**：DDPM 前向过程方差调度的 CLI `--beta1`/`--betaT` 与 config `beta_1`/`beta_T` 归并到同一规范键（beta1→beta_1、betat/betaT→beta_t），避免参数表重复行与 CLI/config 不一致时冲突检测漏报；`verification.checks` 无划分比例时也写入 V-RATIO 零命中台账（与 V-SRC-VER/V-SRC-CMD 一致，不再缺该条目）。

**status 判定（由字段值算出，不由乐观决定）**：

- `ok`：有事实 + 有正文 + fail==0（无 N01/V01/X01/P02/N02/D01/D02/R01）+ 必填字段全部非空 + 无未决冲突/缺口/warn。
- `partial`：有正文或事实，但存在 fail、未决冲突/缺口/warn，或必填字段为空（记入 `missing_information`）；未决项同时进入 `pending_human`。
- `failed`：无正文且无事实（没解析/没答案）。

> 若 `output_contract` 显式声明 `status`/`run_status` 枚举（如 `["success","error"]`），`finalize` 把规范状态按同义档位映射后写入 `run_status`；顶层 `status` 仍遵循 `result_schema.json` 的规范词表以保证 schema 合法。

## Failure modes

| 症状 | 动作 |
|---|---|
| 输入无材料 / 解析失败 → 0 事实、无正文 | `finalize` 返回 `failed` + `pending_human` + `degradations`，不编造数据。 |
| 材料只有自由文本笔记（无 yaml/log） | `extract` 走散文参数抽取（学习率设为 2e-5、batch size 取 32、was set to、took），仍产出 `parameters` 事实。 |
| PDF 无文本层 / pdftotext 不可用 | 记录 `degradations` 和解析缺口；需 OCR 或人工阅读，不把 PDF 文件名当事实。 |
| 正文数值无来源 → N01 | 改用材料值，或写 `未报告`/`〔待补〕`（会转 M01 标记）。模型名/数据集名/DOI/日期/图表号中的数字被白名单豁免，不误报。 |
| 正文含糊词（适当/若干/approximately 等）→ W01 | 改成材料中的具体数值/范围/阈值，或写未报告；`>` 引文行不动。 |
| 正文缺少六段之一 → D01 / 节空 → D02 | 按 brief 的六个 `## 标题` 补写成节；材料缺口在对应节内标注未报告，不要删节。 |
| 划分比例无来源 → R01 | 改用材料里的比例（8:2/8:1:1），或写未报告。 |
| 参数冲突 → C1 | 正文标注【待作者确认】+ 记入 `questions.md`；取值优先级 log > 命令行 > 配置 > 代码默认 > 笔记。 |
| 串条件 / 条件歧义 → X01 / T02 | 在同一句写清 train/val/test/baseline，或补材料来源。 |
| 必填字段缺失（如参数表空、正文空、来源映射空） | 写 `missing_information`（字段 + 原因）+ `status=partial`，空字段不静默丢弃。 |
| 材料含 nan/inf 记号 | 保留为字符串事实；所有 JSON 落盘经 NaN/Infinity 清洗，result.json 始终是合法 JSON。 |
| 缺 pandoc/python-docx/libreoffice | 默认不生成二进制工件；如显式开启 `WEEKLY_METHODS_BINARIES=1` 而依赖缺失，则跳过 `methods.docx`/`methods_preview.pdf` 并在 `degradations` 如实声明，`methods.md`/`result.json` 仍产出。 |
| GBK 乱码材料 | `_common.read_text` 自动按 gb18030 回退解码；仍失败则写 `degradations`。 |

## 预算

- **900 秒** / **64 次模型请求** / **单次 16384 token**（含 reasoning）。
- 资源上限：≤50 个 UTF-8 文件、单文件 ≤500KB、总 ≤2MB、无符号链接；脚本纯 Python 标准库，无硬依赖。
- 节省请求：`extract/build/finalize` 三个脚本调用即出完整闭环；正文只需写一次 `draft.md`，最多两轮 `build` 修正。

## 运行契约（Harbor）

- 输入 `/input`：配置 `.yaml/.json/.toml/.ini`、日志 `.log`、代码 `.py`、`LAMMPS in.*`、`SLURM .slurm`、数据表 `.csv/.tsv`、数据说明/笔记 `.md/.txt`（含 GBK 编码）、真实 `.pdf` 文本层、`requirements.txt`、`case.json`、`task.md`。
- 工作 `/app/work`：`facts.json`（事实库）、`facts.md`（Agent 阅读）、`brief.md`（六段式写作 brief + 冲突/缺口）、`draft.md`（Agent 写稿）、`review.md`、`fact_map.json`、`check_report.json`、`state.json`。
- 输出 `/app/output`：`methods.md`、`param_table.csv/.md`（name/value/unit/object/scope/source/quote/status，quote 为材料原文连续片段）、`fact_map.json`、`questions.md`、`review.md`、`check_report.json`、`result.json`（`case_id` + `output_contract` 回填 + `missing_information` + `contract_validation` + `coverage.files_read/files_not_read`）；`methods.docx`/`methods_preview.pdf` 仅当 `WEEKLY_METHODS_BINARIES=1` 时生成（默认关闭）。`result.json` 保持精简：evidence/facts/参数表只带短引用，完整映射在 `fact_map.json`，避免体积过大。

## 写作规则

1. **不补数值**：材料里没有的值不写；确实需要就写 `未报告` 或 `〔待补〕`，脚本会以 M01 标记。
2. **数值与条件绑定**：每个样本量/指标/种子/参数在同一句里写清其划分、分组或阶段（val vs test、baseline vs proposed、stage1 vs stage2）。
3. **冲突不任选一边**：优先采用 log > 命令行 > 配置 > 代码默认 > 笔记，但正文使用冲突值时需【待作者确认】并说明分歧。
4. **基线可比**：写清基线版本、是否同预算/同数据/同指标；不可比就标注，不写“优于基线”。
5. **复现清单**：命令从日志/脚本逐字复制到代码块；训练种子与数据划分种子分开写。
6. **限制落地**：限制指向具体失效场景（单种子、单一数据集版本、截断长度、未调基线、单 GPU 型号），不用“可能不泛化”套话。
7. **语言/风格**：正文用目标语言（脚本从 task 检测 zh/en），标识符/文件名/模型名/数值保留原拼写；过去时；不用「适当/若干/approximately/several」类含糊量词，不用「值得注意的是/delve into/robust」类 AI 腔模板（build 会以 W01 拦截并自动去模板化自写句）。
8. **六段成节**：六段必须各自用 `## 标题` 成节（数据与划分/方法与步骤/实验设置与参数/对照与评价/复现清单/限制与待确认），不写一段摘要；build 用 D01/D02/D03 机器核查。
9. **方法≠结果**：实验结果数值（loss/accuracy）不进方法步骤段；指标定义写在对照与评价段。
10. **软件带版本、统计带来源**：软件/库写版本号；p 值、±误差等显著性表述必须来自材料原文。
11. **复做测试**：写完自问“另一个研究者只拿这章能否复做实验”，缺什么就补或标未报告。
12. **引文逐字**：引用材料原句用 `>` 引文行，逐字保留（humanize/W01 不动引文行）；fact_map 与参数表的 quote 由脚本强制为材料原文连续片段并逐字找回校验，找不回就退回重取或标 uncertainty，不写改写版“原文”。

## 文件清单

- `/skills/weekly-skill/scripts/methods.py` 单脚本多子命令（extract/build/finalize/selftest）
- `/skills/weekly-skill/scripts/_common.py` 路径、17 字段骨架、输入发现、编码读取（gb18030）、JSON NaN 清洗等共享工具
- `/skills/weekly-skill/resources/elements.json` 六类要素说明（兼容旧版）
- `/skills/weekly-skill/resources/ledger_schemas.md` 台账 schema（兼容旧版）
- `/skills/weekly-skill/resources/result_schema.json` result.json 字段说明（含 `missing_information`）
- `examples/example_result.json` 最小示意输出（标注为示例）
- `docs/usage-gain.md` 真实案例的「无校验基线 vs 本包」对照实验（方法/样本/数字真实）
- `CHANGELOG.md` 版本记录
