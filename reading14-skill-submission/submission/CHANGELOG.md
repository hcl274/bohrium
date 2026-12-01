# Changelog

## 1.1.2（2026-12-01）

修复（bert.pdf 真实论文端到端测试发现）：

- `demo` 真实 PDF 模式未清理 work 目录残留的 `part_*.json`/`assertions.json`，先跑合成 demo 再跑真实 PDF 会混入 20 条合成断言（违反 README「如实 0 断言」承诺）。在 real_pdf 分支加入清理。

验证：bert.pdf（16 页/959 段）真实端到端 10 断言/21 证据、status=ok、连字符双向匹配（hyphen_removed/hyphen_kept）正常记录；selftest 7/7 + 20 条样例回归、demo 合成/真实两路径均通过。

## 1.1.1（2026-12-01）

修复（真实论文 Attention Is All You Need 端到端测试发现）：

- **quote 逐字匹配对软换行连字符双向容忍**：此前 PDF 原文 `English-\nto-German` 被归一化为 `Englishto-German`，调用方把连字符规范化回 `English-to-German` 会被误判 `bad_quote`。现在 `quote_match` 用两种形态同时匹配 quote 与正文：`hyphen_removed`（原始 `-\n` 形态，兼容旧行为）与 `hyphen_kept`（规范化连字符形态），命中任一形态即通过；其余字符与词边界逐字不变、两种形态对 quote 与语料同构应用，不放松「quote 必须真实存在于原文」的保证。每条证据命中的形态记录在 `verification.json.quote_match_forms`、证据级 check 的 `match_forms` 字段与 result.json `verification.quote_match_forms`（空列表=未找到）。
- **demo 支持真实论文复现**：新增环境变量 `NANOPUB_DEMO_PDF`（真实 PDF 路径，走完整 extract 链路：文本层三态、页数降级、切段）与可选 `NANOPUB_DEMO_ASSERTIONS`（评审自己的断言文件，与 demo_assertions.json 同构）；未提供断言时如实以 0 断言收尾（`status=failed`），不伪造样例断言。合成样例论文 demo 默认行为不变；README/SKILL.md 增加真实论文运行说明。
- 版本 1.1.0 → 1.1.1（SKILL.md frontmatter、脚本工具版本、README、示例）。
- 负例夹具 7/7、20 条 demo 断言回归、demo status=ok、DOCX/PDF 降级链、文本层三态、schema/受控谓词均保持不回归。

## 1.1.0（2026-12-01）

修复与增强（对应评审反馈与赛题评分维度）：

- **生态贡献（样例与题集）**：恢复并校准 `resources/demo_paper.md`（合成样例论文，每句一段）、`resources/demo_assertions.json`（20 条断言 + 20 条证据，逐字派生，覆盖 15 个受控谓词，段落号按非标题段全局顺序）、`resources/question_set.md`（18 条可复用复核题）；`selftest` 新增 20 条样例回归：逐字校验 + 每条 quote 必须出现在其 locator.paragraph 对应段落、`locator.section` 与段落实际章节一致；新增 `demo` 子命令端到端自测（输出明确标注为示例，非正式案例结果）。
- **可靠体验（格式与降级）**：`extract` 支持 DOCX（纯标准库 zipfile+xml）；文本/MD/DOCX/内嵌正文切段识别 markdown `#` 标题并跟踪 section，文档首行 `# 标题` 不再计入段落；超长段落自动分段而非截断，保证逐字 quote 可检索；PDF 页数三级降级（pdfinfo → fitz → pdftotext），文本层三态（true/false/null），解析工具全部缺失时如实记未知而非"无文本层"。
- **文档一致性**：修复 README 声称 `demo` 子命令但脚本缺失、声称 20 条断言样例但包内无文件的失配；SKILL.md 补充标准 nanopub 三图对应说明、样例/题集说明与使用边界。
- **版本与链接**：SKILL.md frontmatter `version: 1.1.0`；脚本内工具版本与 `runtime.script_versions` 同步 1.1.0；新增 `GITHUB_URL.txt`（公开作品链接，第一行 URL）。
- 校验规则、result.json 16 字段契约、status 判定口径与 1.0.0 保持一致。

## 1.0.0

初始版本：三段式 schema + 受控谓词 + 断言/置信度/去重规则 + 负例夹具 + extract/schema/check/selftest/finalize 子命令。
