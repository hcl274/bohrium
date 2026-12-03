---
name: intro-related-work-writing
description: 基于给定素材（论文/摘要/文献库）写出可直接进论文的引言与相关工作四段式（研究背景/相关工作/研究空白/贡献），引用落在具体论断、相关工作按问题/方法/数据分组比较、空白由已引文献缺口推出、贡献有正文锚点，交付可复核的来源清单与论断—来源映射。当任务涉及引言写作、相关工作、研究背景、研究空白、贡献表述、综述草稿时使用。触发词：引言、相关工作、研究背景、研究空白、贡献、related work、introduction、literature review。
version: 1.5.0
license: MIT
---

# 引言与相关工作写作 Skill

> **先逐条读 `/input/case.json` 的 `output_contract`，抠出确切文件名 / 列名 / JSON key**；`result.json` 必须原样回填 output_contract 全部键，`case_id` 从输入递归定位，绝不写死。题面指定的体裁、受众、引用格式、目标期刊优先级高于本文件示例字段。

基于给定素材写可直接进论文的引言与相关工作。四个硬约束（题面"立得住/分得清/说得实/对得上"）：

- **立得住**：背景指向真实脉络与具体未解决问题，不是"近年来受到广泛关注"式空转铺垫。
- **分得清**：相关工作按 问题/方法/数据 分组比较，不是按年份逐篇摘要。
- **说得实**：空白由已引文献缺口/冲突/未覆盖场景推出；断言有证据或标 `【作者判断】`。
- **对得上**：贡献与本文方法/图表/结果一一对应；引用元数据可逐条核对。

## Workflow

### 运行契约（Harbor）

| 项 | 值 |
|---|---|
| 输入 | `/input`：素材（论文/摘要/文献库 `.bib/.ris/.json`）、`case.json`（可能带目标期刊、语言、引用格式、体裁、受众）、`task.md` |
| 工作 | `/app/work`：`sources.json`、`task_spec.json`、`manuscript.json`、`claim_map.json`、`change_log.json`、`verification.json` |
| 输出 | `/app/output`：`manuscript.md`、`sources_used.md`、`claim_source_map.md`、`change_log.md`、`result.json`（16 必填字段 + `missing_information` + `output_contract` 回填 + `case_id`） |
| 状态 | `ok` / `partial` / `failed`（由字段值与校验结果算出） |
| 预算 | 64 次模型请求 / 900 秒 / 单次 16384 token |

### 编号步骤（脚本 + Agent 写作 + 机械核验）

1. **建来源库**：`python3 <skill_root>/scripts/intro.py prep`。发现并解析素材，建立逐条来源记录（编号/标题/作者/年份/venue/DOI），同时从 `case.json` 提取目标期刊/语言/引用格式到 `work/task_spec.json`。
2. **写案例要求的稿件**：全篇任务按下面"逐段可执行模板"写 `work/manuscript.json`（`{"text":"…","source":"…"}`）。
3. **写论断映射**：每条关于他人工作的论断写进 `work/claim_map.json`（见"论断映射 schema"）。
4. **可选预检**：`python3 <skill_root>/scripts/intro.py check`。校验四段齐全且按序、每条 `[N]` 可回来源、相关工作有分组比较、空白两票制+词面交集（每个带引用空白句 ≥2 篇已引工作且每篇有非空 limitation，措辞与 limitation 共享 ≥2 个实词）、贡献有锚点+动词强度匹配、论断可映射、无空转/夸大/占位（四组双语容差正则）。
5. **只改 fail 项**：读 `work/verification.json` 的 `issues[]`，补引用/补分组/删空转/补锚点/补映射，重跑 check，直到 `fail_count=0` 且 `missing_information=[]`。
5a. **限制研究空白的范围**：写明已审阅文献、具体设定或未覆盖场景，逐条核对依据。用已引文献支持针对该文献集合的陈述，避免推成整个领域没有研究。
6. **审稿模式交叉核验（定稿前）**：对每条带引用的论述，逐条确认引用确实支撑该论断（见 resources/prompts.md「交叉核验（审稿模式）」）：引用贡献错位/摘要不足以支撑/文献主题不匹配按严重度处置；`claim.quote` 由脚本逐字核对该引用来源自己的原文文件（规范化 + 连字符容差），逐字未命中时做模糊匹配（token 相似度 0.85/0.70），引句出现源窗口没有的数字或否定极性相反直接拒绝（`claim_N_quote_number_mismatch` / `claim_N_quote_polarity_flip`），命中只证明文本存在，仍需读上下文判断语义支撑；原文文件缺失时脚本如实标 `source_not_provided`（不冒充已核验），转述一致仍需人工复核。
7. **收尾并核验终稿**：`python3 <skill_root>/scripts/intro.py finalize`。组装 `manuscript.md` + `sources_used.md` + `claim_source_map.md` + `change_log.md` + `result.json`（`evidence` 由 claim_map 自动生成，`missing_information` 列出空必填字段，`status` 由字段算）。

