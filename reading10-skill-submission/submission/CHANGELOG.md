# Changelog

## 1.4.1 (2026-12-03)

修复（T5 arXiv:1910.10683v4 JMLR Markdown 全文第 7 轮自测发现，210k 字符）：

- **无空行普通标题切章失败 → 全文坍缩为单节**：T5 转写的章节标题是**不带 `#`** 的
  普通行（"Abstract"/"1. Introduction"/"2.1 Model"），且前后无空行；v1.3.8 只给
  ATX `#` 标题行补空行，普通标题行整篇被并成一个 Front matter（1 节 210930 字符）。
  `_sections_from_text` 的空行补齐改为 `_atx.match(_ln) or _is_heading(_ln)`，
  普通编号/关键词标题行同样两侧补空行，T5 恢复 42 节（Front matter + Abstract +
  1–4 章及全部子节 + Acknowledgments + Appendix A–E + References）。
- **图内大字号标签被转换器写成 `#` 标题 → 误切章**：`# T5`/`# Language model`/
  `# Prefix LM` 是 Figure 1/4 的图内标签，v1.3.9 的「首个真实章节后无条件信任 `#`」
  会把它们切成空章节。新增 `_figure_captionish`：`#` 行剥前缀后不是编号/关键词/
  附录标题时，若**下一段是块引用（`>`）或 "Figure N:"/"Table N:" 题注**则降级为正文，
  否则仍信任自由文本 `#` 标题（DOCX Heading1 不回归）。
- **`_is_numbered_appendix_heading("T5")` 误判**：裸「字母+数字」无后缀标点、无标题词
  时原实现 `return True`，模型名 "T5" 被当编号附录（`A1.` 的裸编号放行误伤 "T5"/"A1"）。
  改为 `return bool(m.group(3))`——只放行 "A1."/"A1)"，不放行 "T5"/"A1"。
- **运行页眉 "20 Exploring the Limits of Transfer Learning" 误当编号章节**：JMLR 每页
  页眉（页码 + 论文标题）部分未进 `>` 块引用，被当 6 词标题章节。编号分支新增守卫：
  `^\d{2,}\s`（裸 ≥2 位整数页码，无小数点/句点）+ 标题 ≥5 词 → 拒绝。
- 其他：`_VERSION`→1.4.1，SKILL.md/README/example_result 同步；selftest 新增
  `plain_heading_no_blank_line`/`numbered_appendix_bare` 两组（共 56 组全部通过，54 组不回归）；
  T5 r7 全链路 status=ok、42 节、core_coverage=1.0、verified_citations=74、
  quote/anchor 0 失败、requirements 6/6 met、finalize 双跑逐字节一致、TSV 220 行一致、
  JATS well-formed、标题恢复 "Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer"。

## 1.4.0 (2026-12-03)

从「及格」到「优秀」的增量：任务覆盖矩阵、主答案内联、错页自动修复建议、label_audit、
不可核实区分、导出与计算式自查、使用增益文档（对照 wlin96565/paper2arm-reading10-structured-notes、
bailu-redleave/literature-structured-notes-skill、chengshuo123/structured-paper-notes 三个公开解法的技术点）：

- **任务覆盖矩阵 `result.requirements`**：finalize 前解析 task.md 每条要求（列表项/空行段落），
  逐条机械判定 `{requirement_id, text, status: met/partial/missing, answered_in}`——六字段齐备数、
  quote/锚点核验数、逐条数值命中率（数字边界匹配，节号 4.3 不再混入）、知识点数、核心覆盖率、
  三分类完整性。status 由字段值计算，不由乐观决定；旧 17 字段原样保留（`_common._RESULT_FIELDS`
  追加 requirements/main_result 两个增强键）。
- **主答案内联 `result.main_result`**：`{title, core_method, key_results, main_limitations}` 各 1–2 句，
  从 `primary_result.paper_card` 按句裁剪（CJK 句号/英文句点+空格），评委不开文件即可核对。
- **错页自动修复建议（C2b）**：quote 在源文本**唯一**命中但锚点页码错（越界或页内错页）时，
  check 输出 `wrong_page_found_elsewhere + suggested_page + repair:{action:"change_anchor_page",
  anchor_from, anchor_to}`（优先段落锚点、退化 pN），anchor_state 记 `wrong_page_found_elsewhere`，
  **不硬失败**（不计 fail_count，进 warnings）；quote 不存在/多次出现仍保持 not_found 硬判。
