# Changelog

## 1.11.1 (2026-12-03)

第 7 轮新论文自测（rcnn.pdf，R-CNN，arXiv:1311.2524v5，21 页双栏、含公式/图/表/参考文献）：

- **编号公式 (5) 漏检**：`classify_blocks` 的 formula_group 分支只拿合并文本（编号被拼到碎片后）判公式，argmin 多行公式 (5) 因编号不在行尾、碎片把 token 数顶到 18 以上而漏检。现同时用主行文本再判一次 `_looks_like_formula`，嵌入编号的公式（"…k ŵ k 2 . (5)"）恢复；`_extract_formulas` 对有编号公式的 `text`/`normalized_text` 改用干净主行（碎片仍在 raw_text/components），rcnn formulas 8→9（编号 (1)–(9) 全量）。
- **页首作者/单位污染**：`_extract_title_meta` 把 "Tech report (v5)" 横幅与 "UC Berkeley" 误入 authors、且花括号邮箱行在回退段误入 affiliations。现跳过 Tech/Technical report 横幅、`_AFFIL_KEYWORDS` 增加 Berkeley、回退段排除含 `@` 的 `{...}` 联系方式，rcnn authors 精确为 4 名、affiliations="UC Berkeley"。
- **图内检测标签冒充表注/表**：`table 0.53`/`person 0.85` 等 Figure 10/11 检测标签被 `_CAPTION_RE`（`\d+` 命中 "0"）当成 Table 0 表注，重建出 3 张伪表。`_CAPTION_RE`/`_TABLE_CAPTION_RE`/`_caption_line_start`/`_attach_caption`/`_mark_figure_labels`/`_extract_figures` 的图/表编号改为 `[1-9]\d*`（真表注无 Table 0），rcnn tables 11→8（Table 1–8 全量、伪表清零）。
- **章节标题与 run-in 子标题粘连**：`_heading_continuation` 把 "Supervised pre-training. We discriminatively pre-trained…" 整块当标题续行。现拒绝句中标点+空格再接文本的续行（真标题续行无句内断句），"2.3. Training"、"3.2. Ablation studies" 恢复干净。
- **单级章节标题被句流守卫误拒**：`_is_heading_text` 的 `N. `（数字+点）分支用 >50% 小写词首把 "3. Visualization, ablation, and modes of error"（arXiv 句首大小写标题）误判为脚注。现数字+点分支改用从句提示（有限动词/从句连词）+URL+句末标点判定，名词短语标题保留、faster-rcnn "N. " 脚注（Since/Considering/"Region" is/http）仍拒绝。

验证：rcnn.pdf 全量重跑 title/4 作者/UC Berkeley/摘要/9 编号公式（无编号展示公式原文即无）/43 参考文献/12 图/8 表逐项对照 rcnn.txt；双栏阅读顺序（第 1/3 页左栏→右栏）正确；页眉 0/页脚 0/页码 21 页/page-1 arXiv 侧栏 5 块入侧车；`--pages 1-3` 冒烟通过（page_scope=[1,2,3]、total_pages=21）。gpt3.pdf 回归 title/authors(31)/22 表/89 图/143 refs 不变；faster-rcnn.pdf 回归 sections 14、无 "N. " 脚注冒充标题；selftest 双模式 pass。遗留：Figure 1 步骤标签（"1. Input 2. Extract region"等）与 Figure 6 图例（"20 Oth"）仍误入 sections（图内标签识别既有限制）；宽表 bbox 重建列聚类把多列合并为较少列（Table 1 21 列→6 列，数值保留、列边界为几何推断）。

## 1.11.0 (2026-12-03)

四项结构性修复 + selftest 对应夹具（合成 PDF 含无编号展示公式、右栏内联表与左栏散文同基线、双栏参考文献）：

