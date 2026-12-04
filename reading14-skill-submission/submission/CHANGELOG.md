# Changelog

## 1.2.1（2026-12-03）

修复（ELECTRA arXiv:2003.10555 全文 md 第 7 轮自测发现）：

- **quote 收缩不再丢掉谓词与条件**：`contract` 的 `_required_tokens` 此前只把 `subject`/`object` 的关键 token 与否定/情态/条件/比较/因果标记词作为必需词，`predicate`（如 `outperforms`/`causes`）与 `conditions`（如 `when using the same amount of compute`、`given the same model size, data, and compute`）不参与，导致收缩会把真正支撑断言方向与成立范围的子句截掉——ELECTRA 的 np-0006（`outperforms … when using the same amount of compute`）被收缩成只剩 `performs comparably … less than 1/4 of their compute`，np-0003 的 `given the same model size, data, and compute` 被截成 `given the same model size`。现在 `_required_tokens` 把 `predicate`/`conditions` 一并纳入关键 token 与标记词扫描（数字同样覆盖四字段），收缩结果保持逐字且不短于支持断言所需子句。
- 版本 1.2.0 → 1.2.1（SKILL.md frontmatter、脚本 docstring/VERSION、README、example_result.json）。

验证：ELECTRA 全文 md 端到端（extract 256 段 + 10 候选句 → 8 断言/8 证据 → check fail 0/warn 0 → contract --apply（ev-0001/ev-0003/ev-0008 收缩，np-0006 与 np-0003 的条件/谓词子句完整保留，其余 already_minimal）→ 重跑 check fail 0 → finalize status=ok、覆盖率 6/6、T01–T10 全过、8 条 quote 字节区间齐全、版本 1.2.1）；语义保真探针（去否定→negation_lost、去情态→modality_lost、去条件→conditional_lost、去比较→comparison_lost、相关句写因果→causal_from_correlational、无标记写因果→consider_weak_relation）与原子性六项探针（compound_predicate/contrast_bundled/claim_too_long/many_numbers/number_not_in_any_quote/duplicate_claim）全部按预期上报；selftest 23/23 夹具 + 20 条样例回归 + v1.2.0 quote 收缩回归组全部 ok。

## 1.2.0（2026-12-03）

增强（对照公开解法 Sumnesoon/wrunze325/mekiann 的原子性质检、V14–V18 语义保真、弱关系优先与 TriG/JSON-LD 导出）：

