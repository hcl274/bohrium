# Changelog

## 1.5.1（2026-12-03）

第七轮新论文自测（skill-tests3/writing08/input-r7，BART / T5 / XLNet 真实全文素材）：
用三篇同领域预训练论文全文（paper/*.md + evidence 节选 + refs.json 显式 access=full_text + our-method.md）跑 prep→renumber→check→finalize，手工构造英文引言草稿 + claim_map + comparison_matrix + gap_response_map，最终 `status=ok`、`fail_count=0`、`warn_count=0`、`missing_information=[]`、output_contract 回填齐全。回归确认 v1.5.0 全部校验在全新素材上成立：任务模式分流（4 模式判定 + 冲突/歧义退回 full + 子集模式不强制缺段、已写段落照查）、gap 两票制逐票词面交集（单票 `gap_under_supported`、一票无关即 `gap_not_derived`）、四组双语容差正则无真实文本误报、access 分级（full_text 保留 / metadata_only 禁标 direct）、quote 数字与否定极性拦截（真实数字 1.1→1.2 拒绝、诚实省略邻近指标/否定转述不误拒）、贡献动词强度（solve≠propose 拦截、propose=propose 放行）、空白五测链（完整不报/中间断裂 warn/起点终点缺失 fail/旧链接不报）、renumber 传播（删 T5 后正文/claim_map/matrix/gap_response_map/sources/verification 一并前移、change_log 逐号留痕）。本轮回测未发现需改动校验逻辑的缺陷，仅升级版本字符串记录本轮自测基线。

- 版本字符串：`intro.py`/`_common.py` `__version__ = "1.5.1"`；SKILL.md `version`、README 标题同步。

## 1.5.0（2026-12-03）

情报报告 writing08-intel-report.md 未实现项收尾（建议 5 五测链补全 + 建议 6 任务模式分流）：

- **任务模式分流**：`prep` 解析 task.md（+ case.json）判四种模式 `full / related_work_only / rewrite / contribution_check`（`_classify_task_mode`：显式声明 > 结构启发式 required_sections > 关键词 > 默认 full；声明子集模式但 case 明示四段全要、或多组模式词同时命中等冲突/歧义保守退回 full），写入 `task_spec.task_mode` 与 result 顶层 `task_mode`。`check`/`finalize` 按模式启用检查子集：related_work_only 只要求相关工作段、contribution_check 只要求贡献段、rewrite 按任务声明的必写章节（无声明时保守退回四段）；**凡稿件中实际出现的段落，该段内部检查照常执行**——模式只放宽「缺段」，不掩盖已写段落的问题（`_run_checks` 新增 `task_mode` 参数，check 与 selftest 仍共用同一函数）。旧 task_spec 无 task_mode 时 `_task_mode_for` 按输入 task.md 现算一次。
- **空白五测链**（`derived_from → inference_scope → consequence → target_response → target_evidence`）：gap_response_map 链接对象增补可选五字段（均为来源引用/文本锚点）；`_gap_chain_checks` 对「出现五字段任一」的链接核验链条完整性——起点/终点缺失 → fail（`gap_chain_start_missing` / `gap_chain_end_missing`），中间环节断裂 → warn（`gap_chain_broken`）；五字段全缺的旧链接不强制、不报。
- **执行口径成文**：SKILL.md Validation 第 5 条（空白两票制：三处取票顺序 + 逐票词面交集口径）、第 7 条（动词强度：贡献句最高级 − 证据侧最高级 ≥2 即拦，proposes≠improves）改写为可复核的执行口径；prompts.md 动词表升级为「成稿提示」（8 类 + 写法口径），并新增五测链字段说明。
- selftest 新增 3 组夹具：`task_mode_fixture`（4 模式判定 + 冲突/歧义退回 full）、`task_mode_check_fixture`（子集模式不强制缺段 / 已写空白段照查 / rewrite 按声明章节）、`gap_chain_fixture`（完整链不报 / 中间断裂 warn / 起点与终点缺失 fail / 旧链接不报）。
- 回归：skill-tests3/writing08 全部 5 个 harness（r3/r4/r5/r6/v14）通过；harness_r6（CLIP/MoCo/BYOL）baseline fail=0 warn=0 不劣化。
- 版本字符串：`intro.py`/`_common.py` `__version__ = "1.5.0"`；SKILL.md `version`、README 标题同步。

## 1.4.5（2026-12-03）

修复（skill-tests3/writing08 第六轮新论文自测，CLIP / MoCo / BYOL 真实全文素材诊断的 1 个「空白两票制」假阴性）：

- **空白词面交集由「并集计票」改为「逐票计票」**：`_run_checks` 中 `gap_not_derived` 原来把各支撑文献 limitation 与空白措辞的词面交集做并集，只要任一票共享 ≥2 个实词即放行，导致「一票支撑、另一票完全无关」的空白误过。现改为逐票核验：每个带引用的空白句的每篇支撑文献 limitation 都须与空白措辞共享 ≥2 个实词（CJK 二字词或 ≥3 字符拉丁词），任一票不足即判 `gap_not_derived`，与 SKILL.md「每篇有非空 limitation…措辞与支撑文献 limitation 的词面交集须 ≥2 个实词」的口径一致。
- selftest 既有 `gap_two_vote_fixture` / `gap_stopword_fixture` 在逐票口径下保持通过（原有夹具每票均已 ≥2 实词）。
- 版本字符串：`intro.py`/`_common.py` `__version__ = "1.4.5"`；SKILL.md `version`、README 标题同步。

## 1.4.4（2026-12-03）

修复（skill-tests3/writing08 第五轮新论文自测，RoBERTa / DistilBERT / ULMFiT 真实全文素材诊断的 1 个引句极性误拒）：

- **否定缩略形式不再被误判极性翻转**：`_QUOTE_TOKEN` 允许内部撇号（`doesn't`/`can't` 保持为单个 token），`_NEG_TOKENS` 补齐常见否定缩略形式（`don't`/`doesn't`/`didn't`/`isn't`/`aren't`/`wasn't`/`weren't`/`hasn't`/`haven't`/`hadn't`/`can't`/`couldn't`/`shouldn't`/`wouldn't`/`won't`/`mustn't`/`needn't`/`shan't`/`ain't`）。此前 `doesn't` 被拆成 `["doesn","t"]`，否定极性丢失，诚实转述「source: does not → quote: doesn't」会被误判 `claim_N_quote_polarity_flip` 直接拒绝；现在缩略转述判 `found_in_cited_source`，只有真正把否定改成肯定（`does` ↔ `doesn't`）才拦。
- selftest 新增 `contraction_negation_accepted` / `contraction_negation_flip_flagged` 两个断言，锁住该行为。
- 版本字符串：`intro.py`/`_common.py` `__version__ = "1.4.4"`；SKILL.md `version`、README 标题同步。

## 1.4.3（2026-12-03）

修复（skill-tests3/writing08 第四轮全新自测，Word2Vec / Paragraph Vector / ELMo 真实全文素材诊断的 1 个 renumber 误伤）：

- **renumber 同步改写 gap_response_map 的逐字摘录**：`_apply_renumber` 在传播 `source_number`/`source_numbers`（`basis_ids` 保持不变）之外，同步对 `gap_response_map.json` 每条 link 的 `gap`/`contribution` 字符串字段调用 `_renumber_text`。此前正文 `[1,2]` 被重编号压缩为 `[1-2]` 后，link 里逐字复制的 `gap` 文本仍是 `[1,2]`，`finalize` 的 `gap_response_alignment` 会误判 `located=false`（`gap_response_unlocated` / `gap_statement_not_unique`）。现在逐字摘录与正文重编号保持一致。
- 版本字符串：`intro.py`/`_common.py` `__version__ = "1.4.3"`；SKILL.md `version`、README 标题同步。

## 1.4.2（2026-12-03）

修复（skill-tests3/writing08 第三轮全新自测，ViT / U-Net / Dropout 真实全文素材诊断的 1 个误拒）：

- **quote 数值拦截不再误拒诚实省略**：模糊命中中的数字检查由「数字 token 集合不一致即拒」收窄为「引句出现源窗口没有的数字才拒」（子集方向）。诚实转述省略源句中的表号/图号或邻近指标数字（如 "Table 1"）时不再被误判为 `claim_N_quote_number_mismatch`；引句里出现原文没有的数字（数值篡改/编造）仍照拦。selftest 的 `quote_tamper_fixture` 新增 `extra_number_in_source_accepted` 断言锁住该行为。
- 版本字符串：`intro.py`/`_common.py` `__version__ = "1.4.2"`；SKILL.md `version`、README 标题及数字拦截措辞同步（Validation / failure modes 保留「引句出现源窗口没有的数字」口径）。

## 1.4.1（2026-12-03）

修复（skill-tests3/writing08 新论文自测，DCGAN/SRGAN/Faster R-CNN 真实素材诊断的 4 个问题）：

- **空白词面交集只算实词**：`_gap_terms` 新增英文停用词/功能词过滤（`_GAP_LATIN_STOP`，the/and/of/for/was/not/… 不计票），避免「the/and」这类词面重叠让推不出来的空白误过（假阴性）。
- **空白夸大英文正则容错中间修饰语**：`_GAP_OVERCLAIM` 第 4 条「no prior work … addressed」在主语与 `has/have` 之间允许 ≤40 字符修饰语（`in the field`/`to date` 等），"No prior work in the field has addressed" 现可被 `gap_overclaims_literature` 捕获。
- **quote 数字检查排除引用编号**：`_quote_tokens`/`_number_tokens` 在 token 化前剔除 `[N]/[N,M]/[N-M]` 引用标记（`_CITE_MARK`），模糊窗口里的 `[48]` 不再被误当数字 token，诚实改写（quote 本身无数字）不再被 `number_mismatch` 误拒；同时修复了因窗口 `[56]` 先行触发 number 检查而掩盖 `polarity_flip` 的问题。
- **access 分级**：`_find_sources` 保留 refs.json 的显式 `access`（此前丢弃 → 全文被降为 relevant_excerpt）；无显式 access 时 `_classify_source_access` 按正文是否含 References/Bibliography/Conclusion 章节标题（且足够长）自动判 `full_text`，否则 `relevant_excerpt`（新增 `_FULL_TEXT_HEADING`/`_looks_full_text`）。
- **英文作者声态不再误报无引用论断**：`_AUTHOR_JUDGE_HINT` 加 `re.IGNORECASE` 并扩为 we propose/present/introduce/develop/design/show/demonstrate/report/study/address/solve/contribute + in this paper，"We propose…"/"Our…" 作者自己的贡献陈述不再判 `unsourced_claim_in`，第三人称事实/经验性论断（Zhang et al. propose…）仍照拦。
- selftest 新增 5 组夹具：`gap_stopword_fixture`、`gap_overclaim_modifier_fixture`、`quote_citation_number_fixture`、`access_grading_fixture`、`author_voice_fixture`。
- 版本字符串：`intro.py`/`_common.py` `__version__ = "1.4.1"`；SKILL.md `version`、README 标题同步。

## 1.4.0（2026-12-03）

竞争情报提炼落地（情报报告 writing08-intel-report.md 第 4 节建议 1–5）：

- **空白两票制 + 词面交集**（`gap_under_supported` / `gap_not_derived`）：每个带引用的空白句须 ≥2 篇已引工作支撑、每篇有非空 limitation（comparison_matrix 行的 `limitation`、gap_response_map 链接的 `supporting_limitations`、sources.json 来源记录的 `limitation` 字段三处取票）；空白措辞与支撑文献 limitation 的词面交集须 ≥2 个实词（CJK 二字词或 ≥3 字符拉丁词），否则判「推不出来」。`cmd_check`/`cmd_finalize` 把矩阵行与 gap 链接传入 `_run_checks`（selftest 与 check 仍共用同一函数）。
- **双语容差正则四组**：`BANNED_PHRASES` 升级为四组带容差正则——空转（7 条，`banned_phrase_in`）、空白夸大（6 条，空白段专用，`gap_overclaims_literature`）、贡献夸大（7 条，贡献段 + 本文自称句，`contribution_overclaim_in`）、占位符（TODO/待补引/`[?]`，`placeholder_in`），中英双语、忽略大小写、容忍修饰词变体。
- **quote 数值篡改与否定极性拦截**（`claim_N_quote_number_mismatch` / `claim_N_quote_polarity_flip`）：引句逐字未命中时做 token 级模糊匹配（相似度阈值 0.85/0.70；纯 CJK 过短引句不模糊匹配），模糊命中中数字 token 集合不一致或否定极性相反即拒；数字与极性一致的非逐字引句按 `match=fuzzy/fuzzy_weak` 定位（`quote_status=found_in_cited_source` 语义相应收紧说明）。
- **access 分级与 support 纪律**（`claim_N_direct_support_unavailable`）：sources.json 每个来源新增 `access`（full_text / relevant_excerpt / abstract_only / metadata_only / second_hand / unreadable），`prep` 按实际可读材料自动分级（标注「该文献自身全文不在输入中/并非来源论文自身文本」的二手摘录 → second_hand；无可读正文有摘要 → abstract_only；声明 text_file 但读不到 → unreadable）；`claim.support=direct` 仅当全部被引来源 access ≥ abstract_only；`sources_used.md` 与 `result.sources[]` 逐条显示 access。
- **贡献动词强度校准表**（`contribution_verb_strength_mismatch`）：8 类强度（提及/采用/改进/达到/提出/论证/解决/首创），贡献句动词强度超过其论断映射（claim 文本或原文引句）支持的强度 ≥2 级即拦（proposes≠improves）。
- selftest 新增 6 组夹具：`gap_two_vote_fixture`、`regex_groups_fixture`、`quote_tamper_fixture`、`access_fixture`、`verb_strength_fixture`，以及 gap 经 comparison_matrix 取 limitation 的正例。
- 文档同步：SKILL.md Validation 扩为 11 条（含空白两票制第 5 条）、failure modes/自检清单补行、claim_map 增加可选 `support` 字段与 access 分级表；prompts.md 换为四组禁用表述 + 动词强度表 + access 纪律；checklist.md、result_schema.json（`access` 字段、`quote_status` 补 `rejected_number_mismatch`/`rejected_polarity_flip`）同步。
- 新增 `docs/usage-gain.md`：skill-tests3/writing08 真实案例（writing08-bert-e2e-20261201）跑「无校验基线 vs 本包」对照，量化空转句数、无引用断言数、两票制拦截数等（数字来自真实运行）。
- 版本字符串：`intro.py`/`_common.py` `__version__ = "1.4.0"`。

## 1.3.2（2026-12-01）

修复（评审意见 round-2 audit 第 1 项 + renumber 传播）：

- **renumber 自动传播**：删除来源后重编号不再只改正文/claim_map/sources，`gap_response_map`（`source_number`/`source_numbers` 字段，`basis_ids` 保留）、`comparison_matrix`（绑定被删来源的行删除并写入报告）、`sources.json` 的 `source_documents` 键与 `verification.json`（尽力同步）全部自动前移；`change_log.json` 每个移动编号各留一条记录（含被删来源一条），报告新增 `dropped_matrix_rows` / `gap_response_links_with_dropped_basis` / `moved_sources` / `rewritten_files`。
- **claim.quote 逐字核对被引来源自己的文件**：`_run_checks` 只在该引用来源的原文文件（`text/pdf_text`，规范化 + 连字符容差 `_quote_matches`）中核验引句；被引来源原文文件不在输入中（含只有摘要条目）时如实标 `quote_status=source_not_provided`（记 `claim_N_quote_source_not_provided` 警告），绝不冒充 `found_in_cited_source`；`finalize` 的 uncertainty 保留「转述一致仍需人工复核」诚实说明。
- `check`/`finalize` 在 `sources.json` 缺 `source_documents` 时用 `material_files` 重建（`_documents_for_sources`），避免引句核验被静默跳过。
- selftest 新增 `quote_file_fixture`（文件命中/未命中/文件缺失诚实标注）与 `renumber_propagation_fixture`（8 项传播断言 + change_log 逐号留痕）两个夹具。
- 版本字符串：`intro.py`/`_common.py` 增加 `__version__ = "1.3.2"`，`finalize` 写回 `result.runtime.script_versions`；`result_schema.json` 的 `quote_status` 枚举补 `source_not_provided`。

## 1.3.1（2026-12-01）

修复（来自真实论文端到端测试）：

- `_find_task_spec` 不再把 `genre` 与 `audience` 合并成一个键：此前 audience 会覆盖 genre（task_spec 中 genre 显示为 "peer reviewers"），现分别存为 `task_spec.genre` 与 `task_spec.audience`，并同时写入 `result.json` 顶层 `genre` / `audience` 字段。
- `result.json` 的 `output_contract` 不再只保留 case.json 的占位/null 模板：新增 `_fill_output_contract`，finalize 时把声明字段（如 `manuscript` / `claim_source_map` / `comparison_matrix`）用实际产物值回填，与顶层同名字段一致。
- selftest 新增 `task_spec_fixture`（genre/audience 拆分）与 `output_contract_fixture`（回填实际值）两个夹具。

## 1.3.0（2026-12-01）

新增：

- `renumber N` 子命令：删除来源后正文 `[M]`、`claim_map`、`sources.json` 统一前移，孤儿论断/清空映射写入报告与 `uncertainty`。
- `tick <requests> <elapsed_seconds>` 子命令：把模型请求数与耗时写回 `result.runtime`，效率增益可复核。
- 段落承接校验：相邻两段（背景→相关工作→空白→贡献）尾/头部无共享关键词记 `section_bridge_weak` 警告（不判 fail，短段跳过）。
- `evidence[].verified` 语义收紧：仅当「论断挂到带引用正文句 + 引句落在被引文献文本中」为 true；语义支撑由交叉核验清单人工/Agent 确认。
- SKILL.md 新增审稿模式交叉核验步骤与 resources/prompts.md「交叉核验（审稿模式）」严重度表。
- prompts.md 新增段落承接（钩子句/衔接句式）、著者—年份句式、双语与格式说明。
- checklist.md 补充承接、核验、过度断言、格式、renumber/tick 项。
- 新增 LICENSE（MIT）、CHANGELOG.md、GITHUB_URL.txt。

## 1.2.0（此前版本基线）

- 四段式模板 + 六条铁律 + 机械校验（四段齐全且按序/引用可回/分组比较/空白引用/贡献锚点/论断映射/禁用词表）。
- 16 必填顶层字段 + `missing_information` 的 result.json 骨架；status 由字段值与校验结果自洽判定。
- 引句 NFKC 规范化子串匹配；selftest 正/负例夹具。

## 吸收的既有改进（并入 1.3.0 基线的关键项）

- PDF 文本层按页读取（`pdftotext`，90 秒上限）；来源与文档按 `text_file`/文献键同名文件绑定，引句定位到文件/页/行。
- `starter_draft.md` 提前部分交付与 `finalize` 兜底（partial）。
- 著者—年份引用解析（APA/Harvard 映射回来源编号，`citation_style.py`）。
- 跨文献比较矩阵审计与空白回应对齐（`comparison_matrix.py`、`gap_response_alignment.json`）。
- 空白过度断言拦截（`gap_overclaims_literature`）、`required_sections` 支持、output_contract 字段回填。