- **稀疏右栏不再吸走栏沟（双栏阅读顺序）**：`_word_gutter`/`_detect_column_split` 原版取白带的带中心，稀疏右栏（合成样张第 1 页、faster-rcnn 参考文献页 14）与真栏沟连成一条宽带后带中心落在右栏内部。现在每个候选带内逐点扫描，取两侧词/块质量最平衡的分割（平衡度优先、窗口白度为平局裁判）；分割两侧还须各有 ≥2 条 ≥4 词的实列文本行（整条在侧，或左右融合行在该处留 ≥8pt 真沟）且纵向跨度 ≥60pt——单栏页的居中作者/摘要全宽行与全宽表格的单元格栅格（gpt3 第 1 页/附录页）不再伪装成双栏。selftest `two_column_reading_order` 与新增 `sparse_column_gutter_ok` 通过；gpt3 摘要 1835 字符完整恢复。
- **无编号展示公式提取**：`_looks_like_formula` 新增 unlabeled 分支（自占一行、居中、含 `=`/花括号或 ∑∫∏√ 等，且 `=` 不在行尾、非全小写散文、含数字/大写/数学字形/LaTeX 命令）；`_extract_formulas` 与 `finalize.py` 输出 `unlabeled` 标志，无编号公式 number=None。GloVe 软最大目标式（p2）恢复；gpt3 无伪公式（仍为基线 2 条）；新增 `unlabeled_formula_detected` 夹具。
- **同基线散文+表格行的侧向救援**：`_detect_tables_bbox` 当常规 `_rescue_run` 因整行跨栏单元格过长失败、且表注带栏侧时，调用新增 `_rescue_run_sided`：只用表注所在栏的词重建 run（`_sided_cells_short` 放宽到首格 ≤8 词/全格 ≤40 字符/至少一格 ≤3 词），候选组须含 ≥2 条多格行并优先取表注下方的组。GloVe Table 2（15×2，含 WRRBM+BoW 行 10.77%）完整恢复，tables 2→3；新增 `mixed_baseline_table_rescued` 夹具。
- **参考文献区图注续行与表格单元格**：`classify_blocks` 在 in_refs 区内用 `_tight_caption_continuation` 预标紧邻图注续行（垂直 −2..8pt、x0 齐平 ≤4pt 或中心差 ≤35pt，句号结尾要求更紧），caption join 吸收这些块并在句号断点后补齐 caption_full——faster-rcnn 第 13 页 Figure 6 图注续行不再混入 references；`_extract_references` 丢弃落在已提取表格 bbox 内的块（表格格不冒充引文条目），[36]–[39] 独立成条、references 37→39；新增 `references_complete` 夹具（[1]–[4] 各成条目）。

验证：gpt3.pdf 31 作者/22 表/89 图/143 参考文献/2 公式/58 章节不变；squeezenet.pdf 2/3/3/50/0/19 不变；faster-rcnn.pdf references 37→39（[36]–[39] 独立）；glove.pdf tables 2→3（Table 2 恢复）。selftest 双模式 pass（含 4 项新夹具）。

## 1.10.11 (2026-12-03)

新论文自测修复（squeezenet.pdf，SqueezeNet，ICLR 2017 单栏小论文 13 页、0.9MB）：

- **标题首行同基线拆块丢失**：`_extract_title_meta` 原来只合并“正下方续行”，同一视觉基线被宽间距拆成两块的首行（"S QUEEZE N ET :" | "A LEX N ET - LEVEL ACCURACY WITH"）只取左块，"AlexNet-Level Accuracy With" 整段丢失。现同基线（y 中心差 ≤ 0.5×行高+3pt）且紧邻的标题块并入当前行。
- **camelCase 词被字距拆成两词**：SqueezeNet/AlexNet 的小型大写加字距被提取为 "S QUEEZE N ET"/"A LEX N ET"。`_collapse_letterspacing` 只处理“孤立字母+词”，不处理“字母+词+字母+词”。新增 `_rejoin_split_camelcase`：仅当正文语料存在连写词（"SqueezeNet"）时才把 "SQUEEZE NET"→"SQUEEZENET"，真两词短语（"RELATED WORK"、"THE FIRE MODULE"）正文无连写、保持分开；标题与章节标签都走此回接。
- **标题自身块污染大小写语料**：`_title_case_from_body` 之前把第 1 页全部块（含标题自身）当语料，全大写的 "MODEL SIZE" 自匹配导致 "SIZE" 保持大写。现排除标题块 id，"50 X FEWER ... <0.5MB MODEL SIZE" 正确恢复为 "50x Fewer ... Model Size"；并归一 "50 X"→"50x"、去除标题冒号前空格。
- **非字距续行被错误 collapse**："50 X FEWER PARAMETERS" 中孤立 "X" 是倍数符号，`_collapse_letterspacing` 会把 "X FEWER" 粘成 "XFEWER"。标题续行以数字开头时不再做字距 collapse（字距标题行如 "L AN -" 不受影响）。
- **标题续行误判为章节、Abstract 误判为章节、子标题被吸收为续行**：`_build_sections` 现跳过第 1 页 Abstract 上方的标题行与字距 Abstract 标题（"A BSTRUCT"/"A BABSTRACT"）；`_heading_continuation` 拒绝把下一个编号/字母章节标题（"2.1 MODEL COMPRESSION"）当成上一标题的续行，"2 RELATED WORK 2.1 MODEL COMPRESSION" 合并消失。
- **邮件行混入 affiliations**：花括号多地址行（"{a, b, c}@x.edu" 含逗号）此前绕过单行邮箱守卫进 affiliations；现含 `@域名` 且以 `{` 开头即判为联系方式跳过，affiliations 只留 "1 DeepScale∗ & UC Berkeley 2 Stanford University"。
- **pdftotext -bbox XML 实体未还原**：词文本里的 `&lt;`/`&amp;` 现经 `html.unescape` 还原，"<0.5MB"、"& UC Berkeley" 逐字保留。
- **finalize 重跑保留陈旧结构证据**：旧 result.json 里 `source=finalize.structure` 的自动结构证据在改版重跑后未刷新，被删章节/旧引文仍参与 C1 校验并误判失败。现仅保留 Agent 手写证据，结构证据每次由当前 parsed.json 重建。

