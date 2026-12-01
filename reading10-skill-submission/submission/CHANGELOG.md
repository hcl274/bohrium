# Changelog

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
