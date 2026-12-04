# CHANGELOG

## 1.4.1

- **verify.py 硬失败回传修复**：`masked_token_missing`/`masked_token_unknown`（S10）与 `source_hash_mismatch`（S11）是在 `check_segment()` 返回之后才追加进 `checks[].failures` 的硬失败，但 `chk["pass"]` 未随追加重算——它们只写进 `checks` 明细，却不进 `fail_count`/`failed_segments`/`coverage`。后果：agent 按 SKILL 第 6 步只读 `failed_segments` 重译时会漏掉「只丢了专名占位符」或「译错段（哈希不一致）」的段落；`source_hash_mismatch` 场景下 verify stdout 甚至报 `fail_count=0` 而 finalize 却记 required 缺口，两处口径不一致。现在追加完所有硬失败后重算 `chk["pass"] = not chk["failures"]`，S10/S11 硬失败正确进入 fail_count/failed_segments/coverage（与 finalize 的 required 缺口口径一致）。原 selftest 31 组 `ok:true` 全过（旧断言扫描 `checks` 明细，未发现此口径差）。
- 回归：input-r7（BART 全文，v1.4.1 遮蔽路径）真实中文样本（标题/作者块/摘要/引言）跑通 prepare→gen_translations→verify→finalize：113 段、19 完成、94 显式 skipped、fail 0、warn 0、术语一致率 1.0、source_hash 账本 0 缺失、S4 数字多重集 0 缺失、S10 占位符守恒 0 缺失、S12 长度比 0 误报；translation.md 回填后 0 残留占位符、花括号邮箱 `{mikelewis,yinhanliu,naman }@fb.com`/URL/arXiv/`6 ROUGE`/`1.1 BLEU` 逐字恢复。负例复测：丢专名占位符 `⟪P5⟫`(BERT) → fail_count=1 + `masked_token_missing` + finalize required 缺口；错 source_hash → fail_count=1 + `source_hash_mismatch` + failed_segments；截短译文 → `length_ratio_off=0.03` warning；重复年份多重集 `2017` 丢一个即捕获、双保留不误报。
- 版本 1.4.0 → 1.4.1（SKILL.md frontmatter 与 `finalize._SCRIPT_VERSIONS`/`runtime.script_versions` 同步）。

## 1.4.0