案例明确在 `required_sections` 或任务的「必写章节」中指定部分章节时，仅检查这些章节是否齐全。全文任务仍检查四段。没有必须单独运行 `check` 的依赖，`finalize` 会读取并核验当前稿件。仅被引用的来源缺元数据时记为缺口。原文不可获得时保留告警，有原文但引句错误或引用无对应论断仍须修正。

### 任务模式分流（prep 自动判定，v1.5 起）

`prep` 解析 `task.md`（+ `case.json`），按「显式声明（case.json 的 `task_mode`/`mode` 或 task.md「任务模式：」行）> 结构启发式（`required_sections` 只声明相关工作/贡献）> 关键词（改写/仅相关工作/核对贡献）> 默认 full」判出四种模式之一，写入 `task_spec.task_mode` 与 result 顶层 `task_mode`：

| 模式 | 判定信号（关键词+结构） | 最小交付 | check 检查子集 |
|---|---|---|---|
| `full` | 默认；四段式任务 | 四段稿件 + claim_map + 矩阵/空白回应 | 全部检查（Validation 1–12） |
| `related_work_only` | 「仅/只需要写相关工作」、required_sections 只声明相关工作 | 相关工作段（问题/方法/数据分组比较）+ claim_map | 引用可回、分组比较、禁用语、论断映射、quote 逐字核对、access 纪律；**不强制四段与贡献段**（无 `missing_section` 计 fail） |
| `rewrite` | 「改写/重写/润色」（保留既有草稿） | 改写稿 + `change_log` 逐条留痕 | 按任务声明的必写章节检查；**无声明章节时保守退回四段全查** |
| `contribution_check` | 「核对/核查/检查贡献」 | 贡献核对结论（每条贡献有锚点、动词强度与论断映射匹配） | 贡献锚点 + 动词强度 + 论断映射；不强制其余三段 |

**保守原则**：模式只放宽「缺段」要求——凡稿件中实际出现的段落，该段内部检查（分组比较/空白两票制/贡献锚点/动词强度等）照常执行；信号冲突（声明子集模式但 case 明示四段全要）或关键词歧义（多组模式词同时命中）时保守退回 `full`。误判只多查，漏查才危险。

### 改写与重编号

- 删除文献后统一重编号：`python3 <skill_root>/scripts/intro.py renumber N`。正文 `[M]`、`claim_map`、`gap_response_map`（`source_number`/`source_numbers` 字段，`basis_ids` 保持不变）、`comparison_matrix`、`sources.json`（含 `source_documents` 键）与 `verification.json` 一并前移；绑定被删来源的比较矩阵行会被删除并写入报告（引用这些行的 `basis_ids` 需按报告补写）；每个移动的编号在 `change_log` 各留一条记录；失去引用的论断与清空映射的 claim 写入报告与 `uncertainty`，重跑 `check` 复核。
- 每次模型请求后用 `python3 <skill_root>/scripts/intro.py tick <requests> <elapsed_seconds>` 把预算消耗写回 `result.runtime`（不覆盖其他字段），供效率增益复核。

### 语言与引用格式

- `task_spec.language` 为英文时正文与标题用英文（`Background / Related Work / Research Gap / Contributions`），模板句式按英文表达；任务要求双语时同时产出中英两稿并在 `uncertainty` 注明翻译对照未人工复核。
- 著者—年份（APA/Harvard）任务的正文用 `Smith (2022)`、`(Smith & Lee, 2022; Chen, 2023)` 形式；`citation_style.resolve_author_year` 会把可解析的著者—年份引用映射回来源库编号参与校验，未解析的标签记 `author_year_unresolved`。