- **label_audit（C7）**：知识点领域标签在正文出现频次 = 0 且 aliases 均无命中 → 预警
  （短 ASCII 词用词边界计数，防 `Swin` 误命中 `swin*` 子串），防杜撰/翻译术语。
- **不可核实区分**：extract 标乱码页 `garbled_pages`/`garbled_sections`（U+FFFD/控制字符比/
  mojibake 前缀，[GARBLED - DO NOT QUOTE]）；check 把乱码页证据标 `verifiability: unverifiable`
  且不计 fail（C1b 计数），与「未报告」分开；`sources[].read_status` 三态 read/not_reported
  （未读的其余 PDF 如实登记）/unverifiable（无文本层）。
- **无页码来源 page:null 不伪造**：`has_page_numbers=false`（MD/TXT/DOCX/内嵌正文）时
  `primary_result.document.pages` 与 `sections[].page` 输出 null、notes.md 页码列写 "—"、
  `sources[].pages` null；pN 锚点判 `no_page_map`（不伪造、不硬失败），段落锚点照常核验。
- **导出与计算式自查**：finalize 增导 `notes.tsv`（paper_card/section_note/evidence/
  knowledge_point 四类记录，行数=笔记条目数）与 `notes.jats.xml`（JATS 骨架：front/article-meta
  + body/sec + back，全转义 well-formed）；`validation.json` 记录双跑 content_hash 逐字节一致
  （finalize 重跑幂等）、序列化确定性（double_dump_byte_identical）、覆盖矩阵计数、覆盖率 rate
  重算、result.evidence 与 check 条目对齐、TSV 行数——全部本次运行重算；result.verification 内嵌
  稳定子集（剔除时间戳/哈希，保证重跑幂等），artifacts 补 validation.json 并按路径排序。
- **docs/usage-gain.md**：同一真实材料（Swin 全文 MD）+ 同一核验器的 A/B 实测——无 skill 基线
  （模拟朴素 Agent 草稿，`skill-tests3/reading10/baseline/`）：quote 3/12=25%、锚点 3/12=25%、
  六字段 5/6、C5 笔误 87.5 vs 87.3 被 critical_review 拦截、3 条 C7 杜撰标签；本包 r6 交付：
  quote 42/42、锚点 42/42、六字段 6/6、C5/C7 零预警、requirements 6/6 met。数字全部实测并注明基线性质。
- 其他：`_common._COMMON_VERSION`→1.3.0；SKILL.md/README/result_schema/example_result 同步；
  selftest 新增 16 组（requirements_matrix_unit/partial、wrong_page_repair_unit、no_page_map_unit、
  label_audit、unverifiable_garbled、source_read_status_read/split、unpaginated_page_null、
  main_result_inline、notes_tsv_export、jats_export、validation_selfcheck/double_run、
  requirements_matrix_pipeline、finalize_changes_single_entry），共 54 组全部通过，原有 38 组不回归；
  Swin r6 全链路回归不劣化（status=ok、verified_citations=42、core_coverage=1.0、fail_count=0、
  requirements 6/6 met、finalize 双跑逐字节一致）。

## 1.3.11 (2026-12-03)

修复（Swin Transformer arXiv:2103.14030v2 Markdown 全文第 6 轮自测发现）：

- **字母+数字编号附录（A1/A2/A3）被误判为核心章节**：Swin 附录用 `A1. Detailed Architectures`、`A2. Detailed Experimental Settings`、`A3. More Experiments` 编号，`_is_appendix_letter_heading` 只认「单字母 + 空格」形态匹配不到，`_CORE_HEADING` 命中 Architecture/Experimental/Experiments 后把附录标成核心，core_sections_total 被灌水到 11（正确 8）。新增 `_is_numbered_appendix_heading`（单大写字母紧跟小节编号，后缀标题词弱校验），`detect_sections` 与 `_sections_from_text` 的 is_core 计算统一排除，附录仍成节但不再算核心。
- **Eq. (N) 括号式公式引用不进 float_refs**：原文 "Eq. (3)"/"Eq. (4)" 带括号，`_FLOAT_REF_RE` 与 `_anchor_state` 的 m3 只匹配 `Eq. 3` 形态，导致 "Eq. (3)" 锚点落不到 float_refs 判 verified_inline。正则增补 `\(?\s*` 允许括号，"Eq. (3)" 与 "Eq. 3" 均归一为 `eq3` 判 verified_loose。
- 其他：`result.json.runtime.script_versions.notes` 同步 1.3.11；SKILL.md version 同步；selftest 新增 `numbered_appendix_heading`/`numbered_appendix_non_core`/`eq_parenthesized_float`/`eq_anchor_parenthesized` 四组回归（38 组全部通过，原有 34 组不回归）。