验证：squeezenet.pdf 全量重跑 title "SqueezeNet: AlexNet-Level Accuracy with 50x Fewer Parameters and <0.5MB Model Size"/6 作者/摘要/19 章节（1–7+2.x–5.x+References）/3 表（Table 1 22×12、Table 2 14×7、Table 3 4×4 数值逐项一致，总参 1,248,424/421,098）/3 图/50 参考文献（首 Ashraf、尾 Zhang）逐项对照 squeezenet.txt；页眉 13 页、页码 13 页、page-1 side_rail 入侧车；`--pages 1-3` 冒烟通过（page_scope=[1,2,3]、total_pages=13、title 不变）。gpt3.pdf 回归 title/authors(31)/22 表/89 图/143 refs 不变；selftest 双模式 pass（`two_column_reading_order` 仍为 false，既有限制见 1.10.7）。

## 1.10.10 (2026-12-03)

新论文自测修复（wgan.pdf，Wasserstein GAN，arXiv:1701.07875v3，32 页单栏 LaTeX 版式、大量编号公式）：

- **编号/字母章节标题与主体被 pdftotext 拆成两块**：`classify_blocks` 新增同基线前缀缝合——裸节号（"2"/"3"/"4"）或附录字母（"A"–"H"）与紧随的同基线 Title-Case 标题块合并为 "2 Different Distances"/"A Why Wasserstein is indeed weak"。编号章节 2/3/4 与 A–F 附录全部恢复；此前 "A" 被拆开后 `_lettered_appendix_heading` 无法结束参考文献区，导致附录整段被吞成 ref（references 98、Figure 8–14 图注混入），现 references=25、附录公式 (5)(6)(7) 回到 formulas。
- **附录标题正则/大写词规则放宽**：`_APPENDIX_HEADING_RE` 允许首词连字符/撇号（"Energy-based"、"Generator's"）；`_lettered_appendix_heading` 单大写首词即够（"Assumption definitions"、"Proofs of things"、"Sheets of samples"），字体 1.08× 与 TOC 伴生守卫仍挡普通散文。
- **无 Abstract 标题页的摘要回退不再吞节号/正文**：`_extract_title_meta` 回退段排除裸节号/字母块，且元数据带与首个正文块之间若已有 heading 则不提取摘要。wgan 无摘要（标题带后直接 "1 Introduction"），abstract 由 "1" 修正为 ""。
- **底部居中页码漏进正文**：`mark_chrome` 新增下带居中页码判定（文本=物理页号 + 水平居中 + y 中心 ≥0.80h）；wgan 页码 y0=689/792pt（约 12.5% 离底）全部入 `extracted_chrome.md`，正文不再混入 1–29 独立行（30–32 为整页图样张，文本层无页码）。
- **编号公式两项修正**：`_extract_formulas` 行尾 "(N)" 判定加 `(?<![A-Za-z0-9])` 负向断言，`log(3)` 不再冒充公式 (3)；式号配对接受无等号的最大化式（含 −/∼ 字形）——式 (3) `max E x∼P r [f w (x)] − E z∼p(z) [f w (g θ (z)]` 恢复，编号公式 (1)–(7) 全量。
- **交叉引用句不再成图注**：`_is_caption_text` 的动词语排除加 `plots?`，"Figure 3 plots the evolution…" 不再输出为 caption-only 图，figures 15→14。
- **"0." 行首伪标题**：`_is_heading_text` 拒绝 `^0[.)]\s`（"…→ 0. Finally, we conclude" 的断行续句），sections 去掉伪标题 "0. Finally, we conclude"。

验证：wgan.pdf 全量重跑 title "Wasserstein GAN"/3 作者/摘要空（原文无摘要）/17 章节（1–6+4.1–4.3+Acknowledgments+References+A–F）/编号公式 (1)–(7)/25 参考文献/14 图/0 表/页码 1–29 入侧车逐项对照 wgan.txt；`--pages 1-3` 冒烟通过（page_scope=[1,2,3]、total_pages=32、title 不变）。selftest 合成 PDF `two_column_reading_order` 仍为 false（既有限制，见 1.10.7），其余检查无回归。

## 1.10.9 (2026-12-03)

新论文自测修复（glove.pdf，Paragraph Vector，arXiv:1405.4053v2，9 页双栏 ICML 版式）：

