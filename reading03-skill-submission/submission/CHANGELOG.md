# CHANGELOG

## 1.3.3

- S4 数字核验改为整词匹配（verify.py）：数字 token 按千分位分组归一化（10,000↔10000）后做**整词**比对，不再做任意子串包含。修复两类漏报：arXiv 水印 "2106" 含 "10" 导致 10,000×→9,000× 漏报、175B→176B 因 `\b` 边界不被当作数字 token 而漏报；28.5↔28.4 等小数改动、10,000↔10000 写法差异不误报。新增 selftest 负例（水印 2106 + 10,000→9,000、175B→176B、28.5→28.4 必须捕获）+ 正例对照（数字全保留时水印 2106 不误报）。
- 字母间隔排版识别（prepare.py，PDF/TXT 两条路径）：`R EFERENCES`、`R E F E R E N C E S`、`参 考 文 献` 等字母间隔标题经归一化（`_common.collapse_letterspacing`）后识别，参考文献区正确开启；区内无 `[N]` 编号的条目（作者+年份/venue/arXiv/URL 特征）判 ref，不再整区误归正文。
- 标题提取修复（finalize.py）：先归一化字母间隔再检测标题；标题块与作者/机构/邮箱合并在一行时，title 只取标题样式的开头部分（尾部人名簇在作者标记后裁剪），`document.authors` 诚实列出可确定的作者簇、分离失败置空并在 `document.notes` 说明，不再把整条合并行当作 title（lora.pdf → "LORA: LOW-RANK ADAPTATION OF LARGE LAN-GUAGE MODELS"）。
- 版本 1.3.2 → 1.3.3（frontmatter 与 `runtime.script_versions` 同步）。

## 1.3.2

- finalize 门禁顺序 bug 修复：output_contract 检查在 primary_result/evidence 组装之前执行，契约点名这两个字段时被误判缺失、status 被压成 partial；改为用组装后的视图检查（lora.pdf 全译 959/959 段后 status=ok、coverage 1.0、fail_count=0；注入缺陷 10,000×→9,000× 被 verify 正确捕获）。
- 非阻塞记录（未改）：数字子串匹配对含 "10" 水印的段漏报（10,000→9,000）、字母间隔排版 "R EFERENCES" 标题未被识别为参考文献区。

## 1.3.1

- quote 核验容忍 PDF 行尾断词连字符（"Convolu-"+"tional" 软换行连接）：新增 `_common.quote_match`，对以"词干+连字符"结尾的 quote 按连接后形式核验命中；词干须在原文逐字命中且后接续词（防伪造保证不削弱），`evidence[]` 以 `quote_break`/`quote_break_note` 诚实标注原始换行断词，quote 字段保留原始行尾连字符（attention.pdf 上 4 条假阴性证据全部消除）。
- 标题检测修复：`finalize._title_from` 将许可证/版权样板行（"Provided proper attribution…"、© 等）视为 boilerplate 排除，优先取首个标题样式（Title Case 词串、heading-sized）行；无 PyMuPDF 的 bbox 回退路径下 `document.title` 不再取到 Google 许可声明（attention.pdf → "Attention Is All You Need"）。
- 参考文献判定修复：仅 References/参考文献 标题之后的区域整区判 ref；区外行首 `[N]` 片段须同时具备文献条目特征（年份/venue/arXiv 等）才判 ref，正文被换行拆出的 "[16] …" 片段不再误判为参考文献条目（prepare.py 的 PDF 与 TXT 两条路径同步修复）。
- 版本 1.3.0 → 1.3.1（frontmatter 与 `runtime.script_versions` 同步）。

## 1.3.0

- 翻译方向：`prepare.py` 自动检测源语言（`meta.src_lang`/`meta.direction`），支持中译英；`translations[]` 兼容 `zh`/`target` 双键，`translation.md` 按方向切换中/英标注。
- 术语稳：案例自带术语表（`case.json` 的 `glossary`/`terms`/`术语表`）以 `case_provided` 最高优先级自动锁定合并，quote 自动从原文逐字回填；术语冲突裁定记录进 `changes`。
- 关系准（机械核验升级，`verify.py` S4–S9）：
  - S4 数字守恒：千分位写法归一化（1,234 与 1234 不误报）。
  - S4b 组间数值调换：同段 ≥2 个"标签+数值"对（Group A/B、Model 1/2 等）时，检测标签后窗口内数值对调（failure）。
  - S5b 单位等价换算：Decimal 精确标度 + °C↔K 偏移，5 mg ↔ 0.005 g 等合法换算不再误报（warning 级复核项）。
  - S6 引用/公式编号：空格差异（[1,2] 与 [1, 2]）不误报。
  - S6b 保护令牌：URL/DOI/邮箱逐字保留，缺失计 failure（`segments[].protected` 同步产出）。
  - S7 术语一致：公式/参考文献段（原文保留）不参与术语判定，消除误报。
  - S9 否定极性：原文含否定词而译文完全无否定词记 warning 供人工核实。
- 可核验：`evidence` 条数上限 40 → 120；`finalize.py` 新增 output_contract 门禁（契约点名的必填字段/翻译类产物文件缺失 → `missing_information`）。
- 长文体验：SKILL.md 明确批次滑动上下文（上一批末段结尾 + 本批命中锁词）与 50% 进度 checkpoint。
- 自检：`prepare.py selftest` 新增组间调换/否定丢失/URL 丢失负例回归。
- 状态口径与失败处理与 1.2.0 一致：退出码恒 0、诚实降级、占位符语义不变。

## 1.2.0

- 文本/内嵌正文回退路径补全语义分类（标题/图注/公式/参考文献），公式与参考文献段保留原文。
- `verify.py` 术语一致率改为逐段映射口径；`evidence` 带 `id/claim/quote/locator/kind/verified` 且 verified 交叉校验原文逐字命中与关键 token 保留。
- `result_schema.json` 与脚本实际输出对齐（17 顶层字段）；`prepare.py selftest` 端到端正例 + 缺译/空输入负例。