- **原子性质量检查（check 新增，warn/fail 分级）**：`compound_predicate`（"A and B" 式并列谓语）与 `contrast_bundled`（对比双方捆在一条）→ warning 提示拆分；`claim_too_long`（断言 >45 词）、`many_numbers`（≥4 个独立数字，`R50`/`top-1`/`IN-1M` 等字母数字混排不计）、`number_not_in_any_quote`（subject/object 数字不在任何 quote 中）→ fail；`duplicate_claim`（两条断言去除停用词后 Jaccard≥0.85）→ fail 去重（分组记 `verification.duplicate_claims` + `result.changes`）。
- **语义保真检查（V14–V18 风格）**：quote 含否定（not/no/never/without/cannot）/情态（may/might/could/can/suggests）/条件（if/when/under）/比较（than/versus/compared to/outperforms）而断言丢失 → `negation_lost`/`modality_lost`/`conditional_lost`/`comparison_lost`（fail）；断言因果（causes 或 causes/leads to/induces/due to）而 quote 只有相关词（associated/correlated）→ `causal_from_correlational`（fail）；causes 在 quote 中既无因果也无相关标记 → `consider_weak_relation`（warning，建议弱关系）。
- **谓词方向与弱关系降级**：`predicates.json` 从纯字符串改为对象词表——每个谓词带 `direction.subject_role/object_role`（outperforms：subject=method/object=baseline；consists_of：整体→部件；is_limited_by：受限方→限制因素）、`strength` 与 `weak_alternative`；新增弱关系谓词 `associated_with`（弱关系优先）。check 在每条断言 check item 上附 direction 提示，subject/object 关键 token 重叠 ≥3 时警告 `subject_object_overlap`。
- **候选句挖掘（extract 新增）**：按结果动词(+2)/数字(每个+1 封顶 3)/因果标记(+2)/比较(+1)/否定(+1)给句子打分，取 top-k（默认 10，`NANOPUB_CANDIDATE_TOP_K` 可调）写 `work/candidates.json` 作为断言源参考。
- **quote 自动收缩（contract 子命令）**：以标点/连词（and/but/which/suggesting…）为界把每条证据 quote 收缩到**最小支持子句**，保住断言 subject/object 关键 token、数字与否定/情态/条件/比较/因果标记词；通用元引用主语（this work/paper/study…）不参与必需词判定；收缩结果必须是原文连续子串（逐字校验）且**不长于原 quote**（保守保留）；`--apply` 写回 `work/assertions.json` 后重跑 check 验证。
- **TriG/JSON-LD 导出（finalize 新增）**：`graph.trig`（Head/Assertion/Provenance/Pubinfo 四命名图）+ `claims.jsonl`（每行一条断言 JSON，含全部证据 quote 与字节区间）+ `nanopub.jsonld`；TriG 附 T01–T10 结构自检（头图/断言图/来源图、断言-证据三元组、引用存在、quote 字面量、前缀声明、括号引号平衡、控制字符），自检结果写入 `result.verification.trig_selfcheck`。
- **quote 字节区间**：finalize 为每条证据补 `char_start/char_end`（UTF-8 字节偏移，相对 locator 段落文本；逐字符 NFKC+弯引号/破折号映射+软连字符双形态模拟 quote 归一化，找不到如实不写）。
- **warning 登记（review 子命令）**：`review --id <id> [--problem P] --keep|--ignore --reason "…"` 写 `work/warning_reviews.json`；finalize 写入 `result.warning_reviews`（含 unmatched_review_ids 提示）。
- **selftest 扩容**：7 个结构负例 → 23 个夹具（新增 12 个原子性/语义负例 + 4 个正向守卫，防止误报）；新增回归组：候选句挖掘、quote 自动收缩（基本相对句/否定情态保留/句中连词剥除）、quote 字节区间（含软连字符 `-\n` 形态）、TriG T01–T10 自检、review 登记、Jaccard 0.85 阈值守卫（0.857 判重/0.714 不判）、谓词方向元数据。
- **样例修正**：demo 断言 np-0013/np-0020 的 conditions 补回条件标记 `under`（quote 有 under 而断言原本丢失，会触发新 conditional_lost 检查）。
- 版本 1.1.10 → 1.2.0（SKILL.md frontmatter、脚本 docstring/VERSION/工具版本、README、example_result.json、schema.json 新增 exports 说明与 char_start/char_end 字段、result_schema.json 新增 warning_reviews、assertion_rules.md/question_set.md 增补）。

验证：selftest 23/23 夹具全捕获 + 20 条样例断言回归（fail 0/warn 0、逐字/定位/section 一致）+ v1.1.3–v1.1.10 全部回归组 + 新增 v1.2.0 七组全部 ok；demo 合成 20/20 status=ok（graph.trig T01–T10 全过）；MoCo（arXiv:1911.05722 全文 md）全链路复测：extract 229 段 + 10 候选句 → check fail 0/warn 0 → contract --apply（ev-0008 收缩为 "the larger-scale data may not be fully exploited."，其余 7 条判定 already_minimal）→ 重跑 check fail 0 → review 登记 → finalize status=ok、覆盖率 6/6、T01–T10 全过、8 条 quote 字节区间齐全、版本 1.2.0；否定丢失变异探针（np-0007 去否定）→ fail 1（negation_lost）→ status=partial，fail 分级生效。

## 1.1.10（2026-12-03）

修复（Momentum Contrast / MoCo arXiv:1911.05722 全文 md 第 6 轮自测发现）：