- **第二作者丢失**：`_extract_title_meta` 的“首个 affiliation 带之后只接受 ≥2 姓名缩写行”规则，在 “姓名/邮箱” 逐行交错版式下把 Tomas Mikolov 误丢（authors 只剩 Quoc Le）。现当元数据区被 Abstract 标题围合时，该区内所有非 affiliation/非邮箱行都计为作者；单独邮箱行（含 `@`、≤6 词、无逗号）不再进入 affiliations。authors=2、affiliations=Google Inc 单条。
- **双栏同基线融合**：`_words_to_blocks` 的列间切分 gap_pt 18→15，使约 17.5–18pt 的栏沟（左栏右缘≈289、右栏左缘≈307）不再粘成整行跨栏块；第 2–9 页跨栏块清零，右栏正文/标题（如 “3. Experiments”）不再混入左栏，双栏阅读顺序恢复。
- **参考文献计数与条目**：`_starts_reference_entry` 的裸 `N. ` 编号标记改只在条目 flush-left 基线处开新条；缩进的页码续行 “167. ACM, 2008.” 不再被当成第 167 号参考文献。配合栏融合修复，references 31→38（全部条目，不再出现 Morin+Turian、Socher2011b+Zou 粘连）。
- **公式碎片不再成伪标题**：`_is_heading_text` 拒绝以数字开头的数学碎片（含 `log(` 等数学调用、省略号或 −/±/∑/∫ 符号）；“1 X −k log p(w |w , …, w )” 不再生成伪章节。
- **多行章节标题续接**：`_build_sections` 吸收标题正下方同栏、缩进、短且非句尾的续行；“2.3 … word ordering:” + “Distributed bag of words”、“3.1 … Stanford Sentiment” + “Treebank Dataset”、“3.2 … with” + “IMDB dataset” 均补全；References 标题不参与续接。

验证：glove.pdf 全量重跑 title/2 作者/摘要/13 章节（含续接）/式(1)/38 参考文献/页眉/双栏阅读顺序逐项对照 glove.txt；`--pages 1-3` 冒烟通过（page_scope=[1,2,3]、total_pages=9）。表格 3 张识别出 Table 1/Table 3（数值逐项一致），Table 2 因左栏散文与右栏表行同基线融合仍漏检（遗留）；未编号展示式（目标函数、softmax）仍不提取为 formula（遗留，但不再误判为标题）。selftest 合成 PDF `two_column_reading_order` 仍为 false（既有限制，见 1.10.7），其余检查无回归。

## 1.10.8 (2026-12-03)

新论文自测修复（dropout.pdf，arXiv:1207.0580v1，18 页单栏 Science 版式）：

- **"References and Notes" 参考文献章节识别**：`_is_reference_heading` 只接受 "References/参考文献"，Science/arXiv 单栏论文的 "References and Notes"（去空格后 "referencesandnotes"）不识别，references=0 且正文引用误入。现显式接受该变体（及反向 "Notes and References"）；`_REF_MARKER_RE` 增加 `^\d{1,3}\.\s`（Science 式 "1. " 编号条目），20 条参考文献全量恢复。
- **无 "Abstract" 标题的元数据分段**：本论文首页无 Abstract 标题（摘要即元数据下方首个缩进段），authors 原被摘要正文行污染（"it typically performs…" 等）、abstract 为空。现作者只取首个 affiliation 带之前的行（带后仅接受 ≥2 姓名缩写行），作者词数上限 12→40；无 Abstract 标题时按"元数据下方首个同左缘文本段"回退提取摘要。title/5 位作者/摘要恢复。
- **附录标题**：单标题附录 "E ImageNet" 原被 `{1,11}` 词数下限漏检（改 `{0,11}` 并加 camelCase/全大写单词语守卫，防止 "A study" 式散文）；`_build_sections` 对字母附录改用 `_collapse_appendix`（"A Experiments on MNIST" 不再被粘成 "AExperiments"）；refs 区内字母附录标题复用 `_lettered_appendix_heading` 判定以正确结束参考文献区（A–H 共 8 个全恢复）。
- **希腊字母/公式碎片不再成伪标题或伪表格**：`_is_heading_text` 拒绝数字前缀后的非 ASCII 非 CJK 首字符（"1 + α X" 不再成标题）；`_table_grid_has_data` 的 formula_like 加入希腊字母/数学运算符（局部响应归一化公式不再重建为表，tables 1→0）。
- **页脚页码入侧车**：底部独立页码改按块中心而非 y0 判定 8% 带（本文页码 y0=724.4 vs 0.92×792=728.6，差 4.2pt 漏判），18 个页码全部进 `extracted_chrome.md`，正文 dump 不再混入 "1"–"18" 独立行。

验证：dropout.pdf 全量重跑 title/5 作者/摘要/20 参考文献/8 附录章节/7 图/0 表逐项核对，`--pages 1-4` 冒烟通过（page_scope=[1,2,3,4]、title_meta 不变）。公式仍为启发式碎片化（4 条：动量式、t≥T、∂E、∂w_i；LRN 大括号分数被 bbox 拆成碎片），属已知质量限制，不强改。selftest 合成 PDF `two_column_reading_order` 仍为 false（既有限制，见 1.10.7 说明），其余检查无回归。

## 1.10.7 (2026-12-03)