### 逐段可执行模板（Agent 必须按此填，不允许泛化段落）

**A. 研究背景（立得住）** — 从素材里找到具体脉络与约束，按"领域 → 具体问题 → 技术约束"三句推进，每句落到来源：

```text
## 研究背景
{领域具体问题}[N] 受 {技术约束}[N] 限制，因此 {为什么现在值得做，指向真实缺口，不用"近年来广受关注"}。
```

**B. 相关工作（分得清）** — 按 问题设定 / 方法路线 / 数据与评价方式 分组，同一维度比较取舍：

```text
## 相关工作
{方法路线 A}：[2,4] 采用 {设定}，优点是 {…}，但 {适用条件/局限}[2]。
与 [3] 的 {B 设定} 不同，[5] 采用 {C 设定}；二者在 {标签依赖/可扩展性/数据规模} 上取舍不同。
```

**C. 研究空白（说得实）** — 空白必须由已引文献的 共同限制/未覆盖场景/相互冲突 推出，每个带引用空白句须 ≥2 篇已引工作（每篇有非空 limitation），措辞与 limitation 共享 ≥2 个实词：

```text
## 研究空白
上述工作 [2,4,5] 均假设 {共同限制}，未覆盖 {场景}，这构成本文要解决的空白。
```

**D. 贡献（对得上）** — 每条贡献对应正文方法/图/表/实验结果锚点（图x/表x/第x节/实验/结果/数据），不夸大范围：

```text
## 贡献
(1) 提出 {方法}（见第 3 节 / 图 1）；
(2) 在 {数据集} 上达到 {结果数字}（见表 1）。
```

### 论断映射 schema（claim_map.json）

```json
{
  "claims": [
    {
      "claim": "X 等人 [2] 表明在 Y 条件下达到 Z（转述，只来自素材）",
      "source_numbers": [2],
      "anchor": "相关工作第1段",
      "quote": "素材原文逐字片段（可选，有则填）",
      "support": "direct"
    }
  ]
}
```

要求：每个带引用的正文句子都要有对应映射。同一个编号在相关工作和研究空白重复使用时，两处都要登记。将正文句中的实际论断原样复制到 `claim`，可省略其中的编号。`source_numbers` 可回 `sources_used`；`anchor` 定位到正文位置；`quote` 为空时不编造。`support` 可选（`direct` / `indirect` / `summary`）：标 `direct` 时全部被引来源的 access 必须 ≥ abstract_only（full_text / relevant_excerpt / abstract_only），metadata_only / second_hand / unreadable 的来源只能标 indirect 或 summary，否则 check 记 `claim_N_direct_support_unavailable`。

### 来源 access 分级（sources.json）

`prep` 自动为每个来源写 `access` 字段，按可核验程度从高到低：

| access | 含义 | 可否 support=direct |
|---|---|---|
| full_text | 该文献自身全文可读 | 可 |
| relevant_excerpt | 该文献自身相关段落摘录可读 | 可 |
| abstract_only | 只有该文献摘要 | 可 |
| metadata_only | 只有题录元数据 | 禁 |
| second_hand | 只有他人论文讨论该文献的二手摘录（标注「该文献自身全文不在输入中/并非来源论文自身文本」等） | 禁 |
| unreadable | 声明了原文文件但读不到文本 | 禁 |

元数据里可用 `access` 字段显式覆盖自动分级。`sources_used.md` 逐条显示 access；`result.sources[]` 同样携带。

### 从文献局限推导研究空白

先按研究问题和评测范围记录每篇文献的所用数据、对照条件与明确局限，再选有共同条件的文献比较。JSON 文献记录可用 `text_file` 关联输入内的可读文本，或用唯一的文献键同名文件。摘要从文献元数据中单独读取。对空白段中每个引用，登记一条对应的论断和该文献的原文引句，再说明该局限覆盖的场景，以及本文的哪项方法或结果回应了它。若没有该文献的可读材料或本文证据，标为待核实。引句通过匹配后，仍须查阅上下文判断它是否支持正文。