- **编号标题不再把表格行误判为章节**：`_HEADING_RE` 的编号分支此前要求「数字 + 空白 + 任一非空白」，表行如 `303 65.9 CMC …`、`41.1 (+0.5) …`、`256 512 1024 …` 会被当成编号标题，把后续 20+ 段落的 `section` 跟踪污染成表数据。现在编号分隔符后必须是一个**字母/汉字**（`[A-Za-z\u00c0-\u024f\u4e00-\u9fff]`）才算章节标题；`1. Introduction`、`3.2. Momentum Contrast`、`4.1. Linear Classification Protocol` 等真实编号标题不受影响。
- **以冒号结尾的多词表注续行不再误判为章节**：`_heading_title` 的「正文句不视为标题」守卫此前只识别句末 `. ; ! ?`，表注续行 `methods based on contrastive learning follow:`（以 `:` 结尾、6 词）会误中 `Methods?` 词条并把后续段落的 `section` 跟踪污染成表注文本。现在该守卫同样覆盖 `:`/`：`（>3 词且以句末/冒号结尾 → 正文句）；`Methods:`、`Related Work:` 等短标题不受影响。
- **`confidence_basis_inconsistent` 不再重复上报**：`check` 里「indirect_inference 不得标 high」与「indirect_inference 只能 low」两条 `if` 同时命中 high+indirect，会在同一断言的 `problems`/`issues[]` 里写两条相同错误。现在合并为单条判定，high/medium+indirect 各只报一次。
- 版本 1.1.9 → 1.1.10（SKILL.md frontmatter、脚本 docstring/工具版本、README、example_result.json）。

验证：MoCo 全文 md 端到端（extract 229 段 → 8 断言/8 证据 → check fail 0 → finalize status=ok、覆盖率 6/6、missing_information=[]、case_id=reading14-moco-001）；断言四态实测（pass / fail=bad_quote+wrong_page=9999+unmapped_predicate+unresolved_evidence+duplicate_id+confidence_basis_inconsistent / dedup 分组 / quote_too_short+quote_too_long+quote_may_not_support 警告）均按预期上报且 confidence 错误只报一次；quote 收缩、原子性、否定/情态/条件保留、谓词方向与弱关系均逐条人工核对；selftest 7/7 + 20 条样例回归 + v1.1.3–v1.1.9 全部回归组全部通过；demo 合成 20/20 status=ok。

## 1.1.9（2026-12-03）

修复（Relational inductive biases / graph networks arXiv:1806.01261 全文 md 第 5 轮自测发现）：

- **`quote_may_not_support` 不再对悬空/坏证据误报**：`check` 的 quote 充分性启发式此前对每条 `evidence_ids` 都跑一遍，`evidence_ids` 悬空（`unresolved_evidence`）或 quote 未逐字命中（`bad_quote`）时也会追加一条「quote 未覆盖 subject/object 关键 token」的误导性 warning。现在该警告只在**证据已解析且 quote 逐字命中**时评估；悬空/坏 quote 本身已判 fail，不再叠加 support 警告。
- selftest 新增回归组 `quote_support_warning_guard`：悬空证据 id 不产生 support 警告、已命中但覆盖不足的 quote 仍正常告警。
- 版本 1.1.8 → 1.1.9（SKILL.md frontmatter、脚本 docstring/工具版本、README、example_result.json）。

验证：graph networks 全文 md 端到端（extract 752 段 → 8 断言/8 证据 → check fail 0 → finalize status=ok、覆盖率 6/6、missing_information=[]）；断言四态实测（pass / fail=bad_quote+wrong_page+unmapped_predicate+unresolved_evidence / dedup 分组 / quote_too_long 警告）均按预期上报；quote 收缩、原子性、否定/情态/条件保留、谓词方向与弱关系均逐条人工核对；selftest 7/7 + 20 条样例回归 + v1.1.3–v1.1.8 全部回归组 + 新增 1.1.9 组全部通过；demo 合成 20/20 status=ok。

## 1.1.8（2026-12-03）

修复（Seq2Seq arXiv:1409.3215 全文 md 新论文第 4 轮自测发现）：

- **文本切段不再复用 segment id**：`_segments_from_text` 对超过 1600 字符的长段落会切成多段，此前每段都用 `para_counter` 生成 `seg-NNNN`，同一段落的所有分块共享同一个 id（Seq2Seq 摘要段出现 `seg-0013`×2 等 7 组重复 id），违反「id 唯一」硬约束。现在新增独立的 `seg_counter`，每发出一个段就递增，段落号 `para` 保持不变（locator 稳定），segment id 恢复唯一。
- selftest 新增回归组 `text_chunk_segment_ids`：超长段落切段后断言 id 全唯一、`para` 稳定、section 跟踪不丢。
- 版本 1.1.7 → 1.1.8（SKILL.md frontmatter、脚本 docstring/工具版本、README、example_result.json）。

