---
name: latex-writing-compilation
description: 把稿件（Markdown/纯文本/章节稿/PDF）与模板（.cls/.sty）整理成可编译、可维护的 LaTeX 源码，交付 .tex + .bib + BUILD.md + diff/change log + 可复核日志与构建收据；支持单命令 run、全工程 lint、真实编译、日志根因定位（file:line + 宏包映射 + 级联假设）、引擎回退链（latexmk→直引擎→tectonic，失败标 superseded）、repair 与 repair --safe 逐规则验证的 fix 规则库、verify/rollback、fact guard、evidence/sources 映射、句级引用审计（cites）、PDF 页面渲染预览与目检记录（preview/visual_check，默认关闭；任务明确要求时 ≤2 页）、模板文件改动告警、解包预检（文件名大小写冲突/GBK·GB18030 编码探测与转码/缺字检测）、同源码树重复构建字节一致性弱证据、源码/PDF 新鲜度校验、check --require 任务必填项错误级检查。无编译器时诚实声明 unverified；finalize 的 status 由「契约必填字段 + 编译/lint + 源码新鲜度」共同决定，自动播种的题目台账不单独否决交付。当任务涉及 LaTeX 写作、编译、公式、表格、交叉引用、模板适配、编译报错、缺宏包/字体/子文件时使用。触发词：LaTeX、tex、编译、公式、表格、交叉引用、pdflatex、xelatex、模板、compile。
version: 1.8.7
license: MIT
---

# LaTeX 写作与编译 Skill

把稿件 + 模板整理成可编译、可维护的 `.tex` 源码 + 可复现构建记录。四个硬约束：

- **编译得通**：按预期轮次通过，报错定位到文件/行号/根因，不停在第一条。
- **改得对**：公式符号与编号、表格数值与列宽、交叉引用与文献、模板必填项符合意图与模板。
- **交得可用**：交结构清楚、可继续编辑维护的源码，不是 PDF/截图/无法编译的片段。
- **复现得了**：模板版本、宏包、字体、编译命令与轮次可重复。

> **第一步逐条读契约**：读 `/input/case.json` 的 `output_contract`，抠出确切字段名（常见 `compiled_pdf`/`fixed_source`/`compile_status`/`bibliography_fixes`/`unresolved_citations`，但以案例实际为准；它可能是 dict 或 list），并保留 `case_id` 原类型；`status` 枚举与 `resources/result_schema.json` 一致（`ok`/`partial`/`failed`）。按契约回填实际值，不另造字段名。最终 `result.json` 的 `output_contract` 写的是**回填后的实际值**（主稿/编译 PDF/构建日志/预览页/结果文件路径），不再是输入的 null 模板；确实无法回填的键保持 null 并写入 `missing_information`（字段+原因），不静默丢弃。

> **依赖（重要）**：真实编译需要 TeX 发行版。引擎按回退链探测：`% !TEX program` 指令与 `case.json` 的 `engine` 字段优先（只在对应二进制真实存在时才采用）；正文含 CJK 时优先 xelatex；否则默认 latexmk（驱动，自动编排 rerun/bib 轮次，底层引擎记入 `build.json.latexmk_engine`）→ xelatex → pdflatex → lualatex → tectonic；latexmk 驱动级失败（引擎未产生日志）时标 superseded 并回退直引擎，链路记入 `build.json.engine_chain`。全部缺失时如实产出 `status=unverified` 并写明原因，**绝不伪造编译成功**。静态 lint / fact guard / 契约回填不依赖编译器，仍可运行。

## 最快路径（推荐）

```bash
# 官方 Harbor 固定安装路径；本地安装时把 /skills/weekly-skill 替换为包根目录。
python3 /skills/weekly-skill/scripts/latex.py doctor    # 可选：探测引擎/文献工具/TeX 版本，写 work/doctor.json
python3 /skills/weekly-skill/scripts/latex.py run       # prep→scaffold→lint→build→安全repair→cites→check(渲染预览)→finalize
```