新论文自测修复（faster-rcnn.pdf，arXiv:1506.01497v3，14 页双栏）：

- **`N. ` 脚注首行不再成伪标题**：`_is_heading_text` 的脚注守卫此前只匹配 `N `（数字+空格）标记，`N. `（数字+句点+空格）标记的长句流脚注（本文脚注 1/3/6："1. Since the publication of …"、"3. "Region" is a generic term …"、"6. Considering the feature projection layers …"）绕过守卫被误判为章节。现对 `^\d{1,2}\.\s+` 复用同一句流判定（>50% 小写词首 + 文本 >40 字符 → 拒绝标题），脚注回到 `footnotes` 与 `extracted_chrome.md`，`sections` 从 17→14（1/2/3/3.1/3.1.2/3.1.3/3.2/3.3/4/4.1/4.2/4.3/5/REFERENCES，无伪标题）。多级编号标题（"3.1 Region Proposal Networks"）不匹配该守卫、行为不变。
- **change_log 解析异常不再互相覆盖**：`_record_parse_change` 每次调用都会丢弃所有 `source=parse.anomaly` 旧条目再追加一条，导致一次 parse 内的表格几何重建/span 推断/公式修复只留最后一条。现改为 `parse()` 开头统一清空 parse 来源条目（重跑幂等重建），函数内只追加不丢弃；faster-rcnn 一次解析 8 条异常全部保留（1 表格几何 + 4 span 推断 + 3 公式修复）。
- **章节结构证据改引逐字源块**：finalize `_build_evidence` 此前用去字距后的标题（"1 INTRODUCTION"）作 quote，而源块是字距标题（"1 I NTRODUCTION"），C1 逐字校验必失败。现改为引用 `section.block` 的原始块文本（claim 仍显示整洁标题），字母间距标题 6 条结构证据 verified=false→true。

验证：faster-rcnn.pdf 全量重跑标题/作者/摘要逐字不变，伪标题 3→0，footnote 28→35（含续行），change_log 8 条全部复核清零；`--pages 1-3` 冒烟通过（sections 4、footnote 1/3 正确入侧车）。selftest 合成 PDF 在本环境 pdflatex 布局下 `two_column_reading_order` 检查为 false（第 1 页右栏极短、投影阈值把整片右半误当 gutter，属既有启发式限制，与本版三处修复无关；真实 faster-rcnn 双栏阅读顺序正常，col==1 块 667）。

## 1.10.6 (2026-12-03)

竞争情报落地（阅读01）：

- **解析预算 `--pages/--max-pages`**：`parse_pdf.py run|parse --pages 1-8|2,5-9`、`--max-pages N`（取交集），按题目物理页码范围解析，省请求留给作答。连续区间直接传 `pdftotext -f/-l`（bbox 路径）、`pdftoppm -f/-l`（渲染图检测/OCR）；`source.page_scope`/`parse.pages_parsed` 记录实际范围，`source.pages`/`parse.pages` 保持全文档页数，证据页码越界校验不受影响。空范围回退全量并记 error。selftest 新增 page_scope 正例（只解析第 2 页时无第 1 页 block）。
- **页眉页脚判定参数化**：`mark_chrome(..., margin_ratio=0.08, repeat_min=2)` —— 外缘 8% 高度带（top y1≤0.08h / bottom y0≥0.92h）且归一化文本重复 ≥2 个不同页才标记 header/footer；标记不删块、保留坐标（块留在 parsed.json，正文 dump 排除、`extracted_chrome.md` 保留）。`parsed.chrome_config` 记录参数。gpt3.pdf 实测新/旧带 chrome_counts 一致（header 0/footer 0/page_number 74/footnote 29/side_rail 5/figure_label 3）。
- **表格空单元格语义**：`_grid_from_run`/`_grid_from_run_clustered`/原生表路径产出与 `rows` 平行的 `cells` 网格——文本=内容、`""`=有框无文本（行 x 延展覆盖该列带但无词）、`null`=该行不存在此单元格（几何推断，`cell_semantics` 说明）；finalize 把 `cells` 带入 `primary_result.document.tables`。gpt3.pdf 22 张表中 11 张含 null 单元格、3 张含 "" 单元格。
- **重叠文本去重与 OCR/原生分离**：`_dedup_overlap_words` 删除同位置（±1pt 网格桶）+ 同文本 + IoU≥0.8 的重复词（重复内容流/透明叠加），计数进 `source.overlap_duplicates_removed` 并列入 change_log；OCR 只在无原生文字层时兜底、OCR 块带 `ocr:true` 与原生块分离存储，`extracted_text.md` 对 OCR 页加 `[OCR 页面]` 标记，`source.ocr_pages`/`native_text_pages` 分列；fitz 后备路径同一图像放置只识别一次（`_DUP_IMG_SKIPPED`），`_extract_figures` 按 (page,bbox) 去重。
- **模型复审 change_log（低成本版）**：解析异常项（乱码页、OCR 兜底、表格几何重建、单元格 span 推断、公式符号修复、重叠去重、原生库后备）写入 `result.changes`，状态 `pending_review`；Agent 复审置 `confirmed`/`corrected`/`dismissed`，finalize 新增 C8 报告复核进度（未复核只计 warning 不计失败）。重跑 parse 幂等重建 parse 来源条目。
- **精简包体**：删除 `scripts/build_deck.py`、`scripts/render_preview.py`、`scripts/benchmark.py` 与 `benchmarks/`（阅读01 真实题面与 output_contract 均不依赖 PPT/基准；SKILL.md/README 相应更新，finalize 移除对应 runtime 版本项，schema 移除 evidence_map_path）。脚本从 6 个收敛到 2 个确定性脚本（parse_pdf + finalize）+ 共享模块。
- **docs/usage-gain.md**：skill-tests3/reading01 真实案例（gpt3.pdf，75 页）「裸 pdftotext -layout 基线 vs 本包」实测对照：Agent 证据 quote 连续命中 10/14 → 14/14（块级 C1 校验；正文 dump 13/14，1 条因跨块断词连字符）；q6 参考文献 144 行原始 `[` 标记行 → 143 条结构化条目；页眉页脚分离 86 条裸数字行混入正文 → 74 页码 + 29 脚注 + 5 侧轨进侧车；表格 0 → 22 张结构化网格；`--pages 1-3` 阅读量 8.6KB/242KB（3.5%）。

