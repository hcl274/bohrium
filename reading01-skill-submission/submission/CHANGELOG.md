# Changelog

## 1.10.1 (2026-12-01)

修复（resnet.pdf 真实论文端到端测试发现，5 处）：

- `_split_cells` 空列表 IndexError 直接阻塞全流程 → 修复（此前任何含空单元格行提示的 PDF 都会崩溃）。
- 竖排侧轨词混入正文行（"Dec of networks..."）→ 排除。
- `_mark_side_rails` gap≥30 过严（本 PDF 仅 13.8pt）→ 放宽至 ≥10。
- 标题被侧轨日期 "2015" 抢占、作者为空 → 标题限 Abstract 之上并排除纯数字/email，作者行要求含字母。
- finalize `_build_evidence` 用拼接多块 caption 作 quote 永远无法逐字验证 → 改首个 caption 块并去尾连字符。

验证：resnet.pdf（12 页/1568 块）status=ok、case_status=complete、coverage 14/14、证据 55/55；selftest 双模式与 benchmark 无回归。

## 1.10.0 (2026-12-01)

真实论文端到端回归（attention.pdf，arXiv:1706.03762v7，15 页）修复：

- **首页元数据**：arXiv 旋转侧轨（arXiv 编号/分类/日期）识别为 `side_rail` 页边内容并移出正文流，不再被当成第二栏；标题 "Attention Is All You Need"、8 位作者、单位/邮箱与完整摘要（以 "The dominant sequence transduction models ..." 开头）恢复正确顺序与覆盖（作者/单位覆盖由 12/14 提升为全量）。
- **表格**：网格重建改为“最完整行模板 + 最近列心分配”（上限 24 列，模板行读起来像正文时退回词心聚类）；宽标签单元格整格保留并标注 span。Table 3（Model Variations，13 列）网格恢复；Table 1/2/4 与 selftest 表格不回归。
- **章节**：先语义分类再标记页边，页底章节标题（"3 Model Architecture"、"3.2 Attention"、"3.4 Embeddings and Softmax"、"5.4 Regularization"、"6.2 Model Variations"）不再被脚注启发式吞掉；`[n]` 后接逗号/句号的正文续行（"[10], consuming ..."）不再误判脚注。
- **公式**：普通句子（含 β/∈/= 的整行正文）不再误判为公式——收紧为“居中几何边距 + 数学调用 sin(/max(/... 或罕见符号 + 词数上限”；同一视觉基线拆开的公式片段（P E、(pos,2i)、= sin(...)）自动合并检出。attention.pdf 上 7 条公式全部为真（编号 (1)(2)(3) 配对；本版 PDF 未打印 (4)(5) 编号，两条位置编码公式按无编号公式如实记录，不编造编号）。
- **参考文献**：附录标题（渲染为 "Attention Visualizations"）正确结束参考文献章节；附录插图内部短标签不再混入参考文献。40 条参考文献 [1]–[40] 全部为真实条目。
- **产物**：`artifacts` 按解析后真实路径去重，同一文件不再以两种路径写法重复列出。
- 版本号 1.10.0（SKILL.md / README / characterization.json / finalize 运行时版本）。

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