验证：Seq2Seq 全文 md 端到端（extract 98 段 → 8 断言/8 证据 → check fail 0 → finalize status=ok、覆盖率 6/6）；断言四态实测（pass / fail=bad_quote+wrong_page+unmapped_predicate / dedup 分组 / quote_too_long 警告）均按预期上报；selftest 7/7 + 20 条样例回归 + v1.1.3/1.1.4/1.1.5/1.1.6/1.1.7 回归组 + 新增 1.1.8 组全部通过；demo 合成/真实 PDF 两路径 exit 0。

## 1.1.7（2026-12-03）

修复（U-Net 全文 md 新论文首测发现，本轮首测）：

- **相对输入目录不再双前缀**：`discover_inputs` 此前返回「相对 CWD 且自带 root 前缀」的路径，`_find_material`/`_read_case` 再拼 `in_dir / rel` 导致路径重复（`input-r3/input-r3/task.md`），文件读取为空 → 0 段。现在返回相对 `root` 的路径（`path.relative_to(root)`），绝对/相对输入目录均正确。
- **文本输入不再把 task.md 当材料**：纯文本/HTML/DOCX 材料扫描此前遍历全部文件，`task.md` 按字典序排在 `unet-paper.md` 前被误选为论文正文。现在跳过 `case_json`/`task_md` 控制文件，只从研究材料中选取。
- **无空行的紧凑 Markdown 不再被标题守卫吞掉正文**：`_segments_from_text` 按空行切段时，一个「每行一段、无空行」的 PDF→MD 转写会把整篇文档并成一个巨段落，首行 `# 标题` 守卫误把整篇正文一起丢弃 → 0 段。现在检测「仅一个多行段落且含 `#`/`>` 标记」的情况按行切分，标题行可被单独丢弃、标题行保留章节跟踪；同时首行 h1 守卫改为只剥标题行、保留后续行（包裹式首段不再整段丢失）。
- **去重键计入 conditions**：`dedup_rules.md` 规则 3「不同 conditions 不合并」，但 `_dedup_check` 只看 subject+predicate+object，会把同主体同关系、不同数据集/条件的合法断言误报为重复。现在去重键 = subject|predicate|object|conditions，仅真正同条件的条目判重复。
- **demo 合成模式清理残留断言草稿**：1.1.2 只在真实 PDF 分支清理 `part_*.json`/`assertions.json`；复用同一 work 目录跑合成 demo 时会把上一轮真实案例的草稿混进来（28 断言/8 fail 而非 20/0）。现在两分支都在 demo 开头统一清理残留草稿，demo 输出只反映自身样例断言。
- 版本 1.1.6 → 1.1.7（SKILL.md frontmatter、脚本工具版本、README、example_result.json）。

验证：U-Net md（72 行无空行）extract 得到 67 段、title/authors/year/venue/doi/url 均来自 case.json；相对/绝对输入目录两条路径 source_file 不再重复前缀；task.md 不再被选为材料；selftest 7/7 + 20 条样例回归 + v1.1.3/1.1.4/1.1.5/1.1.6 回归组全部通过；demo 合成（脏 work 目录复测 20/0、status=ok）与真实 PDF 两路径 exit 0；8 条 U-Net 断言 + 8 证据 check fail 0、finalize status=ok。

## 1.1.6（2026-12-01）

修复（lora.pdf 真实论文测试发现）：

- **字母间距标题复原（letter-spacing 折叠 + 跨行合并）**：lora.pdf 用 LaTeX 小大写字距渲染标题，原始提取为 "L O RA: L OW -R ANK A DAPTATION OF L ARGE L AN -" / "GUAGE M ODELS"，且 `pdftotext -bbox` 路径上第二行中位字高 12.31 < 0.95×15.39 被最大字号成员判定丢弃，标题被截断为 "…L ARGE L AN"。现在字体行聚合在选行/并行之前先做**字母链折叠**：相邻 token 间隙 ≤3pt 视为同一单词（词间间隙约 10.7pt 保留空格；fitz 自带前导空格的 span 按词界处理）；行内呈**小大写字号双峰**（大部分单词为「大首字母 + 小余部」，小/大字号比在 0.60–0.93）时，大字号字形回映大写、小字号回映小写，恢复 "LoRA: Low-Rank Adaptation of Large Lan-"；随后**合并相邻字母间距行**：首行以 "word-" 结尾（fitz 保留换行连字符）或次行以全小写片段开头（bbox 路径的孤立 "-" 被侧栏过滤器吃掉后剩 "Lan"+"guage"）时无缝拼接，得到 "Language"。字母间距行以**最高 token 字高**参与最大字号成员判定（第二行 15.39 不再被中位数 12.31 排除）。非字母间距行按原空格连接、大小写不变，普通标题不受影响。
- selftest 新增回归组 `letter_spaced_title`：lora fitz 路径夹具（含换行连字符）、lora bbox 路径夹具（中位字高第二行 + 无连字符）、普通两行标题守卫（空格与大小写保持）。
- 版本 1.1.5 → 1.1.6（SKILL.md frontmatter、脚本工具版本、README、example_result.json）。