`run` 只自动修复可判定的错误：日志明确映射到缺宏包、Unicode/字体要求与当前引擎错配且 `xelatex` 可用、以及 `repair --safe` 规则库（label 紧跟 caption、`[h]`→`[htbp]`、重复 `\usepackage` 去重、hyperref 放最后、XeLaTeX/LuaLaTeX 下移除 inputenc、`$$`→`\[..\]`、`{\bf}`→`\textbf`；每条规则应用后重跑静态 lint，新增问题即回退该条）。它不会改公式、表格单元格、正文事实或引用键；其余错误按下面闭环处理。需要手工控制每一轮时，使用分步命令。

> 下文命令使用官方固定安装路径 `/skills/weekly-skill`；本地包把该前缀替换为包根目录即可。所有脚本都从自身位置解析 `resources/`，不依赖当前工作目录。

## Workflow

1. `python3 /skills/weekly-skill/scripts/latex.py prep` — 发现稿件/模板/`.bib`/已有 `.tex`，整树复制到 `work/src`（可编辑）+ `work/orig`（输入快照，永不改），读稿件内容写 `project.json`。稿件支持 `.md/.txt/.docx`（docx 解包）与 `.pdf`（pdftotext 抽取）；`task.md`/`case.json` 是任务元数据、绝不混入稿件。**解包预检**（`project.json.preflight`）：Linux 文件名大小写冲突（如 `Figure.eps`/`figure.eps` 会被解析为同一文件）；GBK/GB18030 编码探测（UTF-8 解码失败 + GBK/GB18030 可解 + 含 CJK/TeX 标记；高置信时在 work/src 自动转码 UTF-8，orig 保留原始字节）；两项发现均写入 `result.degradations`。同时从 `case.json`/`task.md` 抽取受众、文体、格式、模板等约束写入 `project.constraints`，并把题面动作要求播种到 `work/tasks.json`（含「必须/务必/必填/不得/required/must/…」措辞的必做项标 `required:true`）。**重跑保护**：`work/src` 已存在且与 input 不一致（或含 changes.diff，可能有人工修复）时，prep 不再重新拷贝 input 覆盖它，而是在 `result.degradations` 如实记警告（where=`prep.src_preserved`）并继续构建；src 只在不存在/为空时从 input 重建，`work/orig` 基线快照仍每次按当前 input 重建。
2. **题目台账（可选审计）**：`prep` 会把题面动作播种到 `work/tasks.json`，状态为 `noted`。Agent 可在完成一项后填写 `target`、`action`、`evidence`、`status=done`；明确未完成用 `pending_human` 并写原因（此时 finalize 不会静默给 ok）。自动播种项不会因未手工回填而单独把已编译、契约完整的交付降级；它只作为审阅索引，不是编译成功的替代证据。
3. `python3 /skills/weekly-skill/scripts/latex.py scaffold` — Markdown/文本/PDF 文本 → 可编译 `src/main.tex` 骨架（已有可编译根文件则跳过、不覆盖；只有章节片段时生成根文件并 `\input` 组装）；加载提供的 `.sty`/`.cls`、保留原生 `.bib` 和 `.bst` 样式，长表格用 `tabularx`，中文加载 `xeCJK`，不虚构 `Untitled`/`Author`；保留公式、cite/ref/资源命令（含带下划线键），并支持 Markdown 标题、列表、代码块、表格、链接/图片和 `[@key]` 引用。
4. `python3 /skills/weekly-skill/scripts/latex.py lint` — 无编译器静态检查：递归 `\input/\include` 全工程；先剔除注释与 verbatim，再查花括号/数学定界符/环境配对、重复 label、未定义 ref/cite（支持 `\eqref/\pageref/\cref` 与常见 cite 变体、多键）。
5. `python3 /skills/weekly-skill/scripts/latex.py build` — 隔离目录真实编译（`-file-line-error -recorder -no-shell-escape`，XeLaTeX 加 `-output-comment` 去分钟戳），日志转根因 file:line + 宏包/引擎富解释 + 级联假设（`cascade_hypothesis`，待验证）。env 设 `max_print_line=10000` 防日志折行；`SOURCE_DATE_EPOCH` 调用方已设置则保留、否则置 1704067200（+`FORCE_SOURCE_DATE=1`）。引擎回退链 latexmk→直引擎→tectonic（CJK 正文优先 xelatex）；latexmk 驱动级失败（引擎未产生日志）标 `superseded` 并回退直引擎，链路写 `build.json.engine_chain`/`latexmk_engine`。编译后从 `.log`/`.fls` 抽取**文档类/宏包版本、字体文件、TeX Live 版本**写入 `build.json.environment` 与 `BUILD.md`；**缺字检测**：日志 `Missing character` 逐码点用 `fc-list :charset=` 查系统字体（`system_fonts_available` true/false/null，见 `build.json.missing_glyphs`）；bibtex/biber 级错误（如 `I couldn't open database file`）单独归类 `missing_bib`；记录完整源码树 SHA-256 清单，并检查最终 pass 的未解析引用、rerun、Overfull box。biblatex 的文献后端按 `backend=` 选项选择（`backend=bibtex`→bibtex；未声明/biber→biber），不默认假设 Biber；latexmk 驱动时 rerun/bib 轮次由其内部编排（最终状态以引擎 `.log` 最后一轮为准，避免早轮已收敛警告误报）；同源码树连续构建的 PDF 哈希一致时记录 `byte_identical=true`（否则 false/未验证），作为字节可复现的弱证据而非证明。
6. **修复闭环**：先尝试 `repair`（缺宏包/引擎错配）；`repair --safe` 追加 fix 规则库——label 紧跟 caption、`[h]`→`[htbp]`、重复 `\usepackage` 去重（选项不同保守保留）、hyperref 放最后、XeLaTeX/LuaLaTeX 下移除 inputenc、`$$`→`\[..\]`（注释/verbatim 不动，奇数个不配对整条不动）、`{\bf}`→`\textbf`（纯文本内容）——**每条规则应用后重跑静态 lint，新增问题即回退该条**（repair.json 记 applied/skipped/reverted）；仍失败则针对一个根因做最小修改 → 重跑 `build` → `verify` 用前后错误变化（消失/保留/新增）检验上一轮级联假设；需要时 `ampersands` 区分 `&` 是文本/表格/数学对齐；破坏内容则 `rollback` 恢复上一快照。**同一个根因最多 3 轮手工修复**：3 轮无进展时停止修改，把诊断、已试策略与所需证据写入 `pending_human`/`uncertainty`，如实交付 partial。**顽固级联（2 轮后仍在）**：在一次性副本里做二分隔离（用 `\iffalse` 折叠一半正文定位区域 → 最小复现示例 MRE → 逐个剔除宏包测试交互），隔离性修改绝不进入交付源码；删除内容不是最终修复。
7. `python3 /skills/weekly-skill/scripts/latex.py cites` — 句级引用审计：输出每个 `\cite` 键的所在句子上下文与 `.bib`/`.bibitem` 命中情况（work/citations.json）。**键存在 ≠ 引用支持该句**：逐条核对每句论断与该条目标题/摘要一致，不支持的移除引用或改写句子并记入 changes；无法判断标 `needs_human_check`。禁止新增材料外引用。
8. `python3 /skills/weekly-skill/scripts/latex.py check` — 模板必填项 + **重新 lint 当前源码** + 最终编译警告 + 缺字检查（系统字体均无该码点 → `missing_glyph` 错误级；仅当前字体缺 → 警告级）+ 题目台账提示 + PDF 页面渲染预览（**默认关闭**；仅当 task.md/case.json 明确要求预览/目检时设 `LATEX_PREVIEW_PAGES=2` 渲染 ≤2 页 110 DPI PNG，写 `preview.json`），写 `verification.json`；只有实际构建/源码/契约问题进入 fail_count，自动台账项与「已渲染未目检」进入 `warnings`。`check --require` 把台账 `required:true` 的必做项（task.md/case.json 措辞「必须/务必/必填/必写/不得/不许/required/must/mandatory/shall」）升级为错误级检查：未完成（noted/pending/in_progress）即进 fail_count；默认模式下仍只警告，不单独否决编译交付。
9. `python3 /skills/weekly-skill/scripts/latex.py finalize` — 交付 `src/` + （仅任务要求渲染时）`preview/*.png` + `BUILD.md` + `build.json` + `logs/` + `changes.diff` + `change_log.json` + `verification.json` + `requirements.json` + `result.json`：按契约回填字段、判定必填字段是否非空、fact guard（含 `.cls/.sty/.bst` 模板改动告警，要求人工确认理由）、evidence/sources 映射、契约与产物路径校验、`visual_check`/`citation_audit` 落盘。若编译后又改源码，撤销旧 PDF 并降级 partial，必须重新 build。

