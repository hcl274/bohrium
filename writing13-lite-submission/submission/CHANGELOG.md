# Changelog

## 1.7.4 — 2026-12-01

修复（真实论文源码端到端测试发现，材料：arXiv 1512.03385 ResNet CVPR2016 源码）：

- `run` 重跑时 prep 无条件删除并重建 work/src，会静默覆盖人工修好的源码并让编译再次失败。现在 src 只在不存在/为空时从 input 拷贝；已存在且与 input 不一致（或含 changes.diff，判定为人工修复）时**保留现有 src**，如实写入 `result.degradations` 警告（where=`prep.src_preserved`）并继续构建；orig 基线快照仍按当前 input 重建，保证人工修复能被 diff 出来。
- lint 把 array/align 行距命令 `\\[-.1em]`（ResNet `\blocka`/`\blockb` 宏定义体内）误报 `math_display_unpaired`。现在统计 `\[`/`\]` 配对前先剔除 `\\[` + 可选带符号长度（`[+-]?\d*\.?\d+(em|pt|ex|mm|cm|in|mu)?`）+ `]` 的行距命令。
- selftest 新增 3 个 lint 夹具（display 不配对/配对、行距命令不误报）与 1 个壳级夹具（prep→人工修复 work/src→run，断言 src 保留且警告落盘）。
- 验证：ResNet 源码 lint 不再误报、selftest 全部通过；LoRA 源码（arXiv 2106.09685）编译与契约回填无回归。

## 1.7.3 — 2026-12-01

修复（真实论文源码端到端测试发现，材料：arXiv 2106.09685 LoRA 多文件源码）：

- lint 把宏定义体内的 `\ref{#1}..#4` 参数令牌误报 undefined_ref（label 不可能为 `#n`），首轮 run 因此多出 4 条假 fail。在两处 ref/cite 收集点过滤 `^#\d+$` 参数令牌。
- 验证：LoRA 源码 pdflatex 编译 26 页、byte_identical=true、62 键引用审计 0 未解析、preview 8 页、output_contract 真实回填；lint fail_count=0；selftest 6 例无回归。

## 1.7.2 — 2026-12-01

修复（真实论文源码端到端测试发现，材料：arXiv 1706.03762 Attention Is All You Need 多文件源码）：