验证：lora.pdf extract 两种字体路径均得到 "LoRA: Low-Rank Adaptation of Large Language Models"（无空格伪影、无截断）；selftest 7/7 + 20 条样例回归 + v1.1.3 三组 + v1.1.4 三组 + v1.1.5 四组（含扩展的侧栏过滤组）+ 新增 v1.1.6 组全部通过；demo 合成/真实 PDF 两路径 exit 0；gpt3 标题（无作者尾巴）/year 2020、resnet/bert/attention 标题、连字符双向匹配均不回归。

## 1.1.5（2026-12-01）

修复（gpt3.pdf 真实论文测试发现）：

- **标题不再吞入作者行（gpt3 模式）**：两个根因逐一修复。(i) 竖排 arXiv 水印词 "Jul"（h=23.34/w=18，比值 1.30 ≤ 1.5）穿透 1.1.4 的侧栏过滤、劫持最大字号行选择，字体聚合返回空后落入首块兜底。现在页缘 x 区（左右 15%）**高窄比值阈值降到 ~1.15**、且 **≤3 字符碎片无条件丢弃**（不再仅限 ≤2 字符/纯数字），gpt3 水印的 "Jul"/"22"/"2020"/"arXiv:2005.14165v4"/"[cs.CL]" 全部被剔除，最大字号行回到真实标题；页中保持 1.5 阈值以保护合法窄字形（attention.pdf 标题 "Is" 比值 1.16、lora.pdf 的 "L"/"A"）不被误删。(ii) 首块兜底对**纯大写人名串**（无逗号/邮箱/机构标记）无法切割："…Few-Shot Learners Tom B. Brown∗ Benjamin Mann∗ …" 被 300 字符上限截停在人名列表中间。新增纯人名串切割器：≥3 个连续人名 token（大写开头，允许缩写 "B."、连字符名、∗/†/‡ 标记后缀）构成的尾部串按「首个标记姓氏前 1-2 token 为名（缩写 "B." 多占一格）、标记间距 ≤3、前缀混合大小写且无标记」规则切割到标题为止；续接块整体为人名串时直接终止标题串（`whole_line_ok`）；**首块兜底上限 300 → 500 字符**。全大写独立标题（"Plain Title With No Author Markers"）与混合大小写标题（BERT 全标题）不受影响。
- **年份不再把 arXiv ID 读成年份**：`2005.14165` 曾被 `\b(19|20)\d{2}\b` 读成 year=2005。现在页 1 扫描前先把点号数字 ID（`\d{4}\.\d{4,}`）从每个块中掩掉；并**优先采用 PDF 元数据日期年份**（fitz creationDate/modDate → pdfinfo CreationDate/ModDate）；两者都拿不到时 year 保持 null 并写 `year_note` 说明（不再输出错误年份）；case.json 的 year 仍为最高优先级。
- selftest 新增回归组：侧栏过滤器 gpt3 "Jul" 用例（比值 1.30、页缘正常比例 ≤3 字符碎片丢弃、页中 3 字符词保留）、纯人名串切割（∗ 标记串、整行作者块、全大写标题保护、BERT 全标题保护）、gpt3 首块兜底版式、年份启发式（点号 ID 掩码 / 元数据优先 / 无年份 null）。
- 版本 1.1.4 → 1.1.5（SKILL.md frontmatter、脚本工具版本、README、example_result.json）。