- **译前占位符遮蔽（源头防改数，最重要）**：`prepare.mask_text` 把数字/单位后缀/量级词（`400 million`、`110M`、`25 C`、`12.4%`）/公式编号 `(N)`/引用标记 `[N]`/作者-年引用 `(Dai & Le, 2015; Peters et al., 2018; …)`/专名（含数字字母串 GPT-3、驼峰 ImageNet、全大写缩写 OCR，句尾标点不入遮蔽区）/URL/DOI/邮箱 替换为 `⟪Pn⟫`，逐段产出 `masked_text` 与 `mask_map`（`{placeholder, original, kind}`）；agent 只译占位符外文字、占位符原样保留（SKILL.md 第 4 步改为遮蔽工作流）；`finalize` 从译文按 `mask_map` 回填并核对数量守恒——**缺占位符/未声明占位符 = required 缺口（硬失败，status 不得判 ok）**。译文不使用占位符时走旧路径（S4–S9 译后核验）兜底，行为与 ≤1.3.11 完全一致。数字与字母粘连的 token（GPT-3/ResNet-50/16x16/arXiv:2103.00020v1）整体遮蔽不拆开。新增 selftest 夹具 `mask_unit_roundtrip`（遮蔽-还原逐字守恒）/`mask_pipeline_roundtrip`（遮蔽路径 e2e：回填后 status=ok、translation.md 无残留占位符）/`mask_pipeline_missing_placeholder`（吞掉一个数字占位符 → failure + required 缺口 + status≠ok）。
- **段级 source_hash 账本**：`prepare` 每段写 `source_hash`（`_common.compute_source_hash`：NFKC 归一+去全部空白的 sha256）；译文清单必须逐段携带 `source_hash`——与源段指纹不一致（译错段/旧版源文）→ `verify` failure + `finalize` required 缺口；未携带不压 warn_count、计入 `verification.source_hash_missing` 清单；显式 `status=skipped` 的段落豁免 no_translation 硬失败与重译循环，但仍如实计覆盖率缺口（required 记入 `missing_information`）。新增 selftest 夹具 `source_hash_ledger`（NFKC 指纹稳定、错哈希捕获、skipped 豁免但留缺口）。
- **长度比与语气核验**（`verify.py` S12/S13）：译文/原文字符比**方向感知**——en2zh 越出 0.2–1.5、zh2en 越出 0.45–3.5 → `length_ratio_off` warning（英译中正常比 0.26–0.7，若沿用 0.45 下限会全线误报，CLIP 真实译文实测校准）；hedge 双语计数（may/might/could/possibly/likely/… vs 可能/也许/或许/大概/…）差 ≥3 → `hedge_shift` warning；否定双语计数（not/no/never/without/… vs 没有/不会/无法/无需/未能/缺乏/…，多字词口径防「不同/理想情况下」单字噪声）差 ≥4 → `negation_shift` warning。新增 selftest 夹具 `length_hedge_checks`（两个方向的越界捕获 + 正常译文零误报）。
- **DOCX 材料支持**（仅标准库）：`prepare.extract_docx_paragraphs` 用 `zipfile` 读 `word/document.xml`，`w:p` 切段、`w:t` 顺序拼接、`w:tab`/`w:br` 转换、XML 实体反转义、`w:pStyle`（Heading*/Title/标题）判 heading；接入 `find_material`（`.docx` 优先于 txt/md，`task.md` 仍排除）。仅支持纯文本段落（表格内文字/文本框/图片公式对象不提取），限制已写入 SKILL.md/README 并在失败时记 `degradations`。新增 selftest 夹具 `docx_material`（最小 docx zip → 段落切分/样式判 heading/遮蔽与哈希齐备）。
- 文档：新增 `docs/usage-gain.md`（无 skill 基线 vs 本包：翻译篡改率/漏段率对比，CLIP 真实材料构造缺陷注入实测）；SKILL.md 更新遮蔽工作流/S10–S13/占位符语义与失败模式表；README/CHANGELOG 同步。
- 回归：input-r6（CLIP）旧路径全链路与参考结果逐字段一致（status=partial、fail 528、warn 0、93/621 段、missing_information 529、evidence 108、summary 逐字相同）；遮蔽路径冒烟（占位符全保留 → translation.md 回填后 0 残留占位符、400 million/1.28 million/花括号邮箱/arXiv 编号逐字恢复）；r3/r4/r5 段结构逐一相同、r4/r5 全链路结果与参考一致；selftest 20 组 `ok:true` 全过。
- 版本 1.3.11 → 1.4.0（SKILL.md frontmatter 与 `finalize._SCRIPT_VERSIONS`/`runtime.script_versions` 同步）。

## 1.3.11

- S6 引用/公式编号核验归一化全角-半角括号（verify.py，`_norm_marker_text` + `_CITE_RE`）：此前只做去空白比较，中文译文常见的全角写法「（2017）」「［16,17］」与原文半角「(2017)」「[16,17]」语义等价，却被误判为 `formula_numbers_missing`/`citations_missing`；`_CITE_RE` 同时补充匹配全角方括号源文（与公式编号的全角括号源文识别对齐）。新增 selftest 夹具 `citation_formula_fullwidth_marker`（正例全角等价不误报 + 负例缺失仍捕获）。
- finalize 引用核验与 verify S6 同口径归一化（finalize.py，`_norm_marker_text`）：此前 `_key_tokens_missing` 用裸子串 `t not in zh`，既不归一化空白也不归一化全角——"[16, 17]" 与 "[16,17]"、"［16,17］" 等价写法被误判缺失，导致 `evidence[].verified` 被错误置否、无 required 缺口却降级 partial。现在去空白 + 全角→半角后比较，与 SKILL.md「空格差异不误报」在 finalize 证据核验路径保持一致。
- 版本 1.3.10 → 1.3.11（frontmatter 与 `runtime.script_versions` 同步）。

## 1.3.10

- S7 术语一致率的「术语出现」判定改为整词匹配（verify.py，`_term_occurrence_re`）：此前用裸子串 `term in text`，短缩写会被无关英文词的内部子串命中——Neural ODE 自测中锁定术语 `ODE` 命中 `models`/`decoders`，导致这些不含 ODE 概念的段落被要求出现「常微分方程（ODE）」而误报术语不一致（一致率被压到 0.941）。现在按词边界整词匹配、末词允许复数 `s/es`：`ODE` 只命中 `ODE`/`ODEs`/`ODE-Net`，不再命中 `models`/`decoders`；多词术语仍支持复数（`neural network`→`neural networks`）。新增 selftest 夹具 `glossary_acronym_whole_word`。
- 邮箱保护令牌支持花括号多用户邮箱（prepare.py + verify.py）：`{rtqichen, rubanova, jessebett, duvenaud}@cs.toronto.edu` 这类 arXiv 常见写法此前不被 `_EMAIL_RE` 识别，`segments[].protected` 为空、S6b 也不会核验，邮箱被改动/丢失都不会报 `protected_token_missing`。现在 `_EMAIL_RE` 增加 `\{[^{}@\s][^{}@]*\}@…` 分支，prepare 落 `protected`、verify S6b 强制逐字核验。新增 selftest 夹具 `email_braced_protected`。
- 版本 1.3.9 → 1.3.10（frontmatter 与 `runtime.script_versions` 同步）。

