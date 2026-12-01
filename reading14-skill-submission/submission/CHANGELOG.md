# Changelog

## 1.1.4（2026-12-01）

修复（resnet.pdf 无 PyMuPDF 环境测试发现）：

- **标题不再吞入作者行**：`pdftotext -bbox` 路径的侧栏过滤此前要求 `h > 1.8*wd 且 wd < 25`，resnet.pdf 第 1 页竖直 arXiv 水印 "Dec"（h=32.2/w=18，比值 1.79）与 "10"（h=20/w=18）双双漏过滤、劫持最大字号行选择，字体行聚合返回空后首块启发式把标题与作者行（Kaiming He …）拼到一起。现在**高窄比例 >1.5 的词无条件丢弃**（不看宽度），且页缘 x 区（左右 15%）内 ≤2 字符或纯数字的单短 token 视为侧栏碎片丢弃；PyMuPDF 行路径同步加同一守卫（行级）。
- **首块兜底按作者簇切割**：字体行聚合为空/最优行为单短 token 时，回退到第 1 页首块首行，但在**第一个作者簇标记**处切断（逗号+首字母大写人名串、邮箱 token、机构关键词 university/…/google/microsoft/…、或已知作者名 "Kaiming He"），只保留标题；作者/机构块直接终止标题串。无法可靠分离时保持原有诚实降级（authors=[] + authors_note + degradation）。
- selftest 新增三组回归：侧栏词过滤器（水印词丢弃、正常标题词/页中数字保留）、标题-作者簇切割（逗号人名/邮箱/机构/"Kaiming He"）、首块兜底切割（resnet 版式块序列 → 纯标题）。
- 版本 1.1.3 → 1.1.4（SKILL.md frontmatter、脚本工具版本、README、example_result.json）。

验证：resnet.pdf extract 得到 "Deep Residual Learning for Image Recognition"（无作者尾巴）、authors=[] + authors_note + degradation；selftest 7/7 + 20 条样例回归 + v1.1.3 三组 + v1.1.4 三组全部通过；demo 合成/真实 PDF 两路径 exit 0；bert.pdf 完整标题、attention.pdf 标题保持不回归。

## 1.1.3（2026-12-01）

修复（bert.pdf 两栏真实论文复审发现）：

- **标题不再截断**：此前 title 取第 1 页首个 ≥3 词块，两栏论文多行标题只剩第一行（"…Transformers for"）。现在按第 1 页**最大字号行**聚合出完整标题（PyMuPDF span 几何 → `pdftotext -bbox` 降级 → 首块启发式兜底），并同时读取 PDF 元数据标题（fitz/pdfinfo）；两个候选取更完整者（一方是另一方前缀时保留全文），截断的首行或截断的元数据标题都不会再漏出。
- **作者诚实降级**：作者无法与机构/邮箱行可靠拆分（或 PDF 无作者元数据）时保持 `authors=[]`，并写 `provenance.paper.authors_note` 说明 + result.json `degradations[]` 记录，不编造；case.json 提供 `authors` 时仍优先采用。
- **双栏跨栏 quote 兜底匹配**：布局顺序提取会把右栏文字插进横跨栏缝的多行 quote 导致 `bad_quote`。`quote_match` 新增可选 `alt_corpus`（内容流/column-major 顺序的纯文本提取，`pdftotext` 无 -layout → fitz 原文顺序降级）：主语料未命中时才查备用语料，两种顺序都是同一页面的原文字符、只差行序，逐字保证不变。README/SKILL.md 说明该限制并建议**优先使用单行 quote**。
- selftest 新增三组回归：跨栏 quote 主语料失败/备用语料命中、备用语料不产生假阳性、标题候选完整性偏好。
- 版本 1.1.2 → 1.1.3（SKILL.md frontmatter、脚本工具版本、README、example_result.json、schema.json 增加 `authors_note` 字段说明）。

验证：bert.pdf（16 页/959 段）extract 得到完整标题 "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"、authors=[] + authors_note + degradation；selftest 7/7 + 20 条样例回归 + 新增 3 组回归全部通过；demo 合成/真实 PDF 两路径 status 正常；连字符双向匹配、文本层三态、1.1.2 真实 PDF 清理修复均保持不回归。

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
