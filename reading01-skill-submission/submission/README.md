# scientific-pdf-evidence-extractor

面向“阅读01｜文献文档解析”的科研 PDF 解析 Skill（v1.11.0）。核心交付是**答完题的 `result.json`**、可回查的全文/页边侧车和带页码的结构清单。本包不含官方案例、答案、得分或反馈；`characterization.json` 是本包自带的可复现自查材料，`docs/usage-gain.md` 给出真实案例的“裸 pdftotext 基线 vs 本包”量化对照。

## 安装与依赖

主路径只需 Python 3 标准库与 Poppler（`pdfinfo`、`pdftotext`、`pdftoppm`）。`pdftotext -bbox` 是默认后端；PyMuPDF、pdfplumber 仅在 Poppler 无文本时后备。扫描件 OCR 需要 tesseract 和相应语言包（OCR 块带 `ocr:true`，与原生文字分离存储，正文 dump 加 [OCR 页面] 标记）。

```bash
export SKILL_ROOT=/skills/weekly-skill
python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" run              # 全量解析
python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" run --pages 1-8 # 解析预算：只解析物理页 1-8
# Agent 读取 task.md、extracted_text.md 和 parsed.json，复核 changes 待复核项，写合同答案与证据。
python3 -B "$SKILL_ROOT/scripts/finalize.py"
```

`--pages SPEC`（如 `1-8`、`2,5-9`）与 `--max-pages N` 按题目页码范围解析，省下请求留给作答；页码为物理页，全文档页数仍保留在 `source.pages`/`parse.pages`，证据页码校验不受影响。Harbor 默认目录为 `/input`、`/app/work`、`/app/output`；本地可用 `WEEKLY_INPUT_DIR`、`WEEKLY_WORK_DIR`、`WEEKLY_OUTPUT_DIR` 隔离。

## 输出

- `result.json`：保留 17 个基础字段，并增加 `parse`、`case_status`；合同答案在 `primary_result` 和结果根各有一份，系统字段不被覆盖。
- `primary_result.document_structure`：标题、作者、单位、摘要、章节、表、图、公式、参考文献、脚注、页眉页脚及页码的紧凑清单，直接对应“完整性”检查。
- `primary_result.document`：完整块序列、阅读顺序、栏号与 bbox、表格网格、图注、公式片段、参考文献和 chrome 计数；正文不按节截断。
- `extracted_text.md` / `extracted_chrome.md`：视觉顺序正文，以及页眉、页脚、页码和脚注侧车。
- 表格保留 caption、等长 `rows` 与平行 `cells` 网格（空单元格语义：文本=内容、`""`=有框无文本、`null`=该行无此单元格，几何推断见 `cell_semantics`）、跨页续表页码与关系；公式保留编号（无编号展示公式 number=None 且 `unlabeled:true`）、主表达式 `text/normalized_text`、全部原片段 `raw_text` 和逐片段 `components`。多块公式不再清空主表达式，也不把拼接结果冒充完整 LaTeX。
- `evidence`：每条答案有 `field/page/quote/locator/kind`；`finalize.py` 回查原 block、数字来源、派生算术和表格单元格，并为验证通过的 quote 补脚本回查的 `context`（所在 block 原文与 bbox）。未报告答案使用显式 `absence` 证据，不用空值冒充完成。
- `changes`：解析异常项（乱码页、OCR 兜底、表格几何重建/span 推断、公式符号修复、重叠文本去重、原生库后备）列为 `pending_review`，由 Agent 复审后置 `confirmed`/`corrected`/`dismissed`。
- `verification`：C1–C8 逐项报告 quote/页码、核心产物、合同与根镜像、结构诊断、答案证据、数字溯源、表格一致性、change_log 复核。
- 状态分离：`parse.status` 表示文档是否读出；`case_status` 表示合同是否答完且证据是否通过；顶层 `status` 是二者的保守组合。通用 14 类结构缺口只是诊断，不因原文没有公式或表格而误判整题失败。

## 方法