**空白两票制（v1.4 起强制）**：每个带引用的空白句必须由 ≥2 篇已引工作支撑，且每篇有非空 limitation——limitation 写在 comparison_matrix 行的 `limitation` 字段（跨文献比较）、gap_response_map 链接的 `supporting_limitations`（`[{source_number, limitation}]`）或 sources.json 来源记录的 `limitation` 字段；空白措辞须与支撑文献 limitation 共享 ≥2 个实词（CJK 二字词或 ≥3 字符拉丁词），否则 check 判 `gap_under_supported` / `gap_not_derived`（推不出来）。来源可核验程度按 access 分级标注（见下），metadata_only 及以下的来源不得标 `support=direct`。

### 引用格式与空白回应

案例指定 APA、Harvard 或著者–年份时，正文用常见著者–年份形式，例如 `Smith (2022)`、`(Smith & Lee, 2022; Chen, 2023)`。论断映射的 `source_numbers` 继续使用来源库的内部编号。作者和年份出现歧义时，先核对文献元数据。PDF 文件可用 `text_file` 明确关联，或用唯一的文献键同名 PDF。

为据实回应研究空白，在 `work/gap_response_map.json` 写 `links` 数组。每条填写 `gap`（空白段逐字片段）、`scope`（适用场景）、`contribution`（贡献段逐字片段）、`target_file`（本文材料的相对路径）及 `target_quote`（该材料中的原文证据）。输出 `gap_response_alignment.json` 的 `located` 表示这些文本位置可找到。判断证据是否真正对应科学主张时，仍需结合上下文。

**空白五测链（可选五字段，v1.5 起）**：链接对象可增补五个来源引用/文本锚点字段，构成完整推导链 `derived_from → inference_scope → consequence → target_response → target_evidence`：

| 字段 | 含义 | 示例值 |
|---|---|---|
| `derived_from` | 空白从哪些已引文献局限推出（来源引用 + 矩阵行/引句锚点） | `[1,2] limitation 行 m_clip,m_byol` |
| `inference_scope` | 推论适用范围（哪个场景/设定内成立） | `data-efficient, augmentation-light pretraining` |
| `consequence` | 该空白对本文问题的影响 | `none jointly closes the gap` |
| `target_response` | 本文哪条贡献回应此空白（贡献段锚点） | `contribution (1)` |
| `target_evidence` | 本文材料中的原文证据（target_file/target_quote 位置） | `our-method.md: "This paper proposes …"` |

一旦链接填写了五字段中的**任一**字段，check 即核验链条完整性：起点（`derived_from`）或终点（`target_evidence`）缺失 → fail（`gap_chain_start_missing` / `gap_chain_end_missing`）；中间环节（`inference_scope` / `consequence` / `target_response`）断裂 → warn（`gap_chain_broken`）。旧数据没有这五字段时不强制、不报。

### 跨文献比较矩阵

`prep` 生成 `work/comparison_brief.md`。按实际材料为每个比较维度在 `work/comparison_matrix.json` 写入 `rows`，每行包括唯一 `id`、`source_number`、`dimension`、`finding`、`evaluation_scope`、`quote`，有局限时另填 `limitation` 和 `limitation_quote`。可用的比较组至少包含同一维度下两篇有原文依据的文献。来源未交代的条件留空或在正文标明待核实。

当空白基于跨文献比较时，在对应 `gap_response_map.json` 的条目中加 `basis_ids`，列出矩阵局限行的 ID。校验要求矩阵行的局限可回原文，来自同一维度下至少两篇文献，且与该空白句的引用号码一致。终稿可输出 `comparison_matrix.json`，保留证据位置。由单项研究直接指出的局限继续使用原先的逐句证据流程。比较语义和推论范围仍需核对正文及上下文。

### 启动时的部分交付

`prep` 会生成 `work/starter_draft.md`。在 Agent 尚未写入 `work/manuscript.json` 的情况下，也会将素材摘录稿放入输出目录，供中途检查及续写。摘录保留材料路径或 PDF 页码，未读到的全文、研究空白和贡献均明确标注待确认。随后若仍无 Agent 稿件，`finalize` 将摘录稿交为 `manuscript.md` 并标为 `partial`。已有稿件直接进入正常终稿校验。