## 1.3.10 (2026-12-03)

修复（mixup arXiv:1710.09412v2 Markdown 全文第 5 轮自测发现）：

- **图表锚点 Fig./Figure 键不一致被判 not_found**：`_anchor_state` 与 `cmd_extract` 对图表引用键的归一化不一致——原文写全称 "Figure 1" 时 float_refs 记 `figure1`，而笔记锚点缩写 "Fig. 1" 算成 `fig1`，锚点被误判 not_found。新增 `_float_key` 把 Fig./Figure、Eq./Equation 统一归一（`figure→fig`、`equation→eq`），`cmd_extract` 与 `_anchor_state` 共用；"Fig. 1" 与 "Figure 1" 均判 verified_loose。
- **小数点前空格致 C5 数值误报**：mixup 表格小数被转换器写成 "90 .7"/"75 .2"/"0 .2"，`_NUM_TOKEN_RE` 拆成两个 token，笔记正确写 "90.7"/"75.2" 反而报 `unverified_number`/`possible_digit_transposition`。新增 `_collapse_decimal_spaces`（仅折叠「数字+空格+`.`+数字」）用于数值扫描（doc_nums、每节 numbers 与笔记侧），C5 按数值相等命中，位数颠倒检测保留。
- **会议横幅行被当论文标题 + 小写品牌词标题被拒**：mixup 首页元数据行 "Published as a conference paper at ICLR 2018" 被 `_extract_title` 误当标题（`_TITLE_BAD_RE` 只挡 "conference on"），而真实标题 "mixup : B EYOND EMPIRICAL RISK MINIMIZATION" 因首词小写被 `_title_basic_ok` 拒绝。`_TITLE_BAD_RE` 增补 `conference paper|published as a conference`；新增 `_lowercase_brand_title_ok` 放行「小写品牌词 + 冒号 + Title Case/全大写 ≥2 词」形态，普通小写句段仍拒。mixup 标题恢复为 "mixup : B EYOND EMPIRICAL RISK MINIMIZATION"。
- 其他：`result.json.runtime.script_versions.notes` 同步 1.3.10；SKILL.md version 同步；selftest 新增 `float_key_canonical`/`fig_anchor_abbrev`/`decimal_space_numeric`/`c5_decimal_space`/`lowercase_brand_title` 五组回归（34 组全部通过）。

## 1.3.9 (2026-12-03)

修复（Word2Vec arXiv:1301.3781v3 Markdown 全文第 4 轮自测发现）：

- **无空行 Markdown 元数据/论文标题行被切成空章节**：v1.3.8 的 ATX 补空行修复无条件信任 markdown `#` 标题，导致转换器给 `# <文件名>.pdf`、`# 论文标题`、`# 作者/邮箱` 也加 `#` 的元数据行被切成章节；当论文标题 ≤80 字符时（Word2Vec "Efficient Estimation of Word Representations in Vector Space" 56 字符），标题行被切成章节并吞掉作者块，`document.title` 回退到 `1301.3781v3.pdf`。现在把编号/关键词/附录标题判据抽成 `_is_plain_heading`，`_sections_from_text` 在**首个真实章节标题之前**把剥掉 `#` 后不满足判据的 markdown 行（文件名/标题/作者/邮箱）留在 Front matter；首个真实章节标题之后的 markdown 行仍按显式标题信号信任（`3.3 Batch Normalization enables higher learning rates` 这类句式编号标题不回归）。Word2Vec 恢复 Front matter + Abstract/1 Introduction/2 Model Architectures/3 New Log-linear Models/4 Results/5 Examples/6 Conclusion/References 共 9 节，标题恢复为 "Efficient Estimation of Word Representations in Vector Space"；BatchNorm r3 复核由 20 节（含 6 个元数据空章节）收敛为 16 节、3.3 子节保持。
- 其他：`result.json.runtime.script_versions.notes` 同步 1.3.9；selftest 新增 `markdown_metadata_heading`/`markdown_metadata_sections` 两组回归（29 组全部通过）。

## 1.3.8 (2026-12-03)

修复（BatchNorm arXiv:1502.03167v3 Markdown 全文端到端首测发现）：