## Validation

`lint`/`build`/`check`/`finalize` 真实执行的检查（对应脚本里真有的校验）：

1. **花括号/数学定界符配对**：`{`/`}` 计数、`$` 行内、`\[`/`\]` 显示配对；不配对报 `brace_imbalance`/`math_inline_unpaired`/`math_display_unpaired`。
2. **交叉引用**：递归全部 `.tex` 子文件；`\label` 全工程去重，`\ref/\eqref/\pageref/\cref` 必须命中已定义 label；注释与 verbatim 不误报。
3. **引用键**：常见 `\cite` 变体按逗号拆多键，逐键查 `.bib` 键与 `\bibitem`；无对应键报 `undefined_cite`。
4. **环境配对**：`\begin`/`\end` 栈配对（`env_mismatch`/`env_unclosed`）。
5. **模板必填项**：`check` 按 `resources/template_required.json` 核对模板类/venue 要求，并拒绝空的 `\title{}`/`\author{}`/摘要等占位符；普通 `article` 不无中生有地强制摘要、关键词或标题作者。**显式豁免（explicit waiver only）**：仅当 `case.json`（`optional_fields`/`not_required_fields`/`waived_fields`/`optional` 列表、`field_requirements`/`template_fields` 的 `required:false`、`required_fields` 白名单、契约字段 `required:false`）或 `task.md`（如「关键词：不要求 / keywords not required / 可选 / 非必填」）显式声明某字段不要求时，缺失才不强制失败，并把豁免记入 `verification.waived_required_fields`；无此声明时契约仍要求该字段，照常如实失败（如 arXiv v1 无关键词 → `missing_required=keywords`），绝不从论文内容或缺省推测豁免。
6. **编译日志根因**：失败时 `_classify_log` 按 `error_rules.json` 分类（含 bibtex/biber 级错误 `missing_bib` 与 unicode 引擎下 inputenc 的 `engine_mismatch`）；`undefined_cs` 富解释区分 `custom_macro`/`package_loaded`/`missing_package`/`unknown`，级联错误标 `cascade_hypothesis`；`verify` 用上一轮假设对照本轮签名，根因消失而子错误保留时驳回假设。
7. **预检三件套**：prep 解包时查 Linux 文件名大小写冲突与 GBK/GB18030 编码（高置信自动转码 src）；build 后做缺字检测（`Missing character` + `fc-list :charset=`）；预检结果与失败日志互证（`encoding_gbk`/`filename_case_conflict` 根因）。
7. **最终收敛**：任一实际执行步骤非零即 build=error；最终 pass 仍有未解析 ref/cite、重复 label、rerun 要求时 check 不通过，不能只看 PDF 是否存在；Overfull box（含 >20pt）作为排版警告完整记录于 `build.overfull_boxes` 与 `verification.warnings`，不因真实论文自带、需改表格/图片内容才能消除的溢出否决编译交付。
8. **fact guard 与改动记录**：`.tex/.bib/.sty/.cls/.bst` 等文本改动写入 unified diff，图片等二进制改动记录 SHA-256；数字/单位/上下标/数学符号/引用键/label-ref/`\tag` 与输入不一致即标记；使用多重集检测重复符号删除；新建 scaffold 对照原稿与 `.bib` 查材料外数字/引用。
9. **题目台账**：自动播种的 `noted`/`pending` 只进入 `verification.warnings`，不单独否决交付；Agent 明确标记 `pending_human`，或 `done` 但缺 `target`/`action`/真实存在的 `evidence`，仍进入 fail_count，防止假证据和“只编译通、没做题”。
10. **源码/PDF 新鲜度**：build 保存全源码树 SHA-256；每轮新 build 先撤销上一轮输出 PDF，失败/无引擎时也不留旧预览；finalize 重算，编译后任何源码变化都撤销旧 PDF 并降级。
11. **契约必填字段非空**：`finalize` 对 `output_contract` 必填字段检查非空；支持常见别名（`pdf/pdf_path`、`compile_status/build_status`、`root_causes/compile_errors`、`source_files/changed_files`、`template_compliance`、`reproducibility` 等）；`compiled_pdf` 及其别名还要路径真实存在；空字段写入 `missing_information` 并降级 `partial`；保留 Agent 已填的非空自定义字段，支持 `run_status`；`bibliography_fixes` 只回填文献相关改动，不混入其他源码编辑。契约字段显式 `required:false` 的字段空值不进入 missing_information/required_null，也不因空值降级。
12. **contract_validation 与证据**：`result.json` 的 `output_contract` 按契约原结构（dict/list/fields）**回填实际产物值**（主稿路径、PDF、编译状态、artifacts=源码树+BUILD.md+build.json+logs/*.log+preview/*.png+result.json 等真实路径），不复刻输入 null 模板；写盘后重读 `result.json`，逐字段校验 output_contract 与顶层字段、检查 fixed_source/artifacts 所有声明路径真实存在，`filled`/`unfilled` 列表透明记录回填情况；`evidence[]` 指向真实 `changes.diff`、`src/*`、`build.json`、`verification.json`，`sources[]` 保留输入文件路径与 SHA-256；`status` 枚举保持 `ok`/`partial`/`failed`。
13. **句级引用审计（cites）**：每个 `\cite` 键输出所在句子上下文并核对 `.bib`/`.bibitem` 命中；键解析 ≠ 引用支持该句，逐句人工核对后回填 `citations.json`，结果随 `result.citation_audit` 交付。
14. **PDF 页面预览与目检（preview）**：**默认不渲染**（`LATEX_PREVIEW_PAGES=0`；以往评测中二进制渲染产物曾导致评测器失败，文本产物 + 编译 PDF 是默认交付）。仅当 task.md/case.json 明确要求预览/目检时，`LATEX_PREVIEW_PAGES=2 python3 /skills/weekly-skill/scripts/latex.py check` 用 `pdftoppm` 渲染 ≤2 页 110 DPI PNG 进 `work/preview`，且 **finalize 也要带同一环境变量**（finalize 内部会重跑 check，不带变量会清空预览）；`visual_check.inspected` 未目检时保持 false（warn，不冒充核对），目检发现（公式/表格/引用/版式与模板要求不符）写入 findings 并修复后重 build。
15. **模板文件改动告警**：`.cls/.sty/.bst` 被改动时记录到 `fact_guard.template_files_edited`，并写入 `pending_human` 要求人工确认理由；不允许为压编译错误而删改官方模板内容。
16. **biblatex 后端与字节一致性**：文献链按 `backend=` 选项选择 bibtex/biber（缺 biber 时以 bibtex 尝试并记录说明）；同源码树连续构建 PDF 哈希一致 → `byte_identical=true`，不一致 → false，无对照 → null，绝不把 null 宣称为已证明可复现。

**status 判定（由字段值算出，不由乐观决定）**：

- `ok`：编译成功且已收敛 + 当前源码 lint/模板通过 + 无未确认事实变化 + 契约与产物路径全部有效；自动台账 `noted` 与「已渲染未目检」不阻止 ok（目检是复核增强，不是编译成功的替代）。
- `partial`：编译 unverified、当前源码有校验 fail、Agent 明确 `pending_human`、事实变化待确认、编译后源码又变化，或契约必填字段为空（记入 `missing_information`）。
- `failed`：任一实际编译步骤失败、未生成有效 PDF 或无源码；即使同时有 lint/字段缺失也保持 failed，不降成 partial。

## Failure modes

| 症状 | 动作 |
|---|---|
| 无 `.tex` 源码 / 无稿件无 `.bib` | `prep` 记 degradation；`finalize` 返回 `failed` + `pending_human`。 |
| 无 TeX 引擎（latexmk/xelatex/pdflatex/lualatex/tectonic 均未探测到） | `build` 返回 `unverified`，`compiled_pdf=None`，BUILD.md 写明未编译原因；**不谎报编译成功**。 |
| latexmk 驱动级失败（引擎未产生日志） | 该步骤标 `superseded` + 原因，按回退链改直引擎重试，链路记入 `build.json.engine_chain` 与 `result.degradations`。 |
| `Undefined control sequence` | 先查 `_parse_project`：工程自定义宏 / 已加载宏包 / 缺宏包 / 未知；只有 `missing_package` 才补 `\usepackage`。 |
| `Missing $ inserted` / `Missing } inserted` | 数学定界符/花括号不配对，先补配对，不用空壳命令压报错。 |
| `fontspec`/`xeCJK`/`ctex` 配 pdflatex | 判定 `engine_mismatch`，换 XeLaTeX/LuaLaTeX；与 `% !TEX program` 不一致时如实报告。 |
| `&` 相关报错 | `ampersands` 逐字符分类 `literal_escaped`/`table_separator`/`math_alignment`/`literal_text`，禁止全局替换/删除所有 `&`。 |
| 文件名大小写冲突 / 非 UTF-8 编码 | prep 解包预检报 `prep.filename_case_conflict`/`prep.encoding_transcoded`；构建失败时升级为 `filename_case_conflict`/`encoding_gbk` 根因（与日志互证）。 |
| PDF 丢字（`Missing character`） | 逐码点 `fc-list :charset=` 查系统字体：系统无字 → `missing_glyph` 错误级；仅当前字体缺 → 警告级提示换字体。 |
| 子目录主文件 / 相对 `\input`/`.bib` | 在主文件所在目录运行引擎，并设相对 `TEXINPUTS`/`BIBINPUTS`/`BSTINPUTS`。 |
| `.bib` 引用未收敛 | 在主文件与所有子 `.tex` 中检测 bibliography/biblatex；文献后端按 `backend=` 选项选择（bibtex/biber），链 `engine→bib→engine→engine→engine`；最终 pass 仍 undefined 或 rerun 则 check 失败。 |
| 顽固级联 / 2 轮后仍在 | 一次性副本二分隔离：`\iffalse` 折叠一半定位区域 → MRE → 逐个剔除宏包；隔离修改不进交付；同一根因 3 轮无进展即停止，写 `pending_human` + 已试策略与所需证据。 |
| `.cls/.sty/.bst` 被改动 | 记录 `template_files_edited` + `pending_human` 要求人工确认理由；禁止为压编译错误删改模板。 |
| 引用键存在但引用与句子不符 | `cites` 输出键+句子上下文逐条核对；不支持的移除/改写并记 changes，无法判断标 `needs_human_check`。 |
| 旧 PDF 残留 / 编译后又改源码 | 每轮新 build 先撤销旧输出 PDF + 隔离目录 + 源码树 SHA-256；失败/无引擎不保留旧预览，当前源码哈希不一致时删除旧 PDF、降级 partial，重新 build 后才交付。 |
| 编辑改了事实（数字/单位/上下标/引用键/公式编号） | fact guard 记录并置 pending_human，不静默放行； scaffold 的新文件与原稿/.bib 对照，避免把合法新增误判为事实突变。 |
| 契约必填字段为空（无 PDF / 未知字段未回填） | `result.json` 的 `output_contract` 回填实际值；确实无法回填的键保持 null 并写 `missing_information`（字段+原因）+ `status=partial`，空字段不静默丢弃。模板必填项仅在被 case/task 显式声明为不要求时豁免（记录 `waived_required_fields`），否则如实失败。 |
| 缺宏包/字体装不上 | 按 error_rules 分类 + 修复提示；标 `unverified` 或 `pending_human`。 |

## 预算

- **900 秒** / **64 次模型请求** / **单次 16384 token**（含 reasoning）。
- 资源上限：≤50 个 UTF-8 文件、单文件 ≤500KB、总 ≤2MB、无符号链接；脚本纯 Python 标准库，编译依赖运行时提供的 TeX 发行版。
- 节省请求：优先 `run`；需要手工修复时 `prep→scaffold→lint→build→(repair/修正)→cites→check→finalize`，每轮只修一个根因，同一根因 3 轮无进展即停止并写所需证据，避免空转。

## 运行契约（Harbor）

- 输入 `/input`：稿件（`.md/.txt/.docx/.pdf`）、模板（`.cls/.sty`）、文献库（`.bib`）或已存在的 `.tex` 工程（含子文件/图片）、`case.json`、`task.md`。`task.md`/`case.json` 仅作任务元数据读取，不混入稿件。
- 工作 `/app/work`：`src/`（可编辑源码树，保留相对结构）、`orig/`（输入快照，永不改）、`build/`（每轮隔离构建目录）、`snapshots/`（可回滚快照）、`builds/`（每轮构建记录）、`project.json`、`tasks.json`、`lint.json`、`build.json`、`verification.json`。
- 输出 `/app/output`：`src/`（可编辑源码树）、`BUILD.md`、`build.json`、`verification.json`、`requirements.json`、`logs/build.log`、`logs/main.log`、`changes.diff`、`change_log.json`、`preview/*.png`（仅任务明确要求时渲染）、`result.json`（`output_contract` 各键**回填实际产物值**（主稿/PDF/编译状态/日志/预览/结果文件路径）+ `case_id` 原类型 + `evidence`/`sources` + `missing_information`（确实未回填的契约键+原因）+ `contract_validation` + `visual_check` + `citation_audit`）；编译成功且源码未再变化时附真实 PDF。

## 构建成功与内容保持

- 每轮构建写独立目录 `build/NNN/`（+ 快照 `snapshots/NNN/`）；`build.json` 记录 engine（含二进制路径）、引擎回退链（`engine_chain`/`latexmk_engine`）、bibtool、命令序列、每步 exit code 与关键日志行（`steps[]`）、日志路径、PDF 存在性与 SHA-256；另含 `environment`（TeX Live 版本、文档类版本、宏包版本、字体文件），供「复现得了」核对。
- 字节可复现：env `max_print_line=10000` 防日志折行、XeLaTeX `-output-comment` 去分钟戳；`SOURCE_DATE_EPOCH` 调用方已设置则保留、否则 1704067200——这只是去除时间戳来源，**不等于已证明字节可复现**；真正复现需重建后比对哈希。
- 主文件允许位于子目录（如 `tex/main.tex`）：build 在主文件所在目录运行，并把主文件目录 + 工程根加入相对 `TEXINPUTS/BIBINPUTS/BSTINPUTS`，使 `\input`/`\include`/`\usepackage`/`\documentclass` 与 `.bib` 既可相对主文件、也可相对工程根解析；产物定位为 `<主文件目录>/<jobname>.pdf`。

## 文件清单

- `scripts/latex.py` 单脚本多子命令（prep/scaffold/lint/build/ampersands/cites/preview/verify/rollback/check/check --require/selftest/finalize/run/repair/repair --safe/doctor）
- `scripts/_common.py` 路径、17 字段骨架、输入发现、quote 归一化、`find_tool` 仅按 PATH 探测
- `resources/error_rules.json` 编译日志根因分类（class/pattern/hint，含 missing_bib 与 unicode 引擎下 inputenc 的 engine_mismatch）
- `resources/packages.json` 命令/环境→宏包映射、宏包冲突与加载顺序
- `resources/lint_rules.json` 静态 lint 规则文档镜像（实现硬编码于脚本，不在运行时读取）
- `resources/template_required.json` 模板必填项核对
- `resources/result_schema.json` result.json 字段说明（17 个标准字段 + 契约动态字段，不在运行时强制校验）
- `examples/example_project/` 可编译示例工程（main.tex + refs.bib，非正式案例结果）
- `examples/example_result.json` 最小示意输出（标注为示例）
- `tests/bad_projects/` 坏工程自评集（5 个故意缺陷工程：缺宏包/GBK 编码+大小写冲突/$$/label·[h]·重复宏包·hyperref 顺序/inputenc 引擎错配），`tests/run_bad_projects.py` 一键端到端断言根因定位与修复；`selftest --bad-projects` 调用
- `docs/usage-gain.md` 「无 skill 基线（直接一次编译）vs 本包」实测对照（真实案例 + 坏工程集，方法/样本/数字真实）
- `BENCHMARK.md` 自建缺陷回归与消融记录（非官方案例、非平台得分）
- `CHECKLIST.md` 交付前逐项检查清单
- `RUBRIC.md` 按公开五维组织的自评与证据索引
- `CHANGELOG.md` 版本与行为变更记录
- `LICENSE` MIT 许可证