## 1.3.9

- S4 数字核验改为**多重集**守恒（_common.py，`missing_number_tokens`）：此前用 `set` 成员判断，原文同一数字出现两次（如 ELMo 引言 "Peters et al., 2017; McCann et al., 2017" 的两个 2017）而译文只保留一次时不会判缺失；现在精确匹配与量级缩放匹配都会把命中的译文候选标记为已消费，重复数字必须逐一找到未消费的候选，否则计 `numbers_missing`。新增 selftest 夹具 `numbers_multiset_duplicate`（重复数字丢失必须捕获、两个都在不误报、10,000↔10000 写法差异不误报）；原全部 selftest 保持通过。
- 标题检测支持 sentence-case 标题（finalize.py）：ELMo 标题 "Deep contextualized word representations" 只有首词大写，`_title_run_span` 只取到 "Deep" 一个词而被漏掉，随后把 Title-Case 机构行 "Allen Institute for Artificial Intelligence" 误当标题。现在若首个非样板候选是「首词大写 + 其余全小写词」的 sentence-case 标题，优先取它，不再被后文机构行顶掉（`_sentence_case_title_ok` + `_title_meta` 首候选优先）。新增 selftest 夹具 `title_sentence_case`；attention/LoRA/BERT/ViT 等 Title-Case 标题行为不变。
- 版本 1.3.8 → 1.3.9（frontmatter 与 `runtime.script_versions` 同步）。

## 1.3.8

- 纯文本/HTML 材料发现跳过 task.md（prepare.py）：`find_material` 按字母序扫描目录时，`task.md`（任务说明）会抢在真实材料（`vit.md` 等）之前被当作正文。现在 `discover_inputs` 归类的 `task_md` 一律排除，材料发现只取科研材料文件（ViT 全文首测复现：准备阶段曾把 task.md 切成 3 段、方向误判 zh2en）。
- S7 术语一致率不再把「未译段」计为术语不一致（verify.py）：`check_glossary_consistency` 只核对有译文的段落，无译文或 `〔待补:〕/〔未译:〕` 占位段跳过。此前部分翻译时，case 自带术语在未译章节出现会被当作 mismatch（BERT 旧案例 8 条术语一致率被压到 0.125；修复后按「术语出现的每段*译文*内出现」口径统计）。
- 标题块尾巴无作者信号时不再伪造作者（finalize.py）：`_extract_authors_from_tail` 在尾巴里没有 `∗†‡§`/邮箱/花括号机构块时直接返回空。此前 ViT 标题 "An Image is Worth 16x16 Words: Transformers…" 的尾巴被逐词当人名簇，伪造 authors="Words Transformers, Image Recognition, Scale"；现在 authors 置空并诚实标注（title 仍为启发式前缀 "An Image is Worth"，数字内嵌标题的截断为已知限制）。
- selftest 新增回归：`material_skips_task_md`、`title_embedded_number`、`glossary_skip_untranslated`；原 15+ 组全部保持通过。
- 版本 1.3.7 → 1.3.8（frontmatter 与 `runtime.script_versions` 同步）。

## 1.3.7