Poppler bbox 提供词坐标；脚本检测双栏 gutter 并按视觉顺序重排，隔离全宽前置内容和重复页边文本，识别章节、表格网格、图注、独立公式编号、脚注与参考文献续行。v1.8 起，参考文献只在 `References`/`参考文献` 章节之后抽取；正文中的 `[16]` 引用不再误判为参考文献条目。作者-年份格式按悬挂缩进拆分；小字号 `R EFERENCES` 也能识别。表格必须有 `Table N`/`表 N` 题注，或至少三个数值单元组成的网格；`Figure` 题注、作者栏和正文段落不再当作表格。扫描页在无文字层时走 300 dpi OCR，逐页记录失败。复杂嵌套表头、图片表、三栏以上版式和混合扫描页仍需渲染复核，不保证完全恢复。

v1.9 新增：短行（右栏顶部章节标题）不再被并入跨栏顶流；通栏表格在左对齐题注下不再被按栏切碎（按对侧单元格是否为长句正文判定）；`Table 2 lists …` 类交叉引用句不再误判为题注；`continued`/`cont.`/`续` 题注按基号分组跨页续表（行不合并）；替换/控制字符占比 ≥3% 时标注 `parse.garbled`，加密 PDF 标注 `parse.encrypted`；`sources` 记录 PDF sha256 与字节数；`finalize.py` 为验证通过的答案证据补脚本回查的 `context`。

v1.10 新增（真实论文端到端回归修复）：arXiv 首页旋转元数据侧轨识别为 `side_rail` 页边内容，不再伪装成第二栏（标题/作者/摘要顺序恢复）；页底章节标题不再被脚注启发式吞掉（先语义分类后标记页边，标题/参考文献结构上排除出脚注）；`[n]` 后接逗号/句号的正文续行不再误判脚注；表格网格重建改为“最完整行模板 + 最近列心分配”，宽标签单元格整格保留并标注 span（Table 3 的 13 列网格恢复）；公式检测收紧（居中几何 + 数学调用 + 词数上限，普通句子不再误判），同一视觉基线拆开的公式片段（如 P E (pos,2i) = sin(...)）合并检出；附录标题（如 "Attention Visualizations"）正确结束参考文献章节，附录插图内部短标签不再混入参考文献；`artifacts` 按解析后真实路径去重，同一文件不再以两种写法重复列出。

v1.10.3 新增（gpt3.pdf 75 页真实论文回归修复）：作者列表全量保留（31 位作者不再截断，1200 字符宽松上限）；字母编号附录标题 "A Details of …" – "H …" 识别为章节（TOC 同名列靠字号/页码伴随块排除，不重复计数）；≥3 位数字开头的句子式伪标题（"1633. He learned …"）不再误判；表格/图题注支持字母编号（"Table C.1: …"、"Figure G.20: …"），带子编号的交叉引用句（"Table 2.1 shows …"）不再误判为题注而冒号后动词开头的真题注保留；无墨迹的附录文本框图输出 bbox=null 的 caption-only 图条目（`kind` 标注，不虚构图像）；未被认领的 Table 题注经“首单元格短行 run”救援重建网格（Table 6.2 右侧长词表整格保留）。

v1.10.4 新增（lora.pdf 26 页 arXiv:2106.09685v2 真实论文回归修复）：表格行/单元格永不升级为章节（分类前按短单元格垂直 run 标记 `table_run`，"Method" 表头与 "1.7 M" 数据单元格不再成伪标题，正文真标题与字母附录标题受保护）；标题按“最上方最大字号行 + 紧随续行”重建，字母间距链先归一（"L O RA:"→"LORA:"、"L AN -"+"GUAGE …"→"LANGUAGE …"），大小写由正文语料恢复（"LORA"→"LoRA"），首页混合版式两行标题完整合并；作者区以 Abstract 标题为界（"A BSTRUCT" 经同一归一化识别），邮箱/"(Version 2)"/摘要正文不再混入 authors，摘要字段恢复；字母附录标题 "A L ARGE L ANGUAGE M ODELS …" 在参考文献区内正确结束 refs（H "L OW -R ANK" 同样识别，A–H 共 8 个）；多面板图按 "Figure N:" 题注合并为单条（bbox 取并集，panel_count 标注），无题注墨迹碎片不再作为图条目输出，首页右栏图注与左栏正文融合块按宽间距切分（Figure 1 恢复，8 幅图全部带题注）。

