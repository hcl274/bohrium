# Changelog

## 1.9.0 (2026-12-01)

- 新增 `scripts/benchmark.py` + `benchmarks/`：合成双栏样张（SINGLEn/LEFTn/RIGHTn 真值标签）上量化“无栏感知基线 vs Skill”的阅读顺序倒置数、字符保留率、表格网格与公式编号检测；本地实测 baseline 12 倒置 → Skill 0 倒置（2/2 页精确顺序）。数字来自本地复跑，非平台成绩。
- 新增 `characterization.json`：方法覆盖范围（envelope）、失效模式与证据工件的机器可读记录。
- `parse_pdf.py`：
  - 修复短行（如右栏顶部的章节标题）被误并入跨栏顶流、导致左右栏串序的问题（body_start 推断不再丢弃短行）。
  - 修复通栏表格在左对齐题注下被按 gutter 限缩、网格被切碎的问题（按对侧单元格是否为长句正文判定）。
  - 修复“Table 2 lists …”类正文交叉引用句被误判为题注的问题。
  - 新增 `continued`/`cont.`/`续` 题注的跨页续表分组（行不合并）。
  - 新增乱码检测（替换/控制字符占比，逐页标注 parse.garbled）与加密 PDF 识别（parse.encrypted）。
  - `sources` 记录 PDF 的 sha256 与字节数（出处可证）。
- `finalize.py`：为通过校验的答案证据自动补 `context`（脚本回查所在 block 的原文与 bbox，非模型自述）；版本号 1.9。
- 修复 `GITHUB_URL.txt` 指向作品目录 `reading01-skill-submission/submission`。

## 1.8.0

- 参考文献仅在 `References`/`参考文献` 章节后抽取；作者-年份按悬挂缩进拆分；小字号 `R EFERENCES` 识别。
- 表格要求 `Table N`/`表 N` 题注或至少三个数值单元；`Figure` 题注不再当作表格。
- 双栏 gutter 投影法（上下半页同时空白）替代中心空隙启发式。
- 多块公式保留主表达式与全部原片段，不再清空或冒充完整 LaTeX。

## 1.7.0 及更早

- Poppler bbox 词坐标为主后端，PyMuPDF/pdfplumber 后备；页眉/页脚/页码/脚注分离侧车；300 dpi OCR 兜底；17 基础字段 result.json 与 C1–C7 校验。