- 标题块验收修复（finalize.py，attention.pdf v7 回归）：标题行与 arXiv 前缀合并时（"Attention Is All You Need arXiv:1706.03762v7 [cs.CL] 2 Aug 2023 Ashish Vaswani∗ …"），`_title_run_accepted` 曾因 run 之后是 arXiv/日期类 token 而整行拒收，回退到错误行（title="Conference on Neural Information Processing Systems NIPS"、authors="Long Beach"）。现在 arXiv:…/[cs.CL]/年份/月份/日期与作者标记粘连名（"Vaswani∗"）都视为「可裁剪尾巴」：title 取 run 本身、尾巴交给作者解析（纯数字括号 "[12]" 引用不算尾巴）；run 内混入月份等日期水印时从该 token 处截断。
- 作者提取加固（finalize.py）：上标作者标记与名字粘连（attention.pdf v7 的 "Vaswani∗"/"Gomez∗†"/"Polosukhin∗‡"）先剥尾随标记、名字入簇后立即 flush，不再把 "Ashish" 单独当成作者；机构模式内前一个 token 为全小写字母词（"University of Toronto" 的 of）时保持机构模式，防把机构名尾词误当作者。attention.pdf v7 现在完整提取 8 位作者（Ashish Vaswani、Noam Shazeer、Niki Parmar、Jakob Uszkoreit、Llion Jones、Aidan N. Gomez、Łukasz Kaiser、Illia Polosukhin），title="Attention Is All You Need"。
- 诚实降级（finalize.py）：标题/作者提取失败或明显错误时（title 为空、不含任何标题样式词，或 authors 为空）在 result 级记录 degradation（where=finalize.title_meta）并在 document.notes 追加说明，不再静默无痕（此前失败时 status 照常判 ok、不留任何痕迹）。
- selftest 新增夹具：`title_arxiv_merged_real`（attention.pdf v7 真实合并标题块全文，含 arXiv 前缀与粘连标记）与 `title_degradation_on_failure`（全小写正文 → title 明显错误 → degradation+note 必须落盘）；`negative_empty_input` 追加标题降级断言。原 15 组全部保持通过。
- 版本 1.3.6 → 1.3.7（frontmatter 与 `runtime.script_versions` 同步）。

## 1.3.6

- verify/finalize 数字口径统一（finalize.py + _common.py + verify.py）：S4/S5/S5b 核验核心（整词数字 token、千分位归一化、×10^k 量级缩放等价、单位等价换算）移入 `_common.py` 作为共享实现，`verify.check_segment` 与 `finalize._key_tokens_missing` 复用同一份逻辑。修复「verify 通过、finalize 误罚」：合法量级改写 "4.5 million"→"450 万" 此前 verify S4 判通过，但 finalize 用裸子串匹配把 '4.5' 判缺失 → evidence 未核验 → required 缺口压成 partial；现在两条路径同口径，合法改写不再被罚，丢量级词的 "4.5 million"→"450" 仍被捕获。新增 selftest 夹具 `finalize_magnitude_rewrite`（finalize e2e：evidence 全 verified、无 required 缺口、status=ok，含负例对照）。
- 标题误分类修复（prepare.py）：编号行（"5 Training"、"3.2.1 Scaled Dot-Product Attention" 等）不再"有编号即标题"，改按收紧规则验收——编号后须为已知章节词 / Title-Case 短语 / ≥2 个内容词（小写非功能词 ≤1），并拒绝：编号整数部分为 0 或为年份、编号后以数字/小写/符号开头、含 URL/arXiv/邮箱 token、含纯年份 token、被数字/符号 token 主导、句散文行（≥2 小写非功能词）。行内数学下标（"1 n"）、表格行（"1024 128 …"、"1 512 512 5.29 24.9"）、脚注 URL 行（"1 http://…"）降级为独立正文段（不并入相邻段落，段号结构不变：attention 仍 458 段、bert 仍 642 段、lora 仍 1012 段、resnet 仍 578 段，heading 数 45→24 / 61→20 / 76→21 / 44→12）。新增 selftest 夹具 `heading_noise_tightened`。
- resnet.pdf 首页合并块（标题+摘要+图注标签合一行）：保持诚实处理——title 取作者簇之前的标题部分（"Deep Residual Learning for Image Recognition" 正确）、authors 置空并在 document.notes 说明，不作强制分离（记录为已知限制）。
- 版本 1.3.5 → 1.3.6（frontmatter 与 `runtime.script_versions` 同步）。

## 1.3.5