- **无空行 Markdown 标题切章失败**：`_sections_from_text` 此前只按空行分段，标题行必须独占一段；转换器产出的 MD（标题行 `#`/`##` 后无空行）会整篇坍缩为单节（1 节 Front matter）。现在分段前先为行首 `#` 的 ATX 标题行补空行，再走原有空行分段逻辑，使 "Abstract/1 Introduction/3.1 …/5 Conclusion" 等标题在无空行文档中也正确切章；TXT/TeX 等无 `#` 标题的输入行为不变。
- **Markdown 标题无法作为 document.title**：`_title_basic_ok` 此前要求首字符大写/中文，`#` 标题行（如 "# Batch Normalization: …"）被判非标题；且无 Front matter 时 `_extract_title` 直接回退到首个非 Front matter 章节标题（拿到文件名 "1502.03167v3.pdf"）。现在 `_title_basic_ok` 先剥掉行首 `#` 再判标题形态，`_extract_title` 在无 Front matter 时也扫描首节正文，标题恢复为 "Batch Normalization: Accelerating Deep Network Training by Reducing Internal Covariate Shift"。
- 其他：`result.json.runtime.script_versions.notes` 同步 1.3.8；selftest 27 组回归保持通过。

## 1.3.7 (2026-12-01)

修复（bert.pdf 端到端测试发现）：

- **fitz 路径双行标题跨文本块合并**：`_title_candidates_fitz` 此前只允许同一 PyMuPDF 文本块内相邻两行合并（`nxt["blk"] == rl["blk"]`），而 bert.pdf 首页两行标题分属 blk 0 / blk 1（同 14.3pt、行顶距 15.9pt、中线对齐），标题被截断为 "BERT: Pre-training of Deep Bidirectional Transformers for"。新增 `_title_adjacent_lines_compatible`：跨块相邻行在**字号一致（±0.3pt，挡 gpt3 标题行 vs 作者行）、行顶垂直间距 ≤1.2× 较小行高（同一行距内的自然换行）、水平对齐兼容（中线对齐或左缘对齐，偏差 ≤0.5× 较小行高）**时才放行合并；内容层保守规则不变（首行以字母结尾且 ≥6 词、次行 1–3 词 Title Case、断词 "-" 不合并，lora "…L AN -" 保持截断形态、作者行不合并）。bert.pdf 标题恢复为完整两行 "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"。
- selftest 在 `two_line_title_merge` 组新增跨块夹具（纯函数复刻 bert.pdf 两行几何 + 三个负例：断词/字号不一致/行距过宽；fitz 可用时另跑真实 `_title_candidates_fitz` 两文本块合成 PDF 路径），27 组回归全部保持通过；lora/gpt3 标题与 bert 章节数不回归。
- 其他：`result.json.runtime.script_versions.notes` 同步 1.3.7。

## 1.3.6 (2026-12-01)

修复（bert/resnet 端到端测试发现）：

- **output_contract 门禁点分路径误判**：`_check_contract` 对 `required` 列表里的点分字段规格（如 `primary_result.document.title`）只取末段 `title` 到 result.json 顶层 / primary_result 顶层平键查找，字段实际存在仍判缺失，导致 status=ok 被误降级 partial。新增 `_resolve_dotted`/`_contract_field_present`：点分路径沿 `result`（兼容 `result.` 前缀省略）逐层下钻 dict（`result.primary_result.document.title` → 逐层取键），`primary_result.*` 等价对 primary 直接下钻；纯名（不含点）保持原平键行为不变。selftest 新增 1 组端到端回归（contract_dotted_path，含 `primary_result.document.title` 与 `result.primary_result.coverage.core_coverage` 两种写法 + 缺失嵌套字段负例 + 纯名保持），26 组原有回归全部保持通过。
- **finalize 重跑幂等**：此前 finalize 重跑时 `uncertainty`/`changes` 只追加不重建，上一次运行残留的条目（如契约门禁未通过、部分章节未笔记、旧 heading_uncertainty 相关提示）会随 `load_result` 累积重复。现在 finalize 从当前 extract 状态重建 `uncertainty`（按消息去重）、`changes` 按 step 去重重建、`pending_human` 按消息去重，重复 finalize 除 runtime 字段外结果完全一致。
- 其他：`result.json.runtime.script_versions.notes` 同步 1.3.6。

## 1.3.5 (2026-12-01)

修复（bert.pdf 16 页双栏 ACL 样式端到端发现，回归均通过 selftest 与 bert/lora/gpt3 extract 复跑）：

