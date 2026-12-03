# 引言与相关工作写作模板

## 四段式结构（缺一不可，按序承接）

1. **研究背景**：从领域脉络 → 具体问题 → 技术约束，交代"为什么现在值得做"。禁用空转铺垫。
2. **相关工作**：按 问题设定 / 方法路线 / 数据与评价方式 分组比较，同一维度对比取舍；不是按年份逐篇摘要。
3. **研究空白**：由已引工作的 共同限制 / 未覆盖场景 / 相互冲突结论 推导空白，并说明本文如何填补。
4. **贡献**：把 方法 / 实验 / 结论 压缩为可核对条目，每条在正文有锚点（章节/图/表/数字），不夸大适用范围。

## 分组矩阵（相关工作用）

| 维度 | 分组示例 | 比较要点 |
|---|---|---|
| 问题设定 | 有监督 / 弱监督 / 无监督 | 标签依赖、场景假设 |
| 方法路线 | 序列模型 / 图模型 / 检索增强 | 建模假设、复杂度、可扩展性 |
| 数据与评价 | 合成数据 / 真实数据；指标口径 | 数据规模、评价一致性 |

## 转述句式（引用落在具体论断）

- "X 等人 [3] 表明，在 Y 条件下，Z 方法达到…。"（转述结论 + 条件 + 出处）
- "与 [4] 的 A 设定不同，[5] 采用了 B 设定。"（比较句式）
- 空白推导："上述工作 [6,7] 均假设…，未覆盖…，这构成本文要解决的空白 [8]。"
- 著者—年份任务："Smith (2022) 在 Y 条件下达到…"、"与 Lee 的方法不同 (Chen, 2023)，…"。解析不到的标签会在 check 中记 `author_year_unresolved`。

## 段落承接（相邻两段共享关键词）

- 每段末尾 1–2 句埋入与下一段主题共享的关键词/概念（钩子句），后段首句回指该词。
- 常见承接：对比定位（"Compared with / Unlike / 与之不同"）、问题—回答链（前段以局限收尾，后段直接回应）。
- 机械校验对相邻两段尾/头部无共享关键词的情况记 `section_bridge_weak` 警告；短段自动跳过。

## 交叉核验（审稿模式，定稿前逐条执行）

对每条带引用的论述，回到该来源的可读文本（摘要/全文/引句定位）逐条确认引用确实支撑论断：

| 问题类型 | 判据 | 严重度 | 处置 |
|---|---|---|---|
| 引用贡献错位 | 把文献 A 的方法/结论归于文献 B | 严重 | 删除引用或改正文献，必要时修改论断 |
| 文献主题不匹配 | 引用无关领域文献支撑本领域论断 | 严重 | 替换为相关文献 |
| 引用元数据不完整 | 缺作者/年份/来源，或查不到原文 | 严重 | 元数据标 `unknown`，写入 `pending_human` |
| 摘要不足以支撑论断 | 摘要说的是 A，论断说的是 B（超出范围/概念偷换） | 中等 | 保留引用但收窄论断措辞 |
| 基础文献冒充专论 | 泛领域基础文献被当作本领域专论引用 | 中等 | 改写为"基础方法"定位，或替换 |
| 引句存在但语义存疑 | quote 命中原文但上下文不支持 | 中等 | 标 `【作者判断】` 或改写转述 |

严重项必须处置后才能 `status=ok`；中等问题记录在 `uncertainty`。`claim.quote` 命中（脚本只在该引用来源自己的原文文件中逐字核对，规范化 + 连字符容差）和 `evidence[].verified=true` 只证明"文本存在"；原文文件缺失时脚本如实标 `quote_status=source_not_provided`，转述一致仍需人工复核。语义支撑必须由上述人工/Agent 对照完成。

## 双语与格式

- `task_spec.language=en`：正文与标题用英文（Background / Related Work / Research Gap / Contributions），模板句式按英文表达；术语前后一致。
- 要求双语时先写一版，再逐句忠实翻译另一版（不概括、不删减），两稿并交，翻译对照未人工复核时写入 `uncertainty`。
- 引用格式冲突（要求 APA/Harvard 却出现 `[N]`）由 check 记 `citation_format_mismatch`，按目标格式重新渲染。

## 禁用表述四组（双语容差正则，check 真实执行）

**1. 空转铺垫（VAGUE，7 条）→ `banned_phrase_in`**
"近年来…受到广泛关注"、"随着人工智能/深度学习/大模型的发展"、"众所周知"、"越来越多的研究"、"近年来…取得长足进步"、"革命性/颠覆性/里程碑式突破"、"in recent years…has attracted (widespread) attention / with the (rapid) development of deep learning / it is well known that"。写法：具体问题 + 技术约束 + 来源，不要空转。

**2. 研究空白夸大（GAP_OVERCLAIM，6 条，空白段专用）→ `gap_overclaims_literature`**
"尚无…研究/工作/文献"、"从未/无人…研究/探索"、"首次/率先…提出/研究"、"no (prior/previous/existing) study/work has (ever) addressed…"、"the first study/work to…/to the best of our knowledge… no"、"little is known / no prior work on…"。豁免：句子限定在「所引/所审阅文献范围内」或「上述/这些工作」时不算夸大。写法：把空白限定为所引文献集合内的未覆盖场景，两票制支撑。