- `result.json` 的 `output_contract` 此前保留 case.json 原始 null 模板、只把实际值写在顶层字段（与 README「回填实际值」不符）→ 现在按契约原结构（dict / fields-list / fields-dict / list）**回填实际产物值**：主稿路径、compiled_pdf、compile_status、artifacts（源码树 + BUILD.md + build.json + logs/build.log + logs/main.log + preview/*.png + result.json + PDF 的真实路径）；确实无法回填的键保持 null 并单独记入 `missing_information`（字段+原因），`contract_validation` 新增 `filled`/`unfilled` 透明记录。
- 模板必填项的**显式豁免**（explicit waiver only）：`case.json`（`optional_fields`/`not_required_fields`/`waived_fields`/`optional`、`field_requirements`/`template_fields` 的 `required:false`、`required_fields` 白名单、契约字段 `required:false`）或 `task.md`（「关键词：不要求 / keywords not required / 可选 / 非必填」）显式声明不要求的字段不再强制失败，并记入 `verification.waived_required_fields`；无声明时契约仍要求，如实失败（arXiv v1 无关键词 → `missing_required=keywords`、status=partial，保持诚实）。契约字段 `required:false` 的空值同时不再计入 required_null/missing_information。
- `runtime.script_versions.latex.py` 同步 1.7.2；SKILL.md/README/result_schema 同步契约语义。验证：该论文 pdflatex 3 轮、15 页 PDF、8 页预览、契约 4 键全部回填真实值、二次构建 byte_identical=true；豁免夹具（case.json/task.md/list 契约）fail_count 归零且 status=ok。

## 1.7.1 — 2026-12-01

修复（真实论文源码端到端测试发现，材料：arXiv 1706.03762 Attention Is All You Need 多文件源码）：

- 被注释掉的 `%\bibliography{...}` 误触发 bibtex 链（bibtex exit 2 判硬失败）→ 文献链检测先剔除注释与 verbatim 环境。
- 根因分类扫全量多轮日志，把第 1 轮已收敛的 44 个 undefined ref/cite 报为最终错误 → 只保留最终轮仍未解析的键。
- 已有 .tex 工程时 case.json 的 `engine` 字段被丢弃 → 修复后按指定引擎编译。修复后该论文 pdflatex 3 轮收敛、15 页 PDF、三连构建 byte_identical=true。

## 1.7.0 — 2026-12-01

- 新增 `cites`：句级引用审计。每个 `\cite` 键输出所在句子上下文与 `.bib`/`.bibitem` 命中情况（work/citations.json），结果随 `result.citation_audit` 交付；明确「键存在 ≠ 引用支持该句」，不支持时移除/改写并记录，无法判断标 `needs_human_check`。
- 新增 `preview`：编译成功后用 `pdftoppm` 渲染 ≤8 页 PNG（work/preview/，随输出交付 `preview/*.png`）；`visual_check` 未目检时如实保持 `not_inspected`，目检发现写回 findings；`check`/`run` 自动调用。
- biblatex 文献后端按 `backend=` 选项选择（`backend=bibtex`→bibtex；未声明/biber→biber），不再默认假设 Biber；缺 biber 时以 bibtex 尝试并在 `build.json.backend_note` 如实说明。
- 字节可复现弱证据：同源码树连续构建的 PDF 哈希一致 → `byte_identical=true`，不一致 → false，无对照 → null；不把 null 宣称为已证明可复现。
- 模板文件护栏：`.cls/.sty/.bst` 改动记录到 `fact_guard.template_files_edited` 并写入 `pending_human`，要求人工确认理由；禁止为压编译错误删改官方模板。
- 顽固级联调试法写入 SKILL.md：一次性副本二分隔离（`\iffalse`→MRE→逐个剔除宏包），隔离修改不进交付；同一根因最多 3 轮手工修复，3 轮无进展停止并写 `pending_human` + 所需证据。
- `run` 链改为 `prep→scaffold→lint→build→repair→cites→check(渲染预览)→finalize`；`runtime.script_versions.latex.py` 同步 1.7.0。
- `_fill_contract` 新增 `visual_check`/`preview`/`citation_audit` 别名回填（empty-ok，不伪造值）。

## 1.6.0 — 2026-11-30

- 新增 `run` 单命令闭环：`prep → scaffold → lint → build → 安全 repair → check → finalize`。
- 新增 `repair`：只处理日志可判定的缺宏包与引擎/字体错配；不改公式、表格、正文事实或引用键。
- 新增 `doctor`：探测 `xelatex/pdflatex/lualatex/bibtex/biber/pdftotext/pdfinfo/kpsewhich`，缺失工具如实返回 `null`。
- finalize 随交付物写入 `build.json`、`verification.json`、`requirements.json`、`logs/build.log`、`logs/main.log`，并在 `result.json` 生成 `evidence[]`、逐文件 `sources[]`、`compile_receipt` 与 `coverage`。
- 扩展 `output_contract` 别名回填（PDF、源码、编译状态、根因、source/changed files、模板合规、可复现性、证据等）；未知字段仍写入 `missing_information`，不伪造值。
- `fixed_source` 校验区分 `source_dir` 与 `main_tex`，修复误报 `bad_path`；新增 `CHECKLIST.md` 交付前检查清单。
- Markdown 脚手架：YAML frontmatter、摘要/关键词、列表/代码块/引用、链接/图片、`[@key]` 引用、粗体/斜体/行内代码转义；保留已有公式与 cite/ref 命令。
- 主文件检测优先含 `\documentclass` + `\begin{document}` 的根文件；只有章节片段时生成根文件并用 `\input` 组装，避免把第一节当主文件编译；模板必填项拒绝空 `\title{}`/`\author{}`/摘要占位符。
- Markdown 独立图片行生成 figure 浮动体（含 caption）；提供的 `.bst` 保持为 `\bibliographystyle`，不静默替换成 plain。
- 模板类位于子目录时使用相对类名（如 `\documentclass{template/journal}`），避免 `\documentclass{journal}` 找不到 `.cls`。
- 台账语义调整：自动播种为 `noted`，未手工回填不单独降级；Agent 明确 `pending_human` 或 `done` 缺真实 evidence 仍进入 fail_count。
- 源码在编译后变化时清除旧 PDF 的 `pdf`/`pdf_sha256`/页数，避免旧产物冒充当前源码。
- `fixed_tex` 回填为主 `.tex` 相对路径（`fixed_source` 仍保留源码树/主文件/PDF/哈希详情）；`prep` 清理上一轮 evidence/sources/错误，重复 `run` 不累积旧状态。
- 无作者/单位时不生成空的 `\author{}`，也不把单位冒充作者；模板必填项为空时明确报 `empty_required`。

## 1.5.2 — 2026-11-29

- 修复 Markdown 引用键被数学化/转义、子文件 bibliography 漏跑 BibTeX、失败重建遗留旧 PDF、假 evidence、EOF 表格错配、重复台账、`pending_human` 被静默判 ok。
- 增加 source manifest、contract validation、fact guard 与回归样本。

## 1.5.1 — 2026-11-29

- 增加题目台账、全工程 lint、构建环境抽取、源码/PDF 新鲜度与模板必填项检查。