验证：selftest 双模式 pass（正例 + page_scope + 空输入负例）；gpt3.pdf 端到端复跑 status=ok、证据 195/195 verified（旧参考 128/128，结构证据随 22 表/89 图增加）、fail_count=0、coverage 13/14、合同字段齐全、C8 复核后 warnings 归零；`--pages 1-3` 冒烟通过。

## 1.10.5 (2026-12-01)

修复（bert.pdf arXiv:1810.04805，16 页双栏真实论文端到端测试发现，5 处）：

- **参考文献不再被条目行中断**：refs 结束启发式收紧——逗号连接的 Title-Case 姓名串（"Rami Al-Rfou, Dokook Choe, Noah Constant, Mandy"）判为条目作者行而非标题；非字母编号候选必须是 ≤8 词的单短语 Title-Case；显式 "Appendix for …" 页眉结束参考文献但只落正文（不生成伪章节）。双栏参考文献条目按各自栏内的悬挂缩进基准拆分（x0 聚成 ≥3 次的列基准，孤立的居中续行不再另立新列）。bert 参考文献 1→56，末条不再吞附录页眉与目录正文。
- **伪标题 8 处清零**：`^\d{1,2} ` 标记后接小写词占比 >50% 的长句流（脚注 4/6/7/11/14 首行）与句末标点行不再成章节，gpt3 的 59 字符真标题 "4 Measuring and Preventing Memorization Of Benchmarks"（小写占比 0.33）与 lora 字母间距标题 "3 A REN ’ T … ?"（无小写、有问号）行为与 1.10.4 一致；"N." 开头的 FAQ 条目（"1. Question: …"、"2. Question: …"）与短句末标点条目不再成标题。
- **附录 A/B/C 恢复**：`_lettered_appendix_heading` 字号阈值 1.15×→1.08×（bert A/B/C 高 10.8pt 对正文 9.7pt ≈1.11×），双大写标题词与 TOC 页码伴随块守卫不变；A "A Additional Details for BERT" 由 refs 区字母标题规则结束参考文献并记章节。lora A–H 与 gpt3 A–H 不受影响。
- **标题两行合并与作者分离**：标题续行在“同左缘或同页心”二者居一时合并（bert 居中两行 "…for"+"Language Understanding" 页心对齐恢复全标题）；页一无逗号粘连姓名块按偶数 Title-Case 词对拆分（"Jacob Devlin Ming-Wei Chang"→"Jacob Devlin"+"Ming-Wei Chang"），逗号连接的作者行（gpt3/lora/resnet/attention）逐字不变。4/4 作者分离、标题与论文一致。
- **Table 2 恢复与无题注碎片表过滤**：跨栏 run 同时挂住两侧 Table 题注且一侧题注侵入对方表格纵段（bert p7 Table 2 高于 Table 4）时按 gutter 拆分、各侧网格只就近挂本侧题注（Table 2 与 Table 4 均为干净网格，Table 1–8 全量）；同高双表题注均在下方（resnet p12 Table 13/14）保持 1.10.4 单网格行为；无题注表格新增 ≥75% 非空单元格要求（Figure 3 图解碎片 T15-2 0.60 填充去除；resnet 输出尺寸表 1.0 与 gpt3 目录网格 0.89 保留）。