## Validation

以下检查由 `scripts/intro.py check` 真实执行（`_run_checks`，check 与 selftest 共用同一函数）：

**按任务模式启用检查子集（v1.5 起）**：check 读取 `task_spec.task_mode`（full / related_work_only / rewrite / contribution_check，旧 task_spec 没有时按输入 task.md 现算）：`related_work_only` 只把相关工作段列入 `required_sections`、`contribution_check` 只列贡献段、`rewrite` 按任务声明的必写章节（无声明时保守退回四段）——其余段落不作为缺段计 fail。凡稿件中实际出现的段落，该段内部检查照常执行；模式判定不确定时保守退回 `full`。

1. **四段齐全且按序**：正文必须含 研究背景 → 相关工作 → 研究空白 → 贡献 四个标题，且出现顺序正确（`missing_section=*` / `section_order_wrong`）；`required_sections` 按任务模式取值（见上）。
2. **引用可回来源**：每个 `[N]` 必须落在来源编号范围内（`citation_without_source`），正文引用与 claim_map 互相对应（`citation_without_claim`）。
3. **无空转/夸大/占位 + 无引用不断言**：禁用表述改为四组双语容差正则——空转（VAGUE，7 条，如 "in recent years…attracted attention"/"近年来…广泛关注"，`banned_phrase_in`）、空白夸大（GAP_OVERCLAIM，6 条，如 "no study has"/"尚无研究"/"首次"，空白段专用，`gap_overclaims_literature`）、贡献夸大（CONTRIBUTION_OVERCLAIM，7 条，如 "outperforms all"/"彻底解决"，`contribution_overclaim_in`）、占位符（PLACEHOLDER：TODO/TBD/FIXME/待补引/`[?]`，`placeholder_in`）；他人工作论断无 `[N]` 且非作者判断 → `unsourced_claim`。
4. **相关工作有分组比较**：相关工作段需同时命中比较词（`_GROUPING_HINTS`）和 ≥2 个不同路线/方法词（`_ROUTE_WORDS`），否则 `related_work_no_grouping`。
5. **空白两票制 + 逐票词面交集（执行口径）**：研究空白段无任何引用 → `gap_without_citation`；每个带引用的空白句须 ≥2 篇已引工作支撑，且每篇有非空 limitation——**取票顺序**：comparison_matrix 行的 `limitation` 字段、gap_response_map 链接的 `supporting_limitations`（`[{source_number, limitation}]`）、sources.json 来源记录上的 `limitation` 字段，三处任一非空即得一票，不足两票 → `gap_under_supported=[n/2]`；两票之上**逐票核验**词面交集：每一票的 limitation 文本都须与空白措辞共享 ≥2 个实词（CJK 二字词或 ≥3 字符拉丁词，英文停用词/功能词不计票），任一票不足即判「推不出来」→ `gap_not_derived`（逐票，不取并集——一票支撑、另一票无关仍拦）。
6. **贡献有锚点**：贡献条目必须含 图/表/节/§/Fig/Table/Eq/实验/结果/数据 等锚点（`contributions_missing_anchor`）。
7. **贡献动词强度校准（执行口径）**：check 对每个 ≥8 字符的贡献条目先取该句命中动词的**最高强度级**（8 类表：提及 1/采用 2/改进 3/达到 4/提出 5/论证 6/解决 7/首创 8）；再在 claim_map 中找 `source_numbers` 全部落在该条目引用集合内、且 claim 文本为该条目子串的映射，取 claim 文本与原文引句（quote）的动词最高强度作为**证据侧强度**；`贡献句强度 − 证据侧强度 ≥ 2` → `contribution_verb_strength_mismatch`（"证据只支持改进(3)、贡献写成解决(7)"即拦；proposes(5)≠improves(3)）。无对应映射或证据侧强度为 0 时不判（机械拦不住的不判错）。
8. **论断映射完整 + 逐字可核 + 篡改拦截**：每条 claim 必须有 `source_numbers` 与 `anchor`；有原文文件时对自称逐字引句的 `claim.quote` 在该引用来源自己的文件（text/pdf_text，规范化 + 连字符容差）中做子串核对，未命中须更正或留空并说明（`claim_N_quote_not_found` / `wrong_source`）；逐字未命中时做模糊匹配（token 相似度阈值 0.85/0.70），模糊命中中引句出现源窗口没有的数字 → `claim_N_quote_number_mismatch`、否定极性相反 → `claim_N_quote_polarity_flip`，二者直接拒绝（数值篡改/极性翻转拦截；诚实转述省略表号/图号等邻近数字不误拒）；被引来源的原文文件不在输入中时如实标 `quote_status=source_not_provided`（记 `claim_N_quote_source_not_provided` 警告，不冒充已核验），转述一致仍需人工复核。`evidence[].verified=true` 只表示「论断挂到带引用正文句 + 引句落在被引文献文件中（逐字或 ≥0.70 模糊命中且通过数字/极性两关）」，不代表语义支撑已确认。
9. **access 分级与 support 纪律**：sources.json 每个来源带 `access` 字段（full_text / relevant_excerpt / abstract_only / metadata_only / second_hand / unreadable），prep 自动分级（可读正文但标注「该文献自身全文不在输入中/并非来源论文自身文本」等二手摘录标记 → second_hand）；`claim.support=direct` 仅当全部被引来源 access ≥ abstract_only，否则 `claim_N_direct_support_unavailable`（metadata_only/second_hand/unreadable 及未知等级禁标 direct）。
10. **空白五测链完整性（可选，v1.5 起）**：gap_response_map 链接一旦带五字段（`derived_from`/`inference_scope`/`consequence`/`target_response`/`target_evidence`）中的任一字段，check 即核验推导链条完整：起点缺失 → fail（`gap_chain_start_missing=linkN.derived_from`）、终点缺失 → fail（`gap_chain_end_missing=linkN.target_evidence`）、中间环节断裂 → warn（`gap_chain_broken=linkN:…`）；五字段全缺的旧链接不强制、不报。
11. **必填字段自洽**：`finalize` 额外生成 `missing_information`（按模式要求的段落非空、每来源 title/authors/year 非空、claims 非空），`status=ok` 仅当 `fail_count=0` 且 `missing_information=[]`。
12. **段落承接（告警级）**：相邻两段（按模式要求的段落顺序）尾/头部无共享关键词时记 `section_bridge_weak=a->b` 警告，提示补过渡句；短段自动跳过，不判 fail。

