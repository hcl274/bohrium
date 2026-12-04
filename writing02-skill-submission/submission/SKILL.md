---
name: academic-language-polish
description: 对学术文本（纯文本/Markdown/LaTeX 片段/章节稿）做逐句最小编辑润色，在保持原意、限定强度、数据、单位、引用编号、公式与图表指向不变的前提下修正语法/搭配/标点/语域，交付改后全文（polished.md）、逐处修改记录（changes.csv）与原文-改文对照（before_after.md）。当任务涉及学术润色、语言润色、语法修正、术语统一、学术语气、中英文表达时使用。触发词：润色、校对、polish、proofread、语法、术语统一、学术语言。不适用：纯内容问答、术语解释、翻译请求（无润色要求时）不应改写原文。
version: 1.5.1
license: MIT
---

# 学术语言润色 Skill

逐条读 `output_contract`（在 `case.json` 的 `output_contract`/`output_schema`/`contract`、`resources/result_schema.json`、`examples/example_result.json` 里找），抠出确切字段名与 JSON key 再回填：`result.json` 的 17 个顶层 key（`case_id/status/summary/artifacts/primary_result/evidence/sources/coverage/verification/uncertainty/pending_human/errors/degradations/changes/runtime/output_contract/missing_information`），以及 `primary_result.edits[]` 五要素、`protected_spans[]`、`term_table[]`、`evidence[]`。`status` 由实际字段值算出：全段润色 + 校验 fail=0 + 必填字段齐全才 `ok`，缺必填字段就进 `missing_information` 并降级。

四个硬约束：

- **改得对**：语法/句法/搭配/标点/用词错误真的改掉，不靠换说法掩盖。
- **说得像**：符合目标文体与语域，术语全篇统一，仍是同行写的学术文本。
- **没改坏**：原意、限定强度、否定范围、数据、单位、引用编号、公式、图表指向、专名逐字不变；不偷偷加强或削弱结论。
- **讲得清**：每处修改有 原文/改文/类型/理由，第三方能判断“该不该改”。

## 运行契约（Harbor）

- 输入 `/input`：原稿（`.md/.txt/.tex` 或 `case.json` 内嵌正文；**`task.md`/`README` 不是原稿，脚本已排除**）、`case.json`（可能带术语表、风格约束、`output_contract`）、`task.md`。
- 工作 `/app/work`：`segments.json`、`protected.json`、`polished.json`、`changes.json`、`verification.json`。
- 输出 `/app/output`（实际目录取 `WEEKLY_OUTPUT_DIR`，未设置时默认 `/app/output`；`result.json` 的 `artifacts[].path` 与实际输出目录一致）：`polished.md`、`changes.csv`（真实修改在前、未改句 no-change 覆盖度行附后）、`before_after.md`（任务要求双语时必须有 `bilingual.md`；脚本在缺失时按段落自动生成原文/改文并列兜底稿）、`result.json`（17 字段 + `output_contract` 原样回填 + `case_id` + `missing_information`）。
- `case_id` 与输入一致：取 `case.json` 里的 id，取不到时回退输入目录名（`input:<目录名>`），最后才 `unknown`。
- 目标文体（语域）：从 `case.json`/`task.md` 与稿件正文识别期刊论文/学位论文/基金申请书/审稿回复/英文摘要；期刊论文的结构性信号（作者/venue/章节标题/引用编号）压过标题里的 "abstract" 一词；未明说时按默认中性学术语域处理并写入 `uncertainty`。

## Workflow

