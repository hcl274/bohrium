# Changelog

## 1.1.0（2026-12-01）

修复与增强（对应评审反馈与赛题评分维度）：

- **生态贡献（样例与题集）**：恢复并校准 `resources/demo_paper.md`（合成样例论文，每句一段）、`resources/demo_assertions.json`（20 条断言 + 20 条证据，逐字派生，覆盖 15 个受控谓词，段落号按非标题段全局顺序）、`resources/question_set.md`（18 条可复用复核题）；`selftest` 新增 20 条样例回归：逐字校验 + 每条 quote 必须出现在其 locator.paragraph 对应段落、`locator.section` 与段落实际章节一致；新增 `demo` 子命令端到端自测（输出明确标注为示例，非正式案例结果）。
- **可靠体验（格式与降级）**：`extract` 支持 DOCX（纯标准库 zipfile+xml）；文本/MD/DOCX/内嵌正文切段识别 markdown `#` 标题并跟踪 section，文档首行 `# 标题` 不再计入段落；超长段落自动分段而非截断，保证逐字 quote 可检索；PDF 页数三级降级（pdfinfo → fitz → pdftotext），文本层三态（true/false/null），解析工具全部缺失时如实记未知而非"无文本层"。
- **文档一致性**：修复 README 声称 `demo` 子命令但脚本缺失、声称 20 条断言样例但包内无文件的失配；SKILL.md 补充标准 nanopub 三图对应说明、样例/题集说明与使用边界。
- **版本与链接**：SKILL.md frontmatter `version: 1.1.0`；脚本内工具版本与 `runtime.script_versions` 同步 1.1.0；新增 `GITHUB_URL.txt`（公开作品链接，第一行 URL）。
- 校验规则、result.json 16 字段契约、status 判定口径与 1.0.0 保持一致。

## 1.0.0

初始版本：三段式 schema + 受控谓词 + 断言/置信度/去重规则 + 负例夹具 + extract/schema/check/selftest/finalize 子命令。