### 提交前自检清单

- [ ] 任务模式已判定（`task_spec.task_mode`：full / related_work_only / rewrite / contribution_check），交付物覆盖该模式的最小要求（子集模式不强制四段，但已写段落照查）
- [ ] 四段（full 模式；其余按模式）齐全且按 背景→相关工作→空白→贡献 顺序承接，且每段内容非空
- [ ] 每条他人工作论断有 `[N]`；本文观点标 `【作者判断】`
- [ ] 相关工作按 问题/方法/数据 分组比较（`related_work_no_grouping` 已消）
- [ ] 空白段有引用（`gap_without_citation` 已消）；每个带引用空白句 ≥2 篇已引工作、每篇有非空 limitation，且空白措辞与 limitation 逐票词面交集 ≥2 个实词（`gap_under_supported` / `gap_not_derived` 已消）
- [ ] 每条贡献有锚点（`contributions_missing_anchor` 已消）；贡献动词强度与论断映射匹配（`contribution_verb_strength_mismatch` 已消）
- [ ] 正文编号与 sources_used 一致、连续、无挂空；每条引用在 claim_map 中有映射
- [ ] 相邻段落有共享关键词/过渡句承接（`section_bridge_weak` 已消或确认可接受）
- [ ] 逐条核对引用确实支撑对应论断（审稿模式清单，严重项已处置）；claim.quote 逐字核对被引来源自己的文件，数字篡改/否定极性翻转（`claim_N_quote_number_mismatch` / `claim_N_quote_polarity_flip`）已消
- [ ] 每个来源有 access 分级（sources.json），metadata_only/second_hand/unreadable 来源的 claim 未标 `support=direct`（`claim_N_direct_support_unavailable` 已消）
- [ ] gap_response_map 链接若启用五测链（五字段任一带值），链条完整：`derived_from`/`target_evidence` 齐备（`gap_chain_start_missing` / `gap_chain_end_missing` 已消），中间环节断裂（`gap_chain_broken`）已补或确认可接受
- [ ] 无空转铺垫/宣传化/绝对化/占位符（`banned_phrase_in` / `contribution_overclaim_in` / `placeholder_in` / `gap_overclaims_literature` 已消）
- [ ] `result.json` 16 必填字段 + `missing_information` 齐全、`output_contract` 回填、`case_id` 已填、`status` 与字段值自洽
- [ ] 预算消耗已用 `tick` 记入 `runtime`；无 `__pycache__`/`.pyc`