- 单栏文档页边水印剔除（prepare.py）：arXiv 竖排水印词（"2023"/"24"/"[cs.CL]"/"arXiv:…"，x1≤10% 页宽）此前只在双栏文档剔除，v1.3.5 起单栏文档同样剔除——attention.pdf 首页 "2023"/"[cs.CL]" 不再混进标题-作者段打断作者提取；右侧对称水印（x0≥90%）仍只在双栏剔除（单栏右侧常是浮动图/公式，如 LoRA 首页重参数化图）。剔除后整行变空的纯水印行：会并入相邻正文段的一律丢弃，孤立的保留独立成段（lora 仍 1012 段、attention 仍 458 段，bert 仍 642 段）。
- 作者提取加固（finalize.py）：标题块合并行的页边水印残片（年份/[cs.CL]/arXiv:…/月份/页码数字）直接跳过，不截断作者簇解析；`_extract_authors_from_tail` 容忍中间名缩写（"Aidan N. Gomez"）与拉丁扩展字母（"Łukasz Kaiser"），机构区（机构词/邮箱/花括号之后）跳过直到作者标记或新起的人名行；attention.pdf 标题块完整提取 8 位作者（Ashish Vaswani 等）。authors 无法提取时必写诚实说明（`document.notes`），不再静默置空。
- 同后缀量级缩放逃逸修复（verify.py）：×10^k 缩放只在「数值缩放被不同量级后缀抵消、真实值不变」时合法——36M↔0.036B（×10^-3 数值、M→B ×10^3 量级）合法；36M→360M（同后缀 M 改数）与裸数字 36→360 必须捕获；量级词改写（175 billion↔1750 亿）不误报。新增 selftest 夹具：36M→360M 捕获、36M↔0.036B 不误报、175 billion↔1750 亿不误报、裸数字 36→360 捕获。
- 公式误分类修复（prepare.py）：含数学符号（∑/∈/→ 等）的完整句散文不再判为公式段——命中「句尾标点+大写续句」或常见散文功能词（the/of/and/with/we/each…）即按正文分类，照常参与 S7/S8/S9 核验；只有无成句散文的纯公式块才是 formula（attention.pdf 上 26 处公式段中 15 处混排散文句改判 text，其中测试范围内 7 处："Encoder: The encoder is composed of…"、"d = d = d /h = 64. Due to…" 等）。改判段保持独立单元、不并入相邻段落，bert/lora/attention 段数与旧版一致。
- 版本 1.3.4 → 1.3.5（frontmatter 与 `runtime.script_versions` 同步）。

## 1.3.4

- 标题提取修复（finalize.py）：`_title_run_span` 不再把候选 run 硬截断为前 15 词（截断后验收被拒、落到后文误取 "Bidirectional Encoder Representations from"）；改为完整返回 run 后先做「行内作者簇裁剪」——当 run 与作者/机构/邮箱合并在同一行且 tail 带作者标记/邮箱/花括号时，在 run 内第一个机构关键词（Google/Microsoft/University 等）之前的连续人名簇处裁出标题前缀，用原始 token 重建（保留 "BERT:" 冒号等原文标点）；前缀须 ≥4 词、不以功能词结尾且含非人名锚点，否则宁可整 run 保留也不误裁；`_title_run_accepted` 追加邮箱/花括号尾随的合并行验收。bert.pdf（bbox 回退路径）`document.title` = "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"，作者名单无标记分隔无法可靠切分时 authors 置空并在 `document.notes` 说明。
- 量级缩放收紧（verify.py）：×10^k 缩放只在「译文候选数字与原文数字携带同类显式量级」时成立——单位后缀数字（110M 的 M）只能匹配译文里同样紧贴 B/K/M/G 后缀的候选（110M↔0.11B 合法），量级词（175 billion）只能匹配译文里同样后带量级词的候选（175 billion↔1750 亿 合法，中文量级词允许黏连"亿参数"）；单位后缀数字不再经缩放匹配裸数字，110M→120M 不再被 "SQuAD 1.1" 的版本号 1.1 放行。新增 selftest 夹具：110M→120M（含 SQuAD 1.1）必须捕获；5 mg↔0.005 g、175 billion↔1750 亿、110M↔0.11B 合法改写不误报。
- bbox 回退防串栏（prepare.py）：pdftotext -bbox 同一 y 桶内的词先按 x 间隙分行再成块。双栏文档（跨页检测出栏间沟槽）内：① 页边水印词（arXiv 竖排 "2019"/"24"/"[cs.CL]"，x1≤10% 页宽）剔除；② 跨沟槽的水平间隙按「两侧最大间隙的 1.25 倍」判定拆行（作者名单等通栏行两侧都有相当的大间隙、不拆），且左词恰止于本页左栏边缘、右词恰始于右栏边缘（±1.5pt）时必拆（"…can only be|the corpus…" 类混行）；③ 段落合并追加按 x 区间重叠（容差 6pt）的门槛（仅在检测到沟槽的文档启用），被居中规则误归 col 0 的右栏短行不再并入左栏段落。修复 bert.pdf 的 "2019 tion model called BERT…"、"Abstract There are two…" 等左右栏同行混排；单栏文档（LoRA、注意力论文，无沟槽）路径不变，段结构保持 1.3.3 一致（lora 1012 段、attention 458 段）。
- 版本 1.3.3 → 1.3.4（frontmatter 与 `runtime.script_versions` 同步）。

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
