# usage-gain — 无 skill 基线 vs 本包（真实案例量化对照）

> 所有数字来自真实运行，可复现。方法：用本包 `corpus` 子命令把两份真实论文 PDF
> （Attention Is All You Need + BERT）构建为 JATS 段落语料，再分别跑「无 skill
> 的纯正则基线」「本包完整管线（extract → part 草稿(surface) → evince → check →
> query → finalize）」「本包确定性兜底（AUTO_EXTRACT，无模型 part）」三条路径，
> 对同一语料统计实体/关系/证据覆盖。

## 1. 样本

- 论文 1：Attention Is All You Need（10.48550/arXiv.1706.03762），99 段。
- 论文 2：BERT: Pre-training of Deep Bidirectional Transformers for Language
  Understanding（10.48550/arXiv.1810.04805），148 段。
- 合计 2 篇、247 个段落（`corpus-manifest.json` 带两文件真实 sha256，
  `pdftotext -raw` 抽取，段落逐字保留）。

## 2. 基线定义（无 skill）

纯正则候选扫描：数值/术语提及 + 关系 cue 计数，**无** source_id/paragraph_id 锚、
**无**逐字校验、**无**语义去重与关系签名（即「裸 Agent 一把梭」的下限）。

```python
import re, json
paras = json.load(open("work/segments.json"))["paragraphs"]
value_pat = re.compile(r"(?<![\w.])([-+]?\d+(?:\.\d+)?\s*(?:%|BLEU|F1|EM|ppl|points?))\b", re.I)
term_pat  = re.compile(r"([A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,4})\s+(model|method|architecture|"
                       r"mechanism|attention|layer|network|embedding|objective|task|dataset|benchmark)\b")
rel_pat   = re.compile(r"\b(uses?|used|using|applies?|applied|employ(?:s|ed)?|outperforms?|"
                       r"compared? to|achieves?|obtains?|supports?)\b", re.I)
```

基线实测结果（同一 247 段语料）：

| 指标 | 基线（无 skill） |
|---|---|
| 数值提及 | 12（去重后 12） |
| 术语提及 | 51（去重后 39） |
| 候选实体提及合计 | 63（唯一 51） |
| 关系 cue 命中 | 157（**0 条可绑定到两端实体的关系**，全部只是词串命中） |
| 证据覆盖率（可回 source+paragraph+逐字 quote） | **0%**：基线不记录任何锚，任何"实体/关系"都无法回原文核实 |
| 跨篇误归因防护 | 无（同一表述在另一篇出现即算命中，不分来源） |
| 逐字造假防护 | 无（数字与表述是正则扫出来的，无从校验是否逐字） |

## 3. 本包（v1.2.0）同语料结果

管线：`extract` → 模型写 part_1/part_2（节点/边只给 `surface`，不给手抄 quote）→
`evince`（40/40 条 surface 自动取证为整句 quote）→ `check` → `finalize`。
最终 `status=ok`、结构校验 fail 0、覆盖率 6/6。

| 指标 | 本包 |
|---|---|
| 实体 | 22（论文 1：8；论文 2：14） |
| 关系 | 18（论文 1：6；论文 2：12） |
| 跨篇对齐 | 5（1 个 same_as 带 merge_rationale + 可核实证据；4 个 distinct） |
| 查询 | 4（模型写，证据 covers 全覆盖） |
| 证据可核实率 | **40/40 = 100%**（每条 quote 逐字出现在自称的 source_id+paragraph_id 段落） |
| 边 quote 两端实体覆盖 | **18/18 = 100%**（旧规则只要求一端） |
| 证据强度分档 | direct 13 / reported 4 / hedged 1（转述/推测不带 conditions 会被 check 拒绝） |
| 关系签名合规 | 18/18（reports_value 均带 metric；outperforms/compares 均带 conditions） |
| 情境层隔离 | 数值/数据集节点全部只建 distinct，无 source_scoped 跨篇 same_as |
| 自动查询 | query 子命令 7 模板真实遍历：19 rows + 17 evidence + 12 limits |

数字出处：`result.json` 的 `coverage`、`verification`、`evidence`（40 条全部
`verified: true`）；`graph.json` 的 nodes/edges/alignments/queries。

### 无模型时的确定性兜底（AUTO_EXTRACT）

删掉全部 part_*.json 后跑 `finalize`：段落扫描 + 词表 + cue 正则自动产出
**44 实体 / 32 关系 / 3 查询 / 1 对齐**，结构校验 fail 0、覆盖率 6/6，
`status=partial`（诚实封顶）、退出码 0——没有模型输出也不空手、不伪造。

## 4. 新旧包同一产物过新检查（v1.1.2 → v1.2.0 的增量）

把 v1.1.2 时期跑出的旧产物（12 实体 / 8 关系 / 5 查询）原样过一遍 v1.2.0 检查：

- **8 条边中 7 条 fail**，全部为 `edge_quote_missing_endpoint_name`（quote 只覆盖
  一端或两端都未覆盖）——旧产物确实存在「边证据不落在端点实体上」的弱点；
- 同输入的新管线（surface 取证 + 两端自动扩 quote）产出 18 条边**全部**覆盖两端。

即新规则不是空转：它在真实旧产物上拦截了 7/8 的边证据问题，而新流程能全部修复。

## 5. 覆盖率差（相对基线的增益）

| 维度 | 基线 | 本包 | 增益 |
|---|---|---|---|
| 可回原文核实的实体 | 0（无锚） | 22 | +22 |
| 可回原文核实的关系 | 0（157 个 cue 词串不可绑定） | 18 | +18 |
| 证据覆盖率（逐字+锚+两端） | 0% | 100%（40/40） | +100pp |
| 模型请求消耗（quote 逐字抄写/修复） | 需逐字抄写+反复修 | 0（surface→整句自动取证） | 预算约 12 次 vs 64 次上限 |

## 6. 方法与限制（诚实声明）

- 三条路径均在 `skill-tests3/reading15` 真实语料上实际运行，数字直接读自
  `result.json` / `verification.json` / `query_results.json`，无任何合成放大。
- 「无 skill 基线」是纯正则扫描的定义性下界，不代表某个具体裸 Agent 的水平；
  其核心差异是**证据可核实性**（0% vs 100%）而非实体数量——正则扫出的 51 个
  唯一提及没有任何一条能回到原文位置、也没有跨篇来源隔离。
- 本包的 22 实体/18 关系是模型 part + 机械取证的结果；语义抽取质量取决于模型
  part 草稿，本包保证的是**证据结构**（逐字、锚、两端、强度、签名）而非语义完备。
- AUTO_EXTRACT 是规则基线（44/32），status 封顶 partial，明确不是模型语义抽取。
- 未与平台正解或其他队伍产物直接对比（无官方参照数据）。