验证：selftest 双模式 pass；benchmark 倒置 12→0、字符保留率 1.0054、2 表网格、1 编号公式与 1.10.4 完全一致；lora.pdf（标题 "LoRA: Low-Rank Adaptation of Large Language Models" 逐字、8/8 作者、摘要、A–H 8 附录、18 表、8 图、0 伪标题、62 参考文献）、gpt3.pdf（31/31 作者、A–H、0 伪标题、22 表、143 参考文献、89 图）、resnet.pdf（14 表 / 7 图 / 0 伪标题 / 50 参考文献 / 13 章节）与 attention.pdf（24 章节 / 4 表 / 40 参考文献）标题/作者/摘要/章节/表题注/图题注/参考文献文本与 1.10.4 逐字节一致，无回归。

## 1.10.4 (2026-12-01)

修复（lora.pdf arXiv:2106.09685v2，26 页双栏 + 首页混合版式真实论文端到端测试发现，6 处）：

- **表格单元格不再升级为章节**：分类前用 bbox 词坐标重建短单元格垂直 run（与表格检测同源），行/单元格块标记 `table_run` 后不再参与标题判定——8 个 "Method" 表头与 27 个 "1.7 M" 式 Table 15 数据单元格伪标题清零；字母附录标题、多词大写标题与编号真标题受显式保护，不因相邻表格被误降级。`_is_heading_text` 另加“编号后余文 ≤2 字符不是标题”守卫（"1.7 M"）。
- **标题两行完整合并**：字母间距链先归一（`_collapse_letterspacing`："L O RA:"→"LORA:"、"L OW -R ANK"→"LOW-RANK"、"L AN -"→"LAN-"），标题取“最上方最大字号行”（消除浮点噪声导致的次行抢占），紧随的同字号同行续行按连字符接续合并（"Lan-"+"guage Models"→"Language Models"），大小写由正文语料恢复（LORA→LoRA、OF→of、LARGE→Large）。标题恢复为 "LoRA: Low-Rank Adaptation of Large Language Models"。
- **作者区以 Abstract 为界**："A BSTRUCT" 经同一字母间距归一化识别为 Abstract 标题，作者循环在此停住；`{...}` 邮箱行归 affiliations、"(Version 2)" 版本戳剔除、长句行不再混入作者；8/8 作者全量保留，摘要正文回到 abstract 字段（此前为空）。
- **参考文献区内的字母附录标题**：refs 结束判定对 `^[A-H] …` 行使用保留首字母的归一化（`_collapse_appendix`："A L ARGE …"→"A LARGE …"），附录 A 标题及首段正文不再吞入参考文献（64→62）；`_lettered_appendix_heading` 同步归一化，H（"L OW -R ANK M ATRICES"）恢复识别，A–H 共 8 个附录章节。
- **多面板图合并为一图一条**：同一 "Figure N:" 题注上方的所有墨迹面板合并为单条记录（bbox 取并集，`panel_count` 标注面板数），无题注墨迹碎片不再输出为图条目。lora 图 50→8（Figure 1–8 全部带题注，Figure 1/2 无墨迹为 caption-only）。
- **首页混合版式图注恢复**：左栏正文与右栏图注融合的行（"…only need Figure 1: Our reparametriza-"）按 ≥8pt 宽间距切分（正文交叉引用句词距 ~3pt 不受影响），连字符续行碎片（"…in ad- tion. We only train …"）同样切开并被题注拼接吸收；Figure 1 恢复，题注拼接去连字符（"reparametriza- tion"→"reparametrization"）。

验证：selftest 双模式 pass；benchmark 倒置 12→0、字符保留率 1.0054、2 表网格、1 编号公式与 1.10.3 完全一致；gpt3.pdf（31/31 作者、A–H 8 附录、0 伪标题、22 表、143 参考文献、标题摘要不变；图 97→89 = 一题注一条，与论文 89 个不重复图编号一致）；resnet.pdf（14 表 / 7 图 / 0 伪标题 / 50 参考文献 / 13 章节）与 attention.pdf（24 章节 / 4 表 / 40 参考文献；Figure 1/2 左右面板各合并为一条，图 7→5）无回归。

## 1.10.3 (2026-12-01)

修复（gpt3.pdf arXiv:2005.14165，75 页 + 附录 A–H 真实论文端到端测试发现，5 处）：