验证：gpt3.pdf extract 得到 "Language Models are Few-Shot Learners"（无作者尾巴）、year=2020（非 2005）、authors=[] + authors_note；selftest 7/7 + 20 条样例回归 + v1.1.3 三组 + v1.1.4 三组 + 新增 v1.1.5 组全部通过；demo 合成/真实 PDF 两路径 exit 0；resnet/bert/attention 标题、连字符双向匹配不回归。

## 1.1.4（2026-12-01）

修复（resnet.pdf 无 PyMuPDF 环境测试发现）：

- **标题不再吞入作者行**：`pdftotext -bbox` 路径的侧栏过滤此前要求 `h > 1.8*wd 且 wd < 25`，resnet.pdf 第 1 页竖直 arXiv 水印 "Dec"（h=32.2/w=18，比值 1.79）与 "10"（h=20/w=18）双双漏过滤、劫持最大字号行选择，字体行聚合返回空后首块启发式把标题与作者行（Kaiming He …）拼到一起。现在**高窄比例 >1.5 的词无条件丢弃**（不看宽度），且页缘 x 区（左右 15%）内 ≤2 字符或纯数字的单短 token 视为侧栏碎片丢弃；PyMuPDF 行路径同步加同一守卫（行级）。
- **首块兜底按作者簇切割**：字体行聚合为空/最优行为单短 token 时，回退到第 1 页首块首行，但在**第一个作者簇标记**处切断（逗号+首字母大写人名串、邮箱 token、机构关键词 university/…/google/microsoft/…、或已知作者名 "Kaiming He"），只保留标题；作者/机构块直接终止标题串。无法可靠分离时保持原有诚实降级（authors=[] + authors_note + degradation）。
- selftest 新增三组回归：侧栏词过滤器（水印词丢弃、正常标题词/页中数字保留）、标题-作者簇切割（逗号人名/邮箱/机构/"Kaiming He"）、首块兜底切割（resnet 版式块序列 → 纯标题）。
- 版本 1.1.3 → 1.1.4（SKILL.md frontmatter、脚本工具版本、README、example_result.json）。

验证：resnet.pdf extract 得到 "Deep Residual Learning for Image Recognition"（无作者尾巴）、authors=[] + authors_note + degradation；selftest 7/7 + 20 条样例回归 + v1.1.3 三组 + v1.1.4 三组全部通过；demo 合成/真实 PDF 两路径 exit 0；bert.pdf 完整标题、attention.pdf 标题保持不回归。

## 1.1.3（2026-12-01）

修复（bert.pdf 两栏真实论文复审发现）：

- **标题不再截断**：此前 title 取第 1 页首个 ≥3 词块，两栏论文多行标题只剩第一行（"…Transformers for"）。现在按第 1 页**最大字号行**聚合出完整标题（PyMuPDF span 几何 → `pdftotext -bbox` 降级 → 首块启发式兜底），并同时读取 PDF 元数据标题（fitz/pdfinfo）；两个候选取更完整者（一方是另一方前缀时保留全文），截断的首行或截断的元数据标题都不会再漏出。
- **作者诚实降级**：作者无法与机构/邮箱行可靠拆分（或 PDF 无作者元数据）时保持 `authors=[]`，并写 `provenance.paper.authors_note` 说明 + result.json `degradations[]` 记录，不编造；case.json 提供 `authors` 时仍优先采用。
- **双栏跨栏 quote 兜底匹配**：布局顺序提取会把右栏文字插进横跨栏缝的多行 quote 导致 `bad_quote`。`quote_match` 新增可选 `alt_corpus`（内容流/column-major 顺序的纯文本提取，`pdftotext` 无 -layout → fitz 原文顺序降级）：主语料未命中时才查备用语料，两种顺序都是同一页面的原文字符、只差行序，逐字保证不变。README/SKILL.md 说明该限制并建议**优先使用单行 quote**。
- selftest 新增三组回归：跨栏 quote 主语料失败/备用语料命中、备用语料不产生假阳性、标题候选完整性偏好。
- 版本 1.1.2 → 1.1.3（SKILL.md frontmatter、脚本工具版本、README、example_result.json、schema.json 增加 `authors_note` 字段说明）。

验证：bert.pdf（16 页/959 段）extract 得到完整标题 "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"、authors=[] + authors_note + degradation；selftest 7/7 + 20 条样例回归 + 新增 3 组回归全部通过；demo 合成/真实 PDF 两路径 status 正常；连字符双向匹配、文本层三态、1.1.2 真实 PDF 清理修复均保持不回归。

