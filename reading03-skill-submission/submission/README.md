# paper-to-bilingual-translation

把科研文献翻译成**段落级、可核验的中英双语对照**（英译中/中译英自动识别方向），附带可执行的术语表与机械核验，而不是只给大意或改写。

## 解决什么问题

文献翻译的高频失败点，本 Skill 用脚本固定住：

1. **术语漂移**——术语表只写在提示里没人执行。本 Skill 用 `glossary.json` 锁定译名，`verify.py` 逐段映射回扫一致率；没有原文逐字 quote 的术语不允许锁定；案例自带术语表（`case.json` 的 `glossary`/`terms`/`术语表`）以 `case_provided` 最高优先级自动锁定合并。
2. **跨页跨栏漏段/重复**——`prepare.py` 先做双栏阅读顺序纠正，再按稳定段号切段；段号与原文一一对应，逐段续译不跳号，批次间携带滑动上下文与命中锁词；每段落 `source_hash` 账本指纹，finalize 校验译文条目 hash 与源段一致（错段/旧版源文 → 硬失败）。
3. **润色改数字/单位/引用**——**译前遮蔽 + 译后核验双保险**：`prepare.py` 先把数字/单位/公式编号 `(N)`/引用标记 `[N]`/作者-年引用 `(Dai & Le, 2015; …)`/专名/URL/邮箱替换为 `⟪Pn⟫` 占位符（`mask_map` 逐项记账），agent 只译文字、占位符原样保留，`finalize.py` 逐字回填并核对数量守恒（缺占位符 = 硬失败）；译文不使用占位符时旧路径兜底——`verify.py` 机械比对数字（千分位归一化不误报）、单位（等价换算如 5 mg ↔ 0.005 g、25 °C ↔ 298.15 K 不误报）、`[N]` 引用、`(N)` 公式编号、URL/DOI/邮箱保护令牌，只回改 fail 的段。
4. **组间数值调换**——"Group A 12.4% / Group B 8.1%"被对调时，数字守恒检查会漏过；S4b 按"标签+数值"对逐标签核对窗口内数值，检出调换计 failure。
5. **漏译/扩写与语气漂移**——S12 长度比（方向感知：en2zh 越出 0.2–1.5、zh2en 越出 0.45–3.5 → warning）；S13 hedge（may/might/could/… vs 可能/也许/…）与否定词双语计数比对（差 ≥3/≥4 → warning）；S9 否定极性完全丢失给 `negation_unverified` 提示。
6. **否定极性丢失**——"did not significantly improve"译成"显著改善"时，S9 给出 `negation_unverified` 提示供人工核实。

## 方法（7 步）

盘点（含方向检测/保护令牌/⟪Pn⟫ 遮蔽/案例术语表合并）→ 切段 → 建术语表 → 逐段翻译（只译占位符外文字、占位符原样保留、逐段带 `source_hash`、含译法依据、滑动上下文、50% checkpoint）→ 机械核验（S4–S13）→ 只改 fail 的段 → 无条件 finalize（占位符回填 + 守恒门禁 + source_hash 门禁 + output_contract 门禁）。

## 依赖

纯 Python 标准库即可运行；按优先级回退使用以下任一 PDF 工具：

1. PyMuPDF（`pymupdf` 或 `fitz`，推荐）
2. pdfplumber
3. `pdftotext -bbox`（poppler-utils）
4. `pdftotext -layout`（poppler-utils）

TXT/DOCX/HTML 或 `case.json` 内嵌正文无需任何第三方依赖（DOCX 用标准库 `zipfile` 读 `word/document.xml`）。

## 输入 / 输出

- 输入：`/input/`（`case.json`、`task.md`、PDF/TXT/DOCX/HTML 或内嵌正文）
- 输出：`/app/output/`
  - `translation.md` 段号 + 类型 + 原文 + 译文（占位符已回填）+ 依据（按翻译方向使用中/英标注）
  - `glossary.csv` 源词 / 锁定译名 / 状态 / 证据段号 / quote
  - `extracted_text.md` 带段号与页码的原文底稿（证据匹配用）
  - `result.json` 17 字段结构化结果（`evidence` 带 `id/claim/quote/locator/kind/verified`；`missing_information` 列必填字段缺口）

译文键：英译中写 `zh`；中译英可写 `target`（两键脚本均兼容，`prepare.py` 的 `meta.direction` 决定 translation.md 标注语言）。

## 调用步骤

```bash
python3 scripts/prepare.py run     # 解析+切段+方向检测+保护令牌+⟪Pn⟫遮蔽+source_hash+案例术语表合并
# 读 work/segments.json（text/masked_text/mask_map/source_hash）、work/glossary.json；
# 翻译 masked_text（占位符原样保留），逐段带 source_hash、写 basis，写 work/translations.json
python3 scripts/verify.py          # 机械核验（S4-S13）
# 仅重译 failed_segments，再 verify
python3 scripts/finalize.py        # 占位符回填+守恒门禁+source_hash 门禁+output_contract 门禁
python3 scripts/prepare.py selftest  # 端到端 + 缺译/组间调换/否定丢失/遮蔽往返/占位符丢失/哈希错段/DOCX 负例回归（不触碰 /input）
```

## 限制与失败处理

- 数学公式、参考文献条目保留原文（学界惯例），不作为"未译"；正文中的 `[N]`、`(N)` 编号、URL/DOI/邮箱必须保留。
- 译前遮蔽是机械启发式：数字/单位/引用/公式编号全量遮蔽；专名只遮蔽含数字字母串、驼峰/中位大写与全大写缩写（句首专名同样遮蔽，普通句首词不命中形状规则），漏遮蔽的专名由译后核验兜底。
- DOCX 仅支持纯文本段落（`w:p`/`w:t`）：表格内文字、文本框、图片/公式对象不提取（记 `degradations`），复杂版面请先转 PDF/TXT。
- 扫描件无文本层：标注 `degradation` 且 `status=failed`，不伪造文字（环境提供 OCR 工具时先 OCR）。
- PDF 加密/损坏致 0 段：仍输出合法 17 字段 `result.json`，`errors[]` 记录原因。
- 占位符语义分开：`〔待补:…〕`未做 / `〔未译:…〕`脚本占位 / `〔存疑:…〕`已译不确信 / `⟪Pn⟫` 译前遮蔽（缺一个 = 硬失败）。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。

## 效果对比

见 `docs/usage-gain.md`（无 skill 基线 vs 本包：翻译篡改率/漏段率，真实材料实测数字）。

## 变更记录

见 `CHANGELOG.md`。
