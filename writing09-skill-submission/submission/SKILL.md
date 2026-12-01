---
name: methods-experiments-writing
description: 把散落的实验材料（配置/日志/代码/CSV/LAMMPS/SLURM/数据说明/依赖）自动抽取成带 file:line 的事实库与有序步骤序列，Agent 写自然正文，脚本自动把正文每个数字/版本/命令/模型名回映射到材料，抓无来源数字/版本(N01/V01)、串条件值(X01/T02)、捏造命令(P02)、捏造 GPU(N02)、占位符(M01)、冲突值(【待作者确认】)，并支持从无标准配置格式的自由文本笔记/散文里抽取参数（学习率设为 2e-5、batch size 取 32、训练 5 个 epoch、learning rate of 2e-5），交付 methods.md + docx + PDF 预览 + 参数表(name/value/unit/object/scope/source/status) + fact_map + 问题清单 + result.json 契约校验；finalize 的 status 由「必填字段是否非空 + 证据校验」共同决定，空字段写入 missing_information 并降级 partial。当任务涉及方法章节、实验章节、复现、参数对齐、实验设置、对照实验、可复现性时使用。触发词：方法章节、实验章节、方法、实验设置、参数、复现、baseline、methods、experiments、reproducibility。
version: 2.7.0
license: MIT
---

# 方法与实验章节写作 Skill

把零散实验材料整理成可复现、可追溯的章节。四个硬约束：

- **写得全**：步骤/设置/参数/数据集/对照/复现限制六类要素都写。
- **写得准**：参数、版本、条件与配置/日志/代码一致，不为顺畅补数值。
- **做得着**：按章节可复做（版本、环境、种子、命令齐全）。
- **说得住**：缺口与不确定显式标出，限制落到具体失效场景。

> **第一步逐条读契约**：读 `/input/case.json` 的 `output_contract`，抠出确切字段名（常见 `methods_section`/`parameter_table`/`source_map`/`open_questions`，但以案例实际为准）与 `resources/result_schema.json` 的 `status` 枚举（`ok`/`partial`/`failed`），再按契约回填，不要自己另造字段名或改状态词表。