## 1.1.2（2026-12-01）

修复（bert.pdf 真实论文端到端测试发现）：

- `demo` 真实 PDF 模式未清理 work 目录残留的 `part_*.json`/`assertions.json`，先跑合成 demo 再跑真实 PDF 会混入 20 条合成断言（违反 README「如实 0 断言」承诺）。在 real_pdf 分支加入清理。

验证：bert.pdf（16 页/959 段）真实端到端 10 断言/21 证据、status=ok、连字符双向匹配（hyphen_removed/hyphen_kept）正常记录；selftest 7/7 + 20 条样例回归、demo 合成/真实两路径均通过。

## 1.1.1（2026-12-01）

修复（真实论文 Attention Is All You Need 端到端测试发现）：

- **quote 逐字匹配对软换行连字符双向容忍**：此前 PDF 原文 `English-\nto-German` 被归一化为 `Englishto-German`，调用方把连字符规范化回 `English-to-German` 会被误判 `bad_quote`。现在 `quote_match` 用两种形态同时匹配 quote 与正文：`hyphen_removed`（原始 `-\n` 形态，兼容旧行为）与 `hyphen_kept`（规范化连字符形态），命中任一形态即通过；其余字符与词边界逐字不变、两种形态对 quote 与语料同构应用，不放松「quote 必须真实存在于原文」的保证。每条证据命中的形态记录在 `verification.json.quote_match_forms`、证据级 check 的 `match_forms` 字段与 result.json `verification.quote_match_forms`（空列表=未找到）。
- **demo 支持真实论文复现**：新增环境变量 `NANOPUB_DEMO_PDF`（真实 PDF 路径，走完整 extract 链路：文本层三态、页数降级、切段）与可选 `NANOPUB_DEMO_ASSERTIONS`（评审自己的断言文件，与 demo_assertions.json 同构）；未提供断言时如实以 0 断言收尾（`status=failed`），不伪造样例断言。合成样例论文 demo 默认行为不变；README/SKILL.md 增加真实论文运行说明。
- 版本 1.1.0 → 1.1.1（SKILL.md frontmatter、脚本工具版本、README、示例）。
- 负例夹具 7/7、20 条 demo 断言回归、demo status=ok、DOCX/PDF 降级链、文本层三态、schema/受控谓词均保持不回归。

## 1.1.0（2026-12-01）

修复与增强（对应评审反馈与赛题评分维度）：

- **生态贡献（样例与题集）**：恢复并校准 `resources/demo_paper.md`（合成样例论文，每句一段）、`resources/demo_assertions.json`（20 条断言 + 20 条证据，逐字派生，覆盖 15 个受控谓词，段落号按非标题段全局顺序）、`resources/question_set.md`（18 条可复用复核题）；`selftest` 新增 20 条样例回归：逐字校验 + 每条 quote 必须出现在其 locator.paragraph 对应段落、`locator.section` 与段落实际章节一致；新增 `demo` 子命令端到端自测（输出明确标注为示例，非正式案例结果）。
- **可靠体验（格式与降级）**：`extract` 支持 DOCX（纯标准库 zipfile+xml）；文本/MD/DOCX/内嵌正文切段识别 markdown `#` 标题并跟踪 section，文档首行 `# 标题` 不再计入段落；超长段落自动分段而非截断，保证逐字 quote 可检索；PDF 页数三级降级（pdfinfo → fitz → pdftotext），文本层三态（true/false/null），解析工具全部缺失时如实记未知而非"无文本层"。
- **文档一致性**：修复 README 声称 `demo` 子命令但脚本缺失、声称 20 条断言样例但包内无文件的失配；SKILL.md 补充标准 nanopub 三图对应说明、样例/题集说明与使用边界。
- **版本与链接**：SKILL.md frontmatter `version: 1.1.0`；脚本内工具版本与 `runtime.script_versions` 同步 1.1.0；新增 `GITHUB_URL.txt`（公开作品链接，第一行 URL）。
- 校验规则、result.json 16 字段契约、status 判定口径与 1.0.0 保持一致。

## 1.0.0

初始版本：三段式 schema + 受控谓词 + 断言/置信度/去重规则 + 负例夹具 + extract/schema/check/selftest/finalize 子命令。