1. **读契约与输入**：读 `case.json`/`task.md` 里的 `output_contract` 与风格/术语约束，确定必填字段与目标语域；用 `_find_source` 发现原稿（排除 `task.md`/`README`，优先 `manuscript/draft/paper/article/fulltext/...` 命名的 `.md/.txt/.tex`，回退到 `case.json` 内嵌正文）。
2. **切段/切句 + 保护 span**：`python3 /skills/weekly-skill/scripts/polish.py prepare`。按段切分、按句切分，识别保护性 span（数字、单位、引用编号、作者-年份引用（含无逗号 `Devlin et al. 2019`）、公式、图表指向、年代 token（`2010s/1980s/20s` → `number`+`decade` 标签）），写 `work/segments.json` + `work/protected.json` 并落盘早期 `partial` result；检测多文种混排（中英日等）并写 `degradations`。
3. **逐句最小编辑 + 记录**：读术语表与风格指南，逐句润色，写 `work/polished.json`（每段 `polished` 全文）与 `work/changes.json`：`{"changes":[{"position":"seg-001-s01","original":"原文","revised":"改文","type":"grammar","reason":"一句话理由"}]}`。`type` 只取 `resources/edit_types.json` 词表；没改的句子不进 changes（finalize 阶段自动补 no-change 覆盖度行）。任务要求双语时同时写 `work/bilingual.json` 或在 finalize 前人工写好 `/app/output/bilingual.md`。
4. **机械核验**：`python3 /skills/weekly-skill/scripts/polish.py verify`。跑 `## Validation` 里的全部检查（保护 span/限定阶梯/因果升降格/否定范围与辖域/同义替换黑名单/新增数字溯源/相似度阈值/术语/五要素），写 `work/verification.json` 并回填 `result.verification`/`result.coverage`。
5. **确定性回退**：`python3 /skills/weekly-skill/scripts/polish.py repair`。把“保护项被改/限定漂移/因果升降格/否定被改/同义替换/新增数字/重写冒充编辑”的句子级回退原文（无法逐句映射才整段回退），删除对应 change，重跑 verify；被回退的编辑显式写入 `verification.rejected_changes` 与 `work/rejected_changes.json`（不静默丢弃）；未命中机械失败的段落/句子不动。
6. **无条件收尾（状态自洽）**：`python3 /skills/weekly-skill/scripts/polish.py finalize`。组装 `polished.md` + `changes.csv`（真实修改在前、未改句 no-change 覆盖度行附后）+ `before_after.md`，任务要求双语但缺 `bilingual.md` 时自动生成逐段原文/改文并列兜底稿；汇总 `missing_information`，由 `segments_polished/fail_count/missing_information` 算 `ok/partial/failed`，写 `result.json`（含 case_id 回退、语域识别、runtime 真实耗时）。
7. **负路径自测**：`python3 /skills/weekly-skill/scripts/polish.py selftest`（数字/单位/百分数/斜杠数字对/版本号/存储单位（175B/350GB/35MB/1.2TB）/千分位逗号数字（10,000/12,288）篡改、单位大小写（mM↔mm）、限定 L1–L5 阶梯升降（含中文 应↔可能）、因果升降格、否定移除、否定辖域精确对（含中文 不全是≠都没有、并非所有≠没有一个）、同义替换黑名单、凭空新增数字、整句重写冒充 grammar 修改（rewrite_not_edit/type_mismatch）、引用删除（含无逗号 `Devlin et al. 2019`）、图表指向改动、数学改动、中文限定、中文否定、乘号紧凑数字（16x16/16×16）篡改、cannot 否定移除、年代 token（`20s/2010s`）篡改必须被拒；并断言 80.5%→number_unit、110M/340M 与 v1.1/v2.0 整体注册不拆碎片、存储单位与千分位数字整体注册不拆碎片、乘号紧凑数字整体注册不拆碎片、无逗号作者-年份引用整体注册为 citation、年代 token 注册为 number+decade（`20 ms`/`10 s` 真单位不受影响）、期刊论文信号压过 "abstract"、篡改存储单位/千分位数字被 verify 拒且 repair 回退原文且 rejected_changes 显式记录、对照不误报（may→might 同级替换、可能→也许、应当→应该、否定改写保留否定、数字换位、普通同义替换、not necessary→unnecessary 形态否定保留、中文同形字护栏（应用/会议不误当语气词）等）、未改句生成 no-change 行），结果落盘 `result.verification.selftest`（merge 保留：verify/repair/finalize 均不覆盖，无论 selftest 先后运行都留在最终 result.json）。

## Validation

