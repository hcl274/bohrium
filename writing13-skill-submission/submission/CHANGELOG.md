# Changelog

## 1.7.0

- 依据 TeX 实际生成的 `.bcf`/`.aux` 选择文献后端，避免未加载草稿触发 BibTeX，或缺 Biber 时尝试错误后端。
- 普通文档首次稳定即可结束。按日志重跑交叉引用和文献，最多五轮 TeX，保留每轮命令、退出码和诊断。
- 每轮编译前移除隔离目录中的旧 PDF，以本轮实际生成的产物判断构建结果。
- 单独读取案例中的引擎及标题元数据，并在最终结果写入脚本版本与耗时。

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

## 1.8.0

- 终稿交付前比对构建 PDF 与构建记录中的 SHA-256，并再次校验输出副本。PDF 丢失、替换或复制失败时降为未验证，保留可编辑源码和诊断。