- **pdftotext -layout 双栏并排行拆分**：两栏文本被 pdftotext 并成一行时（"3     BERT" + 右栏正文），整行既不满足 `_is_heading` 又被满宽行守卫拒绝，导致 2 Related Work / 3 BERT / 4 Experiments / 5 Ablation Studies / 5.1 全部被吞进 sec-002（32631 字符）。`detect_sections` 在满宽守卫前先按栏缝（最大空白段 ≥8 空格）拆成左右碎片，逐个以「编号 + 标题」（"2 Related Work"、"4 Experiments"）或「单个标题词」（"Abstract"/"References"）匹配，且**对侧必须是正文**（含小写词或以连字符结尾；目录页 "1   Introduction … 3" 的页码对侧不匹配，不误切章）。bert.pdf 恢复 2/2.1–2.3/3/3.1/3.2/4/4.1–4.3/5/5.1–5.3/6/References 等 19 节 + Front matter。
- **假标题守卫**（`_is_heading` 编号分支）：① 表格表头行——编号后全是纯数字/单字母 token（"1 N 1 M"、"1.7 M 60.6 88.0"）不再成章（缩写词 "3.8 NLI"/"4.1 GLUE" 不受影响）；② 题注式行——冒号后 ≥3 词句流（"1. Question: Does BERT really need such"）拒绝；③ 表格单元格——括号 + ≤3 词（"76 BERTBASE (Left-to-Right)"）拒绝；④ 年份括注句首——"2017). They were annotated …" 与 "1633. …" 同类拒绝；⑤ 编号后 ≥3 个小写功能词外词（"84 However, as expected, …"）拒绝。bert.pdf 假标题 3→0。
- **双行标题合并**：`_title_candidates_blocks`/`_title_candidates_fitz` 对首页顶部紧邻的两行大标题行合并为完整标题（"BERT: Pre-training of Deep Bidirectional Transformers for" + "Language Understanding"，合并候选加分优先；两半行不再单独竞争）。条件保守：首行以字母结尾（lora "…L AN -" 断词不合并）、≥6 词、非作者行，次行 1–3 词 Title Case 且非作者行。bert.pdf 标题由残缺的 "Language Understanding" 修正为完整标题。
- **被拒真实标题碎片不静默漏切**：栏缝拆分后像字母附录标题的碎片（"A Additional Details for BERT"、"C Additional Ablation Studies"）虽然不切章，但对侧为正文时写入 `heading_uncertainty`（reason=column_gap_appendix_heading）；目录页附录条目（对侧是页码）不进清单。bert.pdf uncertainty 12→15（+3 条真实附录标题），gpt3 保持 2、lora 保持 12。
- 其他：selftest 新增 4 组回归单测（column_gap_split/table_caption_guards/two_line_title_merge/split_reject_uncertainty），全部通过；lora/gpt3 extract 复跑与 v1.3.4 逐节一致（lora：核心 5 节、标题 L O RA…、A–H 非核心、无 0.65 式标题、uncertainty 12；gpt3：标题、A–H、0 条年份式假标题、uncertainty 2、8 Conclusion 4945 字符）；`result.json.runtime.script_versions.notes` 同步 1.3.5。

## 1.3.4 (2026-12-01)

修复（lora.pdf 26 页字母间隔排版端到端发现，回归均通过 selftest 与 lora/gpt3 extract 复跑）：