1. **保护 span 逐字保留（单位大小写不折叠）**：数字、单位、`[12]` 引用编号、作者-年份引用（`Devlin et al., 2019`/`Devlin et al. (2019)`/`Devlin et al. 2019`/`Howard, 2014`/`Zeiler & Fergus, 2013`）、`$E=mc^2$` 公式、`Figure 1`/`Table 2` 图表指向必须逐字出现在改文中，否则 `protected_changed=<span>`（fail）。年代 token（`2010s/1980s/20s`，上下文无单位）注册为 `number`+`tag=decade`，`20 ms`/`took 20s` 等真单位仍为 `number_unit`。数字/单位 span 按数字边界匹配（两侧不得是数字字符），防止裸数字 span 被更长数字掩盖（如 `4×`→`8×` 时引用 `[49]` 里的 `4` 冒充存在）；图表指向 span 之后不得紧跟字母/数字（防 `Figure 1` 被 `Figure 10` 掩盖）。单位大小写有语义：`10 mM`≠`10 mm`、`10 mg`≠`10 MG`，一律按逐字检查，不折叠大小写。
2. **限定强度守恒（L1–L5 五级阶梯，双向）**：`resources/hedging_lexicon.json` 的 `hedge_ladder` 给出 L1（最确定：prove/confirm/will/must/证实/证明…）到 L5（最弱：cannot be excluded/unclear/尚待…）的定级（L2 含中文 `应/应当/应该`）；同一句子内出现的最强层级向任何方向漂移都记 `hedge_strengthened`/`hedge_weakened`（fail）。另做次数级漂移检查：同一层级术语次数减少且更弱/更强层级术语新增（单向）也记 fail，防止同句内第二个同级词掩盖单处升降格（如 `will … and will not` 的第一处 `will→may`）。弱→强例子 `may→will`、`可能→应`，强→弱例子 `proves→suggests`、`应→可能`；同级替换（`may→might`、`可能→也许`、`应当→应该`）不报，只删一个强限定词而不加弱词不报。兼容旧的 `weak_hedging`/`strong_definite` 集合双向检查。单字中文限定词带同形字护栏：`应` 不命中「应用/适应/对应/响应/效应」、`会` 不命中「会议/学会/机会」等合成词（`_CJK_SINGLE_GUARDS`），避免名词性用法误报。
3. **因果升降格（双向）**：`causal_pairs` 词对（associated with/linked to/correlated with ↔ cause/leads to/results in）一侧被删且另一侧新出现时，`associated→causes` 记 `causal_strengthened`（fail），`causes→associated` 记 `causal_weakened`（fail）。
4. **否定范围保持（含辖域精确对，中英双语）**：原文含否定标记（`not/no/neither/nor/never`、`cannot`、`without`、`none/nothing/nobody/nowhere`、`n't` 缩写、常见形态否定 `unnecessary/unable/impossible/insufficient` 等、中文 `不/无/非/未/没有/从未`）而改文删除全部否定标记时记 `negation_removed`（fail）；`not necessary→unnecessary` 这类保留否定的形态改写不误报。`negation_scope_pairs` 精确对双向检查：`not all`≠`none`、`did not show significant difference`≠`showed no difference`、`cannot be excluded`≠`is excluded`、中文 `不全是`≠`都没有`、`并非所有`≠`没有一个`、`并不总是`≠`从不`、`未能排除`≠`已排除`、`未显示`≠`显示无`，一侧被删且另一侧新出现记 `negation_scope_changed`（fail）；中文短语按字面子串匹配（`\b` 边界在相邻汉字间不成立）。
5. **同义替换黑名单（双向）**：`resources/synonym_blacklist.json` 中 `validate≠verify`、`estimate≠calculate`、`significant≠important` 等词对，一侧被删且另一侧新出现记 `synonym_blacklist=<a>-><b>`（fail）。
6. **新增数字溯源**：改文中出现的数字/单位 span 必须逐字存在于原文同段，凭空出现记 `number_fabricated=<span>`（fail）；数字在段内换位不误报。
7. **修改记录五要素 + 可回溯 + 相似度阈值**：`position/original/revised/type/reason` 非空；`type` 在 `edit_types` 词表内（`no_change` 只允许原文==改文）；`original` 能在原文中、`revised` 能在改文中逐字找到（找不到记 `unverifiable_original/revised` warning）。相似度用 difflib.SequenceMatcher：修改位置映射到单句时比较整句（<0.30 记 `rewrite_not_edit` fail，重写不得冒充最小编辑；`type=grammar` 且整句相似度 <0.75 记 `type_mismatch` fail）；映射不到单句时退化为原文/改文字段对比，片段 <10 字符跳过（防单介词替换误报）。
8. **术语与缩写一致性**：`status=locked` 术语在原文出现则改文必须出现（否则 `locked_term_missing` fail）；缩写首次出现未展开全称记 warning；无术语表时大小写/连字符混用记 warning。
9. **覆盖度**：每段必须有 `polished`（空记 `no_polish` fail）；`segments_polished == segments_total` 且 `fail_count == 0` 是 `ok` 的必要条件。**未改句也留 no-change 行**：finalize 在 changes.csv 附录与 before_after.md 附录输出全部未改句/未改段（`type=no_change`），计入 `coverage.unchanged_sentences/unchanged_segments`，证明逐句全覆盖。
10. **必填字段自洽（finalize）**：`case_id`（不得 `unknown`）、`summary`、`artifacts`（含 `polished.md`）、`primary_result.document`、`coverage`、`verification`、`sources` 任一缺失 → 写入 `missing_information[{field,reason}]` 并把 `status` 降为 `partial`/`failed`。

## Failure modes