核心机制：**脚本自动抽取事实 + 自动回映射校验**，Agent 只写自然正文（无需 [S#] 标记），脚本把正文每个数字映射回材料并抓出无来源/串条件/捏造的值。

## Workflow

从 Skill 根目录调用脚本，或使用 `python3 /skills/weekly-skill/scripts/methods.py <命令>`。先读取案例指定章节、材料表格及实际契约。核对报告中每条 `not_checked_in_draft` 表示该配置有材料出处，但尚未在正文建立对应；确认任务要求的项目都已覆盖。若任务指定保留表格，逐行对照原表的列名、值、单位和次序，并在正文标出来源。缺项按材料说明原因。


1. `python3 scripts/methods.py extract` — 发现 `/input` 材料，用 `pdftotext` 读取真实 PDF 文本层（无文本层则明确降级，不按文件名猜内容），抽取事实到 `work/facts.json` + `facts.md` + **`work/brief.md`**（六段式写作 brief、冲突/缺口清单），并生成冲突 C# 与六类要素缺口 G#。
2. Agent 读 `work/brief.md` + `work/facts.md` + `task.md` + `case.json`，按 brief 的六段结构用自然学术语言写 `work/draft.md`（无需 `[S#]` 标记；正文每个数字/命令/模型名都要来自材料）。六段必须各自成节：数据与划分、方法与步骤、设置与参数、对照与评价、复现清单、限制与待确认；不得只写一段摘要。
3. `python3 scripts/methods.py build` — 回映射校验：把正文数值与版本映射回事实库，并逐字（空白规范化后）核对完整命令，产出 `work/review.md` + `fact_map.json` + `check_report.json`（N01/V01/C1/X01/T02/M01/N02/P02），并在 `result.verification.checks` 写入逐项 checked/passed/failed 台账。
4. 只改 `review.md` 里的 fail 项（N01/V01/X01/P02/N02），重跑 `build`（最多两轮；剩余问题标 partial）。
5. `python3 scripts/methods.py finalize` — 重新校验磁盘上的终稿，然后组装 `config-check.json`、`hyperparameters.json`、`methods.md`/`methods.docx`/`methods_preview.pdf`/参数表/`fact_map.json`/`questions.md`/`review.md`，判定必填字段是否非空，写 `result.json`（含 `missing_information` + `contract_validation` + 完整 `verification.checks`）。

**步骤 2 是核心**：正文写正常学术语言，脚本自动回映射，不需要任何特殊标记。材料只有自由文本笔记（`.md`/`.txt` 散文）时，`extract` 也识别「参数名 + 数值」（学习率设为 2e-5、batch size 取 32、learning rate of 2e-5）与「数值 + 计数名词」（训练 5 个 epoch、5 epochs），经 `_canon_key` 归并（lr/learning_rate、batch/batch_size、轮数/epochs）后抽成 `parameters` 事实，`build` 不再误报 N01；80%↔0.8 百分数量纲兼容成立。

若时间紧、草稿尚未写成，可在 `extract` 后先执行 `finalize`。只要抽取到事实，就会交付带事实编号的材料摘录稿，状态保持 `partial`；后面写入 `work/draft.md` 后再次执行 `finalize` 可交付终稿。输入解析失败也会阻止 `ok`。正文显式物理单位须在同一个来源数值上得到支持，条件冲突的候选不会计为核实。

`build` 和 `finalize` 会核对任务明示的重复次数、种子、数据集版本、命令与环境，区分正文遗漏和材料缺口。这个自动检查覆盖可识别的指令，其他动作、格式及非数值事实仍须逐条对照原任务。只在案例契约声明 `reproducibility_checklist` 时填写该字段，值来自实际材料并附出处。

日志中的显式阶段（如 `val_accuracy`、`test_accuracy`）随指标保留。终稿中明确命名的指标必须匹配同一种指标，参考材料中同值的 dropout 或 loss 无法为 accuracy 提供依据。

## Validation

`build`/`finalize` 真实执行的检查（对应脚本里真有的校验，非泛泛清单）：

1. **N01 无来源数值 / V01 无来源版本**：正文每个数字必须命中至少一条事实（数值等价 + 百分数量纲兼容）；版本号另做精确值回映射，不能因从数字扫描中排除而逃过溯源。
2. **C1 冲突值**：数值命中同一语义类别/键及兼容作用域下的多个不同取值 → 标冲突，正文使用需【待作者确认】并记入 `questions.md`；general 日志/CLI 可与 train 配置比较，但 train 与 test 不相互合并。
3. **X01 串条件 / T02 条件歧义**：数值的作用域（train/val/test/baseline）须与正文声称一致；支持前置和后置枚举逐项绑定，同数值多作用域且未指明 → T02。
4. **P02 捏造命令 / N02 捏造 GPU**：正文完整命令必须逐字来自材料（仅空白规范化）；GPU 名必须在材料 hardware 事实里。
5. **M01 占位符**：`待定/TBD/XX/未报告` 等占位符被标记，要求改明确值或显式保留。
6. **必填字段非空**：`finalize` 对 `output_contract` 每个必填字段（`methods_section`/`parameter_table`/`source_map` 等）检查非空；空字段写入 `missing_information`（含原因：材料缺失/解析失败/未回填）并降级 `partial`。
7. **contract_validation**：写盘后重读 `result.json`，逐字段校验契约字段存在且非 null；`status` 枚举保持 `ok`/`partial`/`failed` 与 `result_schema.json` 一致。
8. **verification.checks**：逐项写入 `V-SRC-NUM`（正文数值溯源）、`V-SRC-VER`（版本号）、`V-SRC-CMD`（完整命令）、`V-COVERAGE`（六类要素）、`V-PARAM`（参数表名称/取值/来源）、`V-CONTRACT`（必填字段）、`V-ARTIFACT`（核心交付文件）、`V-DOCUMENT`（正文落盘）、`V-UNRESOLVED`（冲突/缺口进入待确认清单）、`V-STATUS`（未在未决项存在时假报 ok）的 checked/passed/failed，不能留空数组。

**status 判定（由字段值算出，不由乐观决定）**：

- `ok`：有事实 + 有正文 + fail==0（无 N01/V01/X01/P02/N02）+ 必填字段全部非空 + 无未决冲突/缺口/warn。
- `partial`：有正文或事实，但存在 fail、未决冲突/缺口/warn，或必填字段为空（记入 `missing_information`）；未决项同时进入 `pending_human`。
- `failed`：无正文且无事实（没解析/没答案）。

> 若 `output_contract` 显式声明 `status`/`run_status` 枚举（如 `["success","error"]`），`finalize` 把规范状态按同义档位映射后写入 `run_status`；顶层 `status` 仍遵循 `result_schema.json` 的规范词表以保证 schema 合法。

## Failure modes

| 症状 | 动作 |
|---|---|
| 输入无材料 / 解析失败 → 0 事实、无正文 | `finalize` 返回 `failed` + `pending_human` + `degradations`，不编造数据。 |
| 材料只有自由文本笔记（无 yaml/log） | `extract` 走散文参数抽取（学习率设为 2e-5、batch size 取 32、was set to、took），仍产出 `parameters` 事实。 |
| PDF 无文本层 / pdftotext 不可用 | 记录 `degradations` 和解析缺口；需 OCR 或人工阅读，不把 PDF 文件名当事实。 |
| 正文数值无来源 → N01 | 改用材料值，或写 `未报告`/`〔待补〕`（会转 M01 标记）。 |
| 参数冲突 → C1 | 正文标注【待作者确认】+ 记入 `questions.md`；取值优先级 log > 命令行 > 配置 > 代码默认 > 笔记。 |
| 串条件 / 条件歧义 → X01 / T02 | 在同一句写清 train/val/test/baseline，或补材料来源。 |
| 必填字段缺失（如参数表空、正文空、来源映射空） | 写 `missing_information`（字段 + 原因）+ `status=partial`，空字段不静默丢弃。 |
| 缺 pandoc/python-docx/libreoffice | 跳过 `methods.docx`/`methods_preview.pdf` 并在 `degradations` 如实声明，`methods.md`/`result.json` 仍产出。 |
| GBK 乱码材料 | `_common.read_text` 自动按 gb18030 回退解码；仍失败则写 `degradations`。 |

## 预算

- **900 秒** / **64 次模型请求** / **单次 16384 token**（含 reasoning）。
- 资源上限：≤50 个 UTF-8 文件、单文件 ≤500KB、总 ≤2MB、无符号链接；脚本纯 Python 标准库，无硬依赖。
- 节省请求：`extract/build/finalize` 三个脚本调用即出完整闭环；正文只需写一次 `draft.md`，最多两轮 `build` 修正。

## 运行契约（Harbor）

- 输入 `/input`：配置 `.yaml/.json/.toml/.ini`、日志 `.log`、代码 `.py`、`LAMMPS in.*`、`SLURM .slurm`、数据表 `.csv/.tsv`、数据说明/笔记 `.md/.txt`（含 GBK 编码）、真实 `.pdf` 文本层、`requirements.txt`、`case.json`、`task.md`。
- 工作 `/app/work`：`facts.json`（事实库）、`facts.md`（Agent 阅读）、`brief.md`（六段式写作 brief + 冲突/缺口）、`draft.md`（Agent 写稿）、`review.md`、`fact_map.json`、`check_report.json`、`state.json`。
- 输出 `/app/output`：`methods.md`、`methods.docx`、`methods_preview.pdf`、`param_table.csv/.md`、`fact_map.json`、`questions.md`、`review.md`、`check_report.json`、`result.json`（`case_id` + `output_contract` 回填 + `missing_information` + `contract_validation`）。

## 写作规则

1. **不补数值**：材料里没有的值不写；确实需要就写 `未报告` 或 `〔待补〕`，脚本会以 M01 标记。
2. **数值与条件绑定**：每个样本量/指标/种子/参数在同一句里写清其划分、分组或阶段（val vs test、baseline vs proposed、stage1 vs stage2）。
3. **冲突不任选一边**：优先采用 log > 命令行 > 配置 > 代码默认 > 笔记，但正文使用冲突值时需【待作者确认】并说明分歧。
4. **基线可比**：写清基线版本、是否同预算/同数据/同指标；不可比就标注，不写“优于基线”。
5. **复现清单**：命令从日志/脚本逐字复制到代码块；训练种子与数据划分种子分开写。
6. **限制落地**：限制指向具体失效场景（单种子、单一数据集版本、截断长度、未调基线、单 GPU 型号），不用“可能不泛化”套话。
7. **语言/风格**：正文用目标语言（脚本从 task 检测 zh/en），标识符/文件名/模型名/数值保留原拼写；过去时。

## 文件清单

- `scripts/methods.py` 单脚本多子命令（extract/build/finalize/selftest）
- `scripts/_common.py` 路径、17 字段骨架、输入发现、编码读取（gb18030）等共享工具
- `resources/elements.json` 六类要素说明（兼容旧版）
- `resources/ledger_schemas.md` 台账 schema（兼容旧版）
- `resources/result_schema.json` result.json 字段说明（含 `missing_information`）
- `examples/example_result.json` 最小示意输出（标注为示例）