v1.10.8 修复（dropout.pdf 自测发现，6 处）：Science 式 "References and Notes" 参考文献章节与 "N. " 编号条目识别（20 条全量）；无 Abstract 标题页的 authors/abstract 分段（5 位作者与摘要恢复，摘要正文不再混入作者）；字母附录 "E ImageNet" 单标题与 "A Experiments on MNIST" 字距粘连修复（A–H 8 个全量）；希腊字母公式碎片不再成伪标题/伪表格（"1 + α X" 标题、LRN 伪表格均去除）；底部页码按块中心入侧车（18 个页码不再混入正文）。

v1.10.7 修复（faster-rcnn.pdf 自测发现，3 处）：① `_is_heading_text` 把 `N. `（数字+句点+空格）开头的长句流脚注一并拒绝为标题（此前只挡 `N ` 空格标记），脚注回到 `footnotes`/`extracted_chrome.md`；② `_record_parse_change` 不再每次丢弃既有 parse.anomaly 条目（改为 `parse()` 开头统一清空、函数内只追加），一次解析的表格/span/公式异常全部进 change_log；③ finalize 章节结构证据改引逐字源块（字母间距标题不再 C1 必失败）。其余同 v1.10.6。

v1.10.6 新增：`--pages/--max-pages` 解析预算（按题目物理页码范围解析，省请求留给作答，`parse.page_scope` 记录范围、证据页码校验仍按全文档）；页眉页脚判定参数化（外缘 8% 高度带且同文重复 ≥2 页才标记，标记保留坐标不删块）；表格空单元格语义（`cells` 与 `rows` 平行：文本/`""`有框无文本/`null` 无此单元格）；重叠文本去重（同位置同文本重复词只保留一次）与 OCR/原生文字分离（`ocr:true` 标记 + 正文 [OCR 页面] 标记，重复图片放置只识别一次）；解析异常项进 `changes` 待复核（模型复审 change_log，C8 报告复核进度）；精简包体（删除 build_deck/render_preview/benchmark 与 benchmarks/）；`docs/usage-gain.md` 真实案例量化对照。

v1.10.5 新增（bert.pdf arXiv:1810.04805 16 页真实论文回归修复）：参考文献结束启发式不再被条目作者行触发（逗号连接的 Title-Case 姓名串不是标题，非字母编号候选须为 ≤8 词单短语 Title-Case，显式 "Appendix for …" 页眉结束 refs 但不生成伪章节），双栏参考文献按各自栏内悬挂缩进拆条目（56 条全量）；数字+空格开头的脚注续行与 "N." 开头的 FAQ 条目不再成伪标题（长句小写流/句末标点/Question-Answer 前缀守卫），gpt3 的 59 字符真标题受保护；字母附录标题字号阈值 1.15×→1.08×（bert A/B/C 恢复，A 由 refs 区字母标题规则识别）；居中两行标题按页心对齐合并，页一无逗号粘连姓名按 Title-Case 对拆分（4 位作者分离）；跨栏且题注侵入对方表格纵段的双表 run 按 gutter 拆分并各挂各的题注（bert Table 2 恢复），无题注表格要求 ≥75% 非空单元格（Figure 3 碎片网格 T15-2 去除，resnet 输出表与 gpt3 目录网格保留）。

## 自检与对照基准

```bash
python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" selftest
R01_FORCE_PDFTOTEXT=1 python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" selftest
```

v1.11.0 新增：稀疏右栏不再吸走栏沟（带内平衡分割 + 两侧 ≥4 词实列文本行守卫，单栏作者栅格/全宽表格不伪装双栏）；无编号展示公式提取（`unlabeled` 标志）；同基线散文+表格行的表注栏侧向救援（GloVe Table 2 恢复）；参考文献区内图注续行不再混入 references、表格格不冒充引文条目（faster-rcnn 参考文献 37→39）。selftest 新增 4 项对应夹具，双模式 pass。

`selftest` 覆盖双栏阅读顺序、2 列表格网格（含空单元格语义）、公式编号、`--pages` 解析预算、17 基础字段正反例与来源 sha256 记录。真实案例的量化对照见 `docs/usage-gain.md`（gpt3.pdf 75 页实测：证据覆盖率、关键答案字符串命中、页眉页脚分离、表格结构、解析预算）；方法边界与失效模式见 `characterization.json`。二者均可随时复跑，数字不是平台正式案例成绩。

`GITHUB_URL.txt` 原样保留；许可证 MIT。版本历史见 `CHANGELOG.md`。