## Failure modes

| 症状 | 识别 | 动作 |
|---|---|---|
| 素材缺失 / 文献库空 | `prep` 未发现来源 | `status=failed`，写 `degradation` + `missing_information[field=sources]`，注明原因 |
| 引用挂空 | `citation_without_source=N` | 把 `[N]` 改到有效来源编号或补对应文献，重跑 check |
| 相关工作按年份罗列 | `related_work_no_grouping` | 补"相比之下/与 [x] 不同"等比较句 + 至少两条不同方法/技术路线 |
| 空白无依据 | `gap_without_citation` | 在空白段补已引文献 `[N]`，从共同限制/未覆盖场景/冲突推出 |
| 空白单票支撑 | `gap_under_supported=[n/2]` | 为空白句补第 2 篇有非空 limitation 的已引工作（comparison_matrix 行 / gap_response_map.supporting_limitations / sources.json 的 limitation 字段） |
| 空白推不出来 | `gap_not_derived` | 改写空白措辞，使其与支撑文献 limitation 共享 ≥2 个实词（同义改写在词面上保留共享实词） |
| 贡献无锚点 | `contributions_missing_anchor` | 每条贡献补 图/表/节/实验/结果/数据 锚点 |
| 贡献动词夸大 | `contribution_verb_strength_mismatch` | 把贡献句动词降到论断映射/引句支持的强度级（如"解决"降为"改进"），或补更强证据 |
| 空转铺垫 | `banned_phrase_in=*` | 删除禁用词（四组正则：空转/夸大/占位），改成具体问题 + 来源 |
| 贡献夸大 / 占位符 | `contribution_overclaim_in=*` / `placeholder_in=*` | 删除"彻底解决/outperforms all"类绝对化表述；补写 TODO/待补引 占位处 |
| 段落断裂 | `section_bridge_weak=a->b` | 在前段末尾或后段开头补共享关键词/过渡句 |
| 空白过度断言 | `gap_overclaims_literature` | 把「尚无研究」限定为「所引/所审阅文献范围内未覆盖」，或补能支撑的引用 |
| 五测链起点/终点缺失 | `gap_chain_start_missing` / `gap_chain_end_missing` | 补写 `derived_from`（空白依据来源引用/锚点）与 `target_evidence`（本文材料原文证据），或删除全部五字段退回旧格式 |
| 五测链中间断裂 | `gap_chain_broken`（警告） | 补写缺失的 `inference_scope` / `consequence` / `target_response` 环节 |
| 引句数字被改 | `claim_N_quote_number_mismatch` | 把 claim.quote 数字改回与被引文献原文一致（模糊匹配拦截：引句不得出现源窗口没有的数字） |
| 引句极性翻转 | `claim_N_quote_polarity_flip` | 核对原文否定词（not/不/未…），引句不得反向转述 |
| 弱来源标 direct | `claim_N_direct_support_unavailable` | 把 support 改为 indirect/summary，或补该来源 full_text/relevant_excerpt/abstract_only 级别材料 |
| 删除文献后编号错乱 | 手工删来源 | 用 `renumber N` 统一前移正文/claim_map/gap_response_map/comparison_matrix/sources（change_log 逐号留痕），按报告补写被删矩阵行的 `basis_ids`，重跑 check |
| 引句来源文件缺失 | `claim_N_quote_source_not_provided` 警告，`evidence[].quote_status=source_not_provided` | 补交该文献原文文件，或如实保留警告并在 `uncertainty` 注明转述一致仍需人工复核 |
| 必填元数据缺失 | `missing_information` 非空 | `status=partial`；逐项补 title/authors/year，或如实标 `unknown` 并记入 `uncertainty` |
| 引用查不到原文 | 元数据缺失 / quote 未命中 | 元数据标 `unknown`，`pending_human` 注明；quote 未命中报告问题 |
| 引用格式冲突 | task_spec 为 author-year 类而正文用 `[N]` | check 记 `citation_format_mismatch`；按 `Smith (2022)` 形式重新渲染，未解析标签看 `author_year_unresolved` |