**3. 贡献夸大（CONTRIBUTION_OVERCLAIM，7 条，贡献段 + 本文自称句）→ `contribution_overclaim_in`**
"彻底解决/克服/攻克"、"完全解决/消除/取代"、"完美实现"、"远超/远远优于/彻底超越（所有/任何）现有…"、"outperforms/surpasses all/every/any existing baselines"、"completely/fully solves/eliminates"、"achieves perfect/100% accuracy"。注意：有出处的"当时最佳/state-of-the-art"相对表述不算夸大；绝对化领先表述必删。

**4. 占位符（PLACEHOLDER）→ `placeholder_in`**
TODO / TBD / FIXME / 待补引 / 待补文献 / 此处补引 / `[待引]` / `[?]`。交付前必须写实。

## 成稿提示：贡献动词强度校准表（8 级，check 真实执行）

贡献句动词的强度不得超过其论断映射（claim 文本/原文引句）支持的强度 ≥2 级，否则 `contribution_verb_strength_mismatch`。**proposes≠improves**：证据只支持"改进"就别写"解决/首创"。

| 级 | 强度 | 动词（中/英） | 适用 |
|---|---|---|---|
| 1 | 提及 | 概述/描述/提及/总结；describe/mention/summarize | 只做梳理 |
| 2 | 采用 | 采用/扩展/沿用；adopt/extend/follow | 沿用他人做法 |
| 3 | 改进 | 改进/提升/增强/优化；improve/enhance/boost | 增量改进 |
| 4 | 达到 | 达到/取得/获得/实现/报告；achieve/obtain/reach/report | 结果数字 |
| 5 | 提出 | 提出/引入/设计/构建；propose/introduce/design | 新方法 |
| 6 | 论证 | 证明/表明/论证/显示/验证；demonstrate/show/prove | 结论证据 |
| 7 | 解决 | 解决/消除/攻克/克服；solve/resolve/eliminate | 闭合问题 |
| 8 | 首创 | 首次/首创/开创/原创；first/novel/unprecedented | 绝对新颖 |

**成稿前逐条对照（写法口径）**：
- 默认写 4–5 级动词（达到/提出）；claim 文本或引句只出现 3 级及以下动词时，贡献句不得高于 5 级，差值 ≥2 会被拦。
- 只有论断映射/引句本身含"证明/验证"（6 级）时，贡献才可用"论证"；"解决/消除"（7 级）与"首创/首次"（8 级）需要对应强度的原文证据（如原文明确 claim 消除某问题）。
- 每条贡献的映射要选**最高强度**的 claim/quote 与之匹配，避免低强度引句被拿去撑高强度贡献句。
- 引句写不下强度证据时，把贡献句动词降级到证据支持的强度（"解决"→"改进"），或补更强证据。

## 空白五测链（gap_response_map 可选五字段）

为空白句的推导链补五个来源引用/文本锚点字段（可选，一旦填了任一字段，check 会核验链条完整）：

1. `derived_from`：空白从哪些已引文献局限推出（如 `[1,2] limitation 行 m1,m2`）；
2. `inference_scope`：推论适用范围（哪个场景/设定内成立）；
3. `consequence`：该空白对本文问题的影响；
4. `target_response`：本文哪条贡献回应此空白（贡献段锚点）；
5. `target_evidence`：本文材料中的原文证据（target_file/target_quote 位置）。

起点（`derived_from`）或终点（`target_evidence`）缺失 → fail（`gap_chain_start_missing` / `gap_chain_end_missing`）；中间环节断裂 → warn（`gap_chain_broken`）。不填五字段的旧链接不强制、不报。

## 来源 access 分级与 support 纪律

`sources.json` 每个来源由 `prep` 自动标 `access`：full_text / relevant_excerpt / abstract_only / metadata_only / second_hand / unreadable。claim_map 标 `support=direct` 时全部被引来源必须 ≥ abstract_only；metadata_only、second_hand（他人论文的二手摘录）、unreadable 只能标 indirect / summary。evidence/*.txt 若标注"该文献自身全文不在输入中/并非来源论文自身文本"，说明是二手摘录，勿写 direct。

## 六条铁律

1. **只用素材**：文献、作者、年份、数字、结论只来自给定材料；不编造。
2. **编号一致**：正文引用 `[N]` 与 sources_used 编号一一对应、连续。
3. **无引用不断言**：关于他人工作的论断必须有 `[N]`；本文观点标 `【作者判断】`。
4. **空白要推出**：空白由 ≥2 篇已引文献的缺口/冲突/未覆盖场景推出（每篇有非空 limitation，措辞与 limitation 共享 ≥2 个实词），不凭空说"尚未研究"。
5. **贡献可对照**：每条贡献对应正文方法/图表/实验结果锚点，动词强度与论断映射匹配。
6. **不确定就标注**：元数据缺失标 `unknown`，无法判断标 `pending_human`。