| 症状 | 动作 |
|---|---|
| 找不到原稿（无 `.md/.txt/.tex`、`case.json` 无内嵌正文） | `prepare` 记 `error`，`status=failed`；`task.md`/`README` 被排除，不误当原稿 |
| 无润色工作稿直接 finalize（polished.json 缺失/为空） | 改稿按原文交付，`status=partial` + `degradations` + `pending_human`，退出码 0，不空跑 |
| 数字/单位/引用/公式/图表被改 | verify 报 `protected_changed` → `repair` 句子级回退原文并删除对应 change，重跑 verify |
| 限定词被加强或削弱、否定被删、因果升/降格、同义替换黑名单命中、凭空新增数字 | verify 报 `hedge_strengthened/hedge_weakened/causal_strengthened/causal_weakened/negation_removed/negation_scope_changed/synonym_blacklist/number_fabricated` → `repair` 句子级回退原文 |
| 整句重写冒充最小编辑（相似度 <0.30）、grammar 标注与实际差异不符（<0.75） | verify 报 `rewrite_not_edit/type_mismatch` → `repair` 回退该句并删除对应 change |
| repair 回退了编辑 | 被回退的编辑写入 `verification.rejected_changes` + `work/rejected_changes.json`（含 reject_reasons），不静默丢弃；`coverage.rejected_changes` 计数 |
| 未改句无覆盖证据 | finalize 在 changes.csv 附录生成 `type=no_change` 行（未改句/未改段），`coverage.unchanged_sentences/unchanged_segments` 计数 |
| `status=locked` 术语译名缺失 | verify 报 `locked_term_missing` → 按术语表改回目标译法，重跑 verify |
| 必填字段缺失（`case_id` unknown / 无 `summary` / 无 `artifacts` / `primary_result.document` 空） | finalize 写 `missing_information[{field,reason}]`，`status` 降 `partial`/`failed`，空字段不静默丢弃 |
| 超长输入或逼近预算（约 780 秒 / 56 次请求） | 已写段落立即 `finalize`，落盘 `partial` 并保留已完成部分 |
| 术语表内部冲突（同一 source 映射到多个 target） | 以第一条为准，`uncertainty` 标注冲突，交人工确认 |
| 任务要求双语但 bilingual.md 缺失 | `finalize` 按段落自动生成原文/改文并列兜底对照稿，`uncertainty` 注明需人工补译 |
| 目标文体未明确 | 默认中性学术语域（第三人称、客观、不加强结论），写 `primary_result.document.register` + `uncertainty` |
| 中英日等多文种混排 | `prepare` 检测假名等文种写 `degradations`；日文内容原样保留，仅润色中英文句子 |
| `case.json` 无 case_id | 回退输入目录名（`input:<目录名>`），仍无则 `unknown` 并进 `missing_information` |

## 预算

- 64 次模型请求 / 900 秒 / 单次 16384 token。
- 约 780 秒或 56 次请求时立即 `finalize`，先保存诚实 partial 交付物，再增量改进。
- 纯 Python 标准库，无第三方依赖；脚本入口退出码恒为 0，失败也写 `result.json`。

## 最小示例

输入：一段含数字/引用/限定的原稿。调用：

```bash
python3 /skills/weekly-skill/scripts/polish.py prepare
# 逐句润色，写 work/polished.json + work/changes.json
python3 /skills/weekly-skill/scripts/polish.py verify
python3 /skills/weekly-skill/scripts/polish.py repair    # 保护项/限定/否定被改的句子级回退原文
python3 /skills/weekly-skill/scripts/polish.py finalize
python3 /skills/weekly-skill/scripts/polish.py selftest   # 负路径：数字篡改/限定加强/限定削弱/引用删除/数学改动/否定移除必须被拒
```

## 文件清单

- `scripts/polish.py` 入口编排（prepare/finalize/main，子命令分发到 `_checks.py`）
- `scripts/_checks.py` 核验引擎（保护 span（含无逗号作者-年份引用与年代 decade 标签）/切句/限定 L1–L5 阶梯（含中文 应/应当/应该 与单字同形字护栏）/因果升降格/否定范围与辖域（中英双语）/同义替换黑名单/新增数字溯源/相似度阈值/术语/五要素/verify/repair/selftest/多文种检测）
- `scripts/_common.py` 路径、17 字段骨架、输入发现、quote 归一化、BOM 容忍读取、`missing_information` 追加工具
- `resources/edit_types.json` 修改类型受控词表（含 no_change 覆盖度行）
- `resources/hedging_lexicon.json` 限定强度资源：weak/strong 集合 + L1–L5 五级阶梯（含 应/应当/应该）+ 因果词对 + 否定辖域精确对（中英双向：不全是≠都没有 等）
- `resources/synonym_blacklist.json` 同义替换黑名单（validate≠verify、estimate≠calculate、significant≠important 等，双向）
- `resources/style_guide.md` 文体/风格指南 + 术语表格式（source/target/status/full/abbr）
- `resources/glossary.json` 术语表示例（运行时以 case.json 内嵌术语表优先）
- `resources/result_schema.json` result.json 字段说明（17 顶层字段 + 枚举 status + selftest + rejected_changes）
- `examples/example_result.json` 最小示意输出（标注为示例）
- `docs/usage-gain.md` 真实材料 A/B 对照（无护栏通用改写 vs 本包，同一核验器量化违规差；基线材料在 `docs/usage-gain/baseline/`）