## 预算与断点

- 预算：**64 次模型请求 / 900 秒 / 单次响应 16384 token（含推理）**。
- `prep` 后立即写 partial `result.json`（`status=partial`）；`check`/`finalize` 各重写一次；每次模型请求后用 `tick` 更新 `runtime.requests` 与耗时。
- 接近 **780 秒** 或 **56 次请求** 时停止扩写，直接 `finalize` 收尾；已写内容不删（`prep` 已把素材摘录稿 `starter_draft.md` 落到输出目录，`finalize` 兜底为 partial）。
- 纯 Python 标准库，无第三方依赖；PDF 文本层由环境中的 `pdftotext` 按页读取，无文本层或缺工具的材料保留待核实。

## 写作规则（六条铁律）

1. **只用素材**：文献、作者、年份、数字、结论只来自给定材料，不编造；缺失标 `unknown`。
2. **编号一致**：正文 `[N]` 与 sources_used 编号一一对应、连续、无挂空。
3. **无引用不断言**：关于他人工作的论断必有 `[N]`；本文观点标 `【作者判断】`。
4. **空白要推出**：空白由已引文献的缺口/冲突/未覆盖场景推出，不凭空说"尚未研究"。
5. **贡献可对照**：每条贡献对应正文方法/图表/实验结果锚点。
6. **不确定就标注**：元数据缺失标 `unknown`，无法判断标 `pending_human`。

## status 判定（脚本自动执行）

- `ok`：有来源、`fail_count=0` 且 `missing_information=[]`（按 `task_mode` 要求的段落齐且按序且非空、引用可回、相关工作有分组、空白两票制+逐票词面交集、贡献有锚点+动词强度匹配、论断映射完整、五测链（若启用）完整、来源元数据齐、无空转/夸大/占位）。
- `partial`：有来源但不满足 ok（`issues[]` 给出具体 fail 项，或 `missing_information` 列出空必填字段）。
- `failed`：无有效来源。

## 最小示例

输入：素材（论文/摘要/文献库）+ `case.json`。调用：

```bash
python3 <skill_root>/scripts/intro.py prep
# 写 manuscript.json + claim_map.json（见模板）
python3 <skill_root>/scripts/intro.py check
# 修正 verification.json issues[] 对应条目
python3 <skill_root>/scripts/intro.py tick 3 45.0     # 已用 3 次请求 / 45 秒
python3 <skill_root>/scripts/intro.py renumber 4      # 可选：删除来源 4 后重编号
python3 <skill_root>/scripts/intro.py finalize
python3 <skill_root>/scripts/intro.py selftest   # 校验器自检
```

## 文件清单

- `scripts/intro.py` 单脚本多子命令（prep/sources/check/selftest/map/renumber/tick/finalize）
- `scripts/citation_style.py` 著者—年份引用解析（APA/Harvard 映射回来源编号）
- `scripts/comparison_matrix.py` 跨文献比较矩阵与空白依据审计
- `scripts/_common.py` 路径、16 必填字段 + missing_information 骨架、输入发现、quote 归一化等共享工具
- `resources/prompts.md` 四段模板/分组矩阵/转述句式/交叉核验（审稿模式）/双语容差正则四组/贡献动词强度成稿提示/空白五测链/access 分级/六条铁律
- `resources/checklist.md` 自检清单
- `resources/result_schema.json` result.json 字段说明（本题域）
- `examples/example_result.json` 最小示意输出（标注为示例）
- `docs/usage-gain.md` 无校验基线 vs 本包的真实案例对照（skill-tests3/writing08，量化空转句数/无引用断言数等）
- `CHANGELOG.md` 版本变更记录、`LICENSE`（MIT）、`GITHUB_URL.txt`（源仓库定位）
