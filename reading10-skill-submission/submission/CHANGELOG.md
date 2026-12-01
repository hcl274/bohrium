# Changelog

## 1.3.2 (2026-12-01)

修复（真实论文 attention.pdf 端到端测试发现，回归均通过 selftest 与真实论文全流程）：

- **标题误切（小写残句当章节）**：`_is_heading` 对关键词标题（Abstract/Results/…）增加标题形态判据（首字符大写或中文、无句末标点、≤8 词、除短功能词外 Title Case）；断行残句 "results to the base model." 不再成为章节、不再计核心。被拒绝的可疑行（含残句、疑似自定义标题）统一写入 `heading_uncertainty`（带 `reason`，全文扫描 + 去重，此前只扫每节首块且常为空）。`_CORE_HEADING` 增补 Training/Attention/Model/Architecture，与 task.md 的核心章节清单对齐。
- **pdftotext -layout 回退段落退化**：回退块保留左缘缩进（x0）、行尾（x1）、空行信号（blank_before）与 layout 标记；段落切分 = 块间距 + 空行 + 缩进增加（≥4 字符，公式行/续行提示不触发）。attention.pdf 回退路径段落锚点从 1 节 1 段提升为 157 段（anchor_map 157 条）。
- **artifacts.path 相对路径**：改为从环境输出目录派生绝对路径（`out_dir.resolve()`），selftest 增加绝对路径断言。
- **document.title 误取版权行**：新增标题候选打分——fitz 路径取首页最大字号行，回退路径取 Abstract 标题前居中标题形态行；过滤 permission/reproduce/arXiv/@/∗ 等版权与作者行。attention.pdf 标题由版权行修正为 "Attention Is All You Need"。
- **C5 数值集字符串排序 + 40 项截断误报**：原文数值集改为文档级全集（含标题/表格/脚注行）、按数值排序、不设上限；笔记数值按数值相等（6.0 = 6）匹配。真实脚注值 6.0/9.5 不再误报（此前分别误报为 0.6 的位数颠倒与未核验数值）；位数颠倒检测保留。
- 其他：selftest 新增 5 组回归单测（标题判别/heading_uncertainty/回退段落切分/标题选取/C5 数值集），全部通过；`result.json.runtime.script_versions.notes` 同步 1.3.2。

## 1.3.1 (2026-12-01)

修复（真实论文端到端测试发现）：

- PDF 主路径崩溃：`_finalize_section` 中 `last_y1` 初始化后从未更新，任何 PDF 的文本块循环必抛 TypeError（selftest 未覆盖 PDF 输入故未暴露）。修复为 `last_y1 is None or` 守卫 + 循环末尾更新。修复后 attention.pdf（15 页）全流程 status=ok、C1/C2 34/34、覆盖 1.0。

## 1.3.0 (2026-12-01)

新增（对照评分维度「实际效果 / 可靠体验 / 创新增益」）：

- **段落级确定性锚点**：`extract` 为每段生成 `P{页}-S{节}-Para{段}` 锚点，带精确 char 区间与 12 位 sha256 前缀，写入 `extraction_index.json.anchor_map`；C2 校验段落锚点必须命中且页号一致。
- **图表锚点**：抽取全文 `Fig./Table/Eq/图/表` 引用至 `float_refs`；锚点引用不存在的图表判 `not_found`。
- **双栏阅读顺序纠正**：PyMuPDF 块级保守启发式（≥3 块/栏且无跨栏块才重排），`meta.two_column_pages` 记录纠正页数；pdftotext 回退路径无法可靠纠栏时写 degradation。
- **DOCX/TEX 输入**：DOCX 用纯标准库（zipfile+XML）解析并保留 WordML 标题层级（Heading1→`#`）；TEX 按纯文本处理。
- **task.md 任务捕获**：任务文本写入索引并由 `show` 呈现，写笔记时按题目问题边界逐项覆盖。
- **C4 知识点去重预警**：同概念条目列入 `verification.warnings`，提示合并或用 `aliases`。
- **C5 数值保真预警**：笔记数值不在原文数值集时预警；与原文数值构成位数颠倒（如 41.2 vs 14.2）升为 `critical_review`。
- **C6 出处归属预警**：标 `author_work` 却带引用标记（`[12]`/`et al.`）的证据/知识点预警，防他引冒充本文发现。
- **output_contract 合规门禁**：`finalize` 核对契约必填字段（JSON-Schema `required` 列表）与路径类键对应产物；不通过时 `ok` 降级 `partial` 并写入 `uncertainty` 与 `verification.contract_check`。
- **query 回退**：knowledge.jsonl 无命中时自动回退检索 notes.md。
- **其他修复**：extract 重复运行 sources 去重；编号标题判据收紧（防 "5 mM NaCl" 误切章）；`runtime.requests` 支持 `WEEKLY_REQUESTS` 环境变量回填；selftest 覆盖 DOCX/双栏/段落锚点/Fig 锚点/契约门禁。

## 1.2.0

- 单脚本多子命令流水线（extract/show/check/query/finalize/selftest）；C1 quote 逐字、C2 锚点、C3 六字段机械校验；分批 part_N.json 断点续写；17 字段 result.json 与自洽状态判定。