- **字母间隔标题折叠**（`_collapse_letterspacing`，检测用不改写存储文本）：`_is_heading` 与核心章节匹配前先把 "A Bstract"→"ABSTRACT"、"R E F E R E N C E S"→"REFERENCES"、"1       I NTRODUCTION"→"1 INTRODUCTION"、"3 A REN ' T E XISTING …"→"3 AREN'T EXISTING …" 折叠成词（独立单字母 + 词首大写词、单字母链整链合并、撇号断裂、连字符空格、弯撇号归一，普通句子与 "APPLYING L O" 的 "G L" 式粘连不受影响）；`_CORE_HEADING` 增补 Abstract。lora.pdf 的 A Bstract / 1 Introduction / 4 Our Method / 5 Empirical Experiments / 8 Conclusion 重新计入核心章节（此前全部误判非核心，status=partial）。
- **问句式编号标题**：`_is_heading` 编号分支允许多词 Title Case 标题带尾部 `?!:`（"3 AREN'T EXISTING SOLUTIONS GOOD ENOUGH?"、"7.1 WHICH WEIGHT MATRICES … APPLY LORA TO?"、"7.3 HOW DOES THE ADAPTATION MATRIX ∆W COMPARE TO W?" 恢复为章节）；句号/逗号等硬终止符与小写残句（"3 results to the base model?"）照旧拒绝。
- **小数开头的行不是标题**：`0.65 Fine-Tune 0.88`、`0.55 LoRA 0.84` 等（0.x 或 ≥2 位小数的数值行）不再成为章节；`4.1`/`5.5`/`3.2.1` 等小节编号不受影响。
- **字母附录严格尾随词**：`_APPENDIX_LETTER_RE` 空格上限放宽至 15（"B           I NFERENCE…" 为 11 空格），且字母后必须跟 ≥2 个真实标题词（首词须真实、≤8 词、不含冒号；真实标题词 = Title Case 或 ≥4 字母全大写长词）或单个已知章节词——"X X"、"U S A…"、"A UB∥2"、"L O RA: …" 标题行、"W ? Does …" 标题残片等不再是附录标题；"A possession of the heart." 等句子开头照旧拒绝。lora.pdf 的 A–H 附录标题全部恢复识别且标记为非核心（此前 pdftotext 路径仅识别 D/F/G）。
- **标题选取防 "A Bstract" 压顶**：标题候选打分在字母间隔折叠后若为摘要类标题行（Abstract/Introduction/…）或单词，得分 -500；Abstract 行定位也用折叠文本（"A Bstract"→"ABSTRACT"），使 Abstract 之前的真实标题行优先于摘要正文；`_title_basic_ok` 同样排除折叠后为摘要类/单词的候选。lora.pdf 标题由 "A Bstract" 修正为真实标题行 "L O RA: L OW-R ANK A DAPTATION OF L ARGE L AN -"（原行首行，跨行截断仍保留）。
- 其他：selftest 新增 5 组回归单测（字母间隔折叠与核心标记/问句式标题/小数行守卫/附录严格尾随词/标题候选排除），全部通过；`result.json.runtime.script_versions.notes` 同步 1.3.4。

## 1.3.3 (2026-12-01)

修复（gpt3.pdf 72 页单栏端到端发现，回归均通过 selftest 与 gpt3.pdf extract 复跑）：

- **document.title 误取作者行**：标题打分新增作者行过滤——†‡✝ 脚注标记、邮箱、机构词（University/Institute/…）、≥6 个人名 token（占字母词 ≥90%）或多逗号人名列表一律不作标题候选；`_TITLE_BAD_RE` 增补 `[†‡✝]` 与 equal contribution。无字号回退路径按「页内最大 x1 估计页面右缘」打分：满宽正文行不再因大左缩进误得高分，居中标题行得分显著更高；首页顶部（y 小）额外加分（论文标题通常是首页最大字号的最上方一行）。gpt3.pdf 标题由作者行修正为 "Language Models are Few-Shot Learners"。
- **字母附录标题切章**：识别 "A Details of Common Crawl Filtering"（A–H）形式的单字母标题（字母 + 空格 + Title Case 标题，`A possession of…` 等句子开头不通过），并一律标记为非核心（`B Details of Model Training` 含 Model/Training 也不再计核心）。同时加入满宽行守卫：页面有正文宽度时，占页宽 ≥85% 的行（正文/目录补齐行）不作标题，避免目录里 A–H 条目在页 1–2 被误切成章。gpt3.pdf 的 8 Conclusion 不再吞并 43–52 页。
- **"1633. He learned…" 误切章**：3 位以上数字 + 句点开头的行（年份/日期式句首）不再判为编号标题；编号后首词小写的续行照旧拒绝。
- **heading_uncertainty 降噪**：含箭头（→）/冒号/特殊符号的行、作者/单位行、数字列 token（≥2 位数字且字母占比 <30%）、全大写行（诗题/横幅）、与相邻行同为标题形态的行（表格行/诗句成片）不再进清单；关键词残片仅当 ≤7 词（"background information and …" 长句剔除）。gpt3.pdf 从 59 条降至 2 条（results. / Appendix C.），真实可疑标题（如 Problem Formulation）仍会进入。
- **C5 词形数量级等价**：`175 billion` ≡ `175,000,000,000`（trillion/billion/million/thousand 展开为数值后按 float 比较，原文与笔记两侧都展开），笔记写数字式而原文写词形式（或反之）不再产生 advisory 误报；数量级写错（billion vs million）仍会预警。
- 其他：selftest 新增 5 组回归单测（字母附录标题与核心标记/年份句首/不确定性收窄/作者行标题排除/C5 词形等价），全部通过；`result.json.runtime.script_versions.notes` 同步 1.3.3。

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