- **作者列表不再截断**：`author_lines[:12]`（12 人名上限）改为全量合并 + 1200 字符宽松上限；gpt3 的 31 位作者全部进入 `title_meta.authors`，姓名/星号等原文逐字保留，不补造。
- **附录字母标题**：`^[A-H] Title ...` 式章节（"A Details of Common Crawl Filtering" … "H Results on All Tasks for All Model Sizes"）识别为 heading（要求 ≥2 个大写首字母实词、字号大于正文中位高度 ≥1.15×、且同行右侧无 TOC 页码伴随块——目录页同名列不再重复入章节清单）。A–H 共 8 个附录章节恢复；refs 区域结束逻辑（`_REF_END_APPENDIX_RE`/`_ends_refs_heading`）保持不变。
- **伪标题 "1633. He learned ..." 清除**：`_is_heading_text` 新增年份式守卫——≥3 位数字开头且后续为正常句子延续（含小写流动/句末标点）不是章节标题。
- **表格题注识别与挂接**：题注正则支持字母编号 "Table C.1: …"（`_CAPTION_RE`/`_TABLE_CAPTION_RE`/`_attach_caption`/`_caption_line_start` 同步）；"Table 2.1 shows …" 类带子编号交叉引用句不再误判为题注（编号捕获含 `.N` 后再做动词检查，但 "Table 6.2: Shows …" 这种冒号后动词开头的真题注保留）；新增 caption 驱动的救援 pass——未被认领的 Table 题注就近拉取"首单元格短行 run"重建网格（Table 6.2 右侧长词表整格保留）。gpt3 表格 18 → 22：Table 6.2/C.1/D.1/E.1/E.2/H.1 题注全部挂接（其中 E.1/E.2 此前为无题注网格，C.1/D.1/H.1 网格此前因无题注被丢弃）。
- **附录图题注不再丢失**：`Figure G.20: …` 式字母编号图题注识别为题注；无墨迹 blob 时输出 bbox=null 的 caption-only 图条目（`kind: "caption-only"`，method 同前），绝不虚构图像区域。gpt3 图 36 → 97（15 个渲染墨迹区 + 82 个 caption-only，其中 64 个为字母编号图注 E.1/F.1/G.1–G.51/H.1–H.11）；同时把此前误判为题注的 3 条交叉引用句（"Figure 1.2 illustrates …"、"Figure 2.1 shows …"、"Figure 4.2 shows …"）剔除。

验证：selftest 双模式通过；benchmark 倒置 12→0、字符保留率 1.0054、2 表网格、1 编号公式无回归；attention.pdf（24 章节/Table 1–4/40 参考文献/标题作者顺序）与 resnet.pdf（14 表含 Table 3/7 图/0 伪标题/50 参考文献）结果与 1.10.2 完全一致。

## 1.10.2 (2026-12-01)

修复（resnet.pdf arXiv:1512.03385v1 单栏+侧轨版式，12 页）：

- **伪章节标题（3 处清零）**：页脚注续行（"2 This hypothesis, ... See [28]."）、图注续行的列表编号（"34. Right: ..."、"10. The responses ..."，来自 "ResNet-34." / "CIFAR-10." 断行）不再判为章节。`_is_heading_text` 收紧：数字+空格开头且以句末标点结尾的长句不是标题；"N." + 长句（≥6 词）且首词为常见行文词（The/This/We/...）或 "Left/Right/Top/..." 不是标题；题注拼接循环同步吸收这类 heading 误判续行。
- **表格检测**：Table 3（p.6）恢复——跨栏 run 混入邻栏图注/图内标签时，先按图注所在侧拆分 run，对侧重建网格并重接题注（Table 7/8 也随之恢复为干净网格）；表格题注行与题注续行词从 run 中剔除，防止两张上下相邻的表被续行桥接成一张；同名题注只保留行数最多的网格（T05-2 重复题注去除）；无题注表格网格要求 ≥3 行且单元格句末标点占比 ≤20%（p.9 参考文献行 T09-1 假表去除；p.7 "output map size/# layers/# filters" 真实网格保留）；`_attach_caption` 在上下都有 Table 题注且距离可比时优先取下方题注（基准样张两张表各得其所）。resnet.pdf 现检出 14 张表（Table 1–12、14 + 1 张无题注真实网格）。
- **图检测/配对**：表格边框渲染墨迹不再报成无题注图（与表格 bbox 重叠 ≥70% 的 ink 组件丢弃）；"Fig. 3). When ..."、"Fig. 6 (middle) shows ..."、"Fig. 4. First, ..." 等正文交叉引用句不再判为题注；同一图注上方 150pt 内的多个墨迹片段（如 Figure 1 编码器/解码器面板、Figure 2 左右面板）全部接上同一题注。resnet.pdf 7 幅图（Figure 1–7）全部带题注，attention.pdf 图题注缺失数 5 → 0。
- **首页视觉顺序**：Abstract 之上的右侧作者名（Shaoqing Ren/Jian Sun）归入前置顶流，不再在正文中段冒出；图注上方 120pt 内的短坐标轴/图例标签（"20"、"(%)"、"training"、"iter. (1e4)" 等）标记为 `figure_label` 页边内容进侧车，正文阅读顺序不再被这些碎片打断；标题/作者/摘要（title_meta）保持原样。

验证：resnet.pdf 章节 13（伪标题 0）、表格 14、图 7（全部带题注）、参考文献 50；selftest 双模式与 benchmark（倒置 12→0、字符保留率 1.0054、2 表网格、1 编号公式）无回归；attention.pdf 24 章节/Table 1–4/40 参考文献/标题作者摘要顺序保持。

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
