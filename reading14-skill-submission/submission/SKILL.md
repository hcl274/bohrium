---
name: paper-to-nanopublication
description: 把科研论文关键结论拆成可独立判断真假的断言（subject/predicate/object/conditions），逐条绑定最小充分证据片段（逐字 quote + 页码/段落定位）与来源元数据，输出三段式可机器读取结构（assertions/provenance/publication）。当任务涉及 Nanopublication、断言拆解、证据绑定、来源追溯、知识单元、结构化导出时使用。触发词：Nanopublication、断言、知识单元、证据绑定、来源元数据、nanopub、assertion。
version: 1.1.10
license: MIT
---

# Nanopublication Skill：断言拆解 + 证据绑定 + 来源追溯

**先逐条读 output contract，抠出确切字段名与 JSON key，再动手。** 必填字段在 `resources/result_schema.json`（result.json 的 16 个顶层字段 + `missing_information`）、`resources/schema.json`（断言 required_fields：`id/subject/predicate/object/evidence_ids/locator`；证据 required_fields：`id/quote/locator`）、`resources/predicates.json`（受控谓词词表）三处定义；`status` 只能取 `ok/partial/failed`，并且必须由这些字段的实际值算出，不能「无报错就 ok」。

设计依据：三段式结构对应标准 Nanopublication 的 assertion / provenance / pubinfo 三个图（head 图由 `publication.id + schema_version` 充当）；每条断言是知识单元，引用该单元的任何人可按 `locator` 回到原文。

四个硬约束：

- **拆得细**：一段结论拆成多条各自可判真假的断言，复合句（并列/因果/让步）必须拆开，保留条件与限定。
- **对得上**：每条断言绑定真正支撑它的**最小充分证据片段**（逐字 quote + 页码/段落），而非整段。
- **追得回**：断言-证据-论文-作者-年份-版本链路完整，他人能据此回到原文。
- **读得懂**：字段与序列化形态符合 schema，受控谓词，id 唯一，下游程序直接解析。

## 运行契约（Harbor）

- 输入 `/input`：`case.json`（可能带 `output_contract`、`case_id`、title/doi/year 元数据；可能嵌套在子目录）、`task.md`、科研材料（PDF 或 TXT/MD/DOCX/HTML，或内嵌正文）。
- 工作 `/app/work`：`segments.json`、`assertions.json` 或 `part_*.json`、`verification.json`。
- 输出 `/app/output`：`assertions.json`、`provenance.json`、`publication.json`、`result.json`（16 顶层字段 + `missing_information` + `output_contract` 回填 + `case_id`）。
- 预算：64 次模型请求 / 900 秒 / 单次 16384 token。**按章节分批读、分批写 part 草稿，尽早落盘。**

## Workflow

1. **读输入与契约**：读 `/input/case.json` + `task.md`；逐条读 `result_schema.json` 顶层必填、`schema.json` 断言/证据 required_fields、`predicates.json` 词表、`confidence_rubric.md`、`assertion_rules.md`；定位材料文件（PDF/TXT/MD/DOCX/HTML/内嵌正文）与 `case_id`。
2. **解析**：`python3 /skills/weekly-skill/scripts/nanopub.py extract`。切段（`segments.json`，含 `page`/`para`/`section`）、抽元数据（`publication.json`、`provenance.json`）、落早期 partial `result.json`。PDF 无文本层时记 `degradation`；长段落自动分段不截断，保证逐字 quote 可检索。标题优先取第 1 页**最大字号行的完整聚合**（多行标题合并、优先于被截断的首行/元数据标题）；作者无法与机构/邮箱行可靠拆分时保持 `authors=[]` 并在 `provenance.paper.authors_note` 说明，不编造。年份优先取 PDF 元数据日期（CreationDate），其次第 1 页文本（arXiv 点号 ID 如 `2005.14165` 已排除），都拿不到时 `year=null` + `year_note`，绝不把 ID 读成年份。
3. **看 schema 与词表**：`python3 /skills/weekly-skill/scripts/nanopub.py schema`。确认断言字段、受控谓词、置信度 rubric、拆解规则后再写断言。
4. **分批写断言草稿**：按章节顺序写 `work/part_1.json`、`part_2.json`、…，每批 2–4 条断言；结构如下（两个键可含任意子集）：

   ```json
   {
     "assertions": [{"id":"np-0001","subject":"方法M","predicate":"proposes","object":"…","conditions":"在数据集D上","confidence":"high","confidence_basis":"direct_evidence","evidence_ids":["ev-0001"],"locator":{"page":3,"paragraph":2,"section":"Results"}}],
     "evidence": [{"id":"ev-0001","quote":"…逐字…","locator":{"page":3,"paragraph":2},"type":"direct"}]
   }
   ```

5. **机械核验**：`python3 /skills/weekly-skill/scripts/nanopub.py check`。产出 `verification.json` 的 `issues[]`（见下 Validation）。
6. **只改 fail 项**：读 `issues[]`，只修正对应断言/证据，重跑 check；已通过条目不动。
7. **无条件收尾**：`python3 /skills/weekly-skill/scripts/nanopub.py finalize`。合并 `part_*.json`，组装三段式 + `result.json`，按下方规则定 `ok/partial/failed` 并写 `missing_information`。finalize 会重算结构校验与覆盖率，即使漏跑 check 也给出诚实状态。

## Validation（脚本实际执行的检查）

1. **必填字段非空**：断言查 `id/subject/predicate/object/evidence_ids/locator`，证据查 `id/quote/locator`；任一为空记 `missing_<字段>` 并判 fail。
2. **id 唯一 + 去重**：断言/证据 `id` 重复记 `duplicate_id`；`subject+predicate+object` 相同的断言按 `dedup_rules.md` 分组（`dedup_check`）。
3. **受控词表**：`predicate` 必须 ∈ `predicates.json`，否则 `unmapped_predicate`；`confidence` ∈ high/medium/low，`confidence_basis` ∈ direct_evidence/indirect_inference。
4. **置信度自洽**：`indirect_inference` 不得标 `high`，违反记 `confidence_basis_inconsistent`。
5. **证据可解析 + 逐字**：`evidence_ids` 必须解析到 `evidence[].id`；每条 `quote` 必须在抽取正文中逐字出现（否则 `bad_quote`）；`locator.page` ∈ [1, max_page] 且 `paragraph` 非空。软换行连字符双向容忍：quote 保留 PDF 原始 `-\n`（命中 `hyphen_removed` 形态）与调用方规范化连字符（`Englishto-German` → `English-to-German`，命中 `hyphen_kept` 形态）均可通过；命中形态记录在 `verification.json` 与 result.json `verification.quote_match_forms`（`hyphen_removed`/`hyphen_kept`，空列表=未找到）。两种形态之外不放过任何增删改写/拼接。**双栏 PDF 跨栏换行注意**：quote 若横跨栏缝（一部分在左栏底部、一部分在右栏顶部），布局顺序会把右栏文字插进 quote 中间导致逐字匹配失败——**优先选单行 quote**（一行内不跨栏缝）；脚本另用内容流顺序（column-major 纯文本提取）的语料兜底匹配一次，多数跨栏 quote 可命中；仍失败则按 `bad_quote` 处理，改回单行 quote。
6. **quote 充分性（warning，不判 fail）**：quote 长度 8–400；quote 未覆盖 subject/object 关键 token 时记 `quote_may_not_support`。
7. **覆盖率 + status 由字段值算**：覆盖 6 项（断言存在 / subject+predicate+object 齐全 / 每条有证据 / 引文逐字 / provenance 存在 / publication 存在）；status 由 `assertion_count + fail_count + 覆盖率 + missing_information` 共同决定。
8. **样例回归（selftest/demo）**：`resources/demo_assertions.json` 的 20 条断言必须全部通过校验，且每条 quote 必须逐字出现在 demo 论文的对应段落、`locator.section` 与段落实际所在章节一致（防伪造样例）。

> 脚本只查结构/词表/逐字，**不判语义**。以下两项必须在 finalize 前人工过一遍：谓词方向与原文一致（谁→谁）；`subject/predicate/object` 语义与原文一致、`quote` 能独立支撑该断言。

## Failure modes（症状 → 动作）

| 症状 | 动作 |
|---|---|
| 扫描件无文本层（`text_layer=false`） | extract 记 `degradation`（需 OCR）；0 段时 `status=failed`，**不伪造文字**。 |
| PDF 无解析工具（pymupdf/pdftotext 均不可用） | `text_layer=null`（未知），0 段时记 `degradation` 说明原因，`status=failed`，不把「工具缺失」写成「无文本层」。 |
| PDF 加密/损坏致 0 段 | 仍输出合法 result.json，`errors[]` 记原因，`status=failed`。 |
| 未发现任何材料（含无法解析的二进制） | `errors[]` 记 `no readable material`，`status=failed`。 |
| 断言必填字段为空（如 `object` 缺失） | check 记 `missing_object`；finalize 写 `missing_information` + `status=partial`。 |
| quote 在原文找不到 / 跨段 | check 记 `bad_quote`，回到原文改逐字或换证据，重跑 check。 |
| 元数据（作者/年份/DOI/venue）拿不到 | 写 `null`，**绝不编造**；作者无法可靠拆分时 `authors=[]` + `authors_note` 说明（case.json 提供 `authors` 时优先采用）；若整个 provenance/publication 缺失 → `missing_information` + `status=partial`。 |
| 只有 1–4 条断言（结构无错） | `status=partial`（数量不足 ok 阈值）；`missing_information` 可为空，原因写进 summary/coverage。 |

## status 判定规则（脚本自动执行）

- `ok`：断言 ≥ 5 且结构校验 `fail_count = 0` 且覆盖率 `done == required` 且 `missing_information` 为空。
- `partial`：至少 1 条断言但不满足 ok（字段缺失/校验失败/覆盖率缺口/数量不足）。
- `failed`：无有效断言（未解析/未产出答案）。

## 依赖与降级

- 首选 PyMuPDF（`pymupdf`/`fitz`）做块提取；缺失时回退 `pdftotext -layout`；页数用 `pdfinfo` → fitz → `pdftotext` 三级降级。
- TXT/MD/DOCX/HTML 或内嵌正文：按空行切段（DOCX 用纯标准库 zipfile+xml 解 `word/document.xml`），无需第三方依赖。
- 元数据拿不到就写 `null`，不编造年份/版本。

## 最小示例

输入 `case.json`：`{"case_id":"case-001"}`；材料为一篇论文 PDF/TXT。调用：

```bash
python3 /skills/weekly-skill/scripts/nanopub.py extract
python3 /skills/weekly-skill/scripts/nanopub.py schema
# 分批写 work/part_1.json、part_2.json…（示意输出见 examples/example_result.json，仅示例）
python3 /skills/weekly-skill/scripts/nanopub.py check
# 修正 issues[] 对应条目
python3 /skills/weekly-skill/scripts/nanopub.py finalize

# 自测（负例夹具 + 20 条 demo 断言逐字/定位回归，不需真实输入）
python3 /skills/weekly-skill/scripts/nanopub.py selftest
# 端到端样例（合成论文 demo_paper.md + 20 条样例断言；输出仅为示例，非正式案例结果）
python3 /skills/weekly-skill/scripts/nanopub.py demo

# 用真实论文复现 demo（评审可换自己的 PDF；断言文件与 demo_assertions.json 同构）
NANOPUB_DEMO_PDF=/path/to/real-paper.pdf python3 /skills/weekly-skill/scripts/nanopub.py demo
NANOPUB_DEMO_PDF=/path/to/real-paper.pdf NANOPUB_DEMO_ASSERTIONS=/path/to/assertions.json \
  python3 /skills/weekly-skill/scripts/nanopub.py demo
```

## 样例与题集（生态复用）

- `resources/demo_paper.md`：合成样例论文（明确标注合成，非真实论文、非正式案例），供 demo/selftest 使用。
- `resources/demo_assertions.json`：20 条从样例论文**逐字派生**的断言 + 20 条证据（覆盖 15 个受控谓词、direct/indirect、conditions），selftest 做逐字与定位回归。
- `resources/question_set.md`：A–E 共 18 条可复用复核题（粒度/证据/来源/结构/诚实性），用于人工复核机器抓不到的部分。
- 以上仅验证机械校验与接口；正式案例的断言必须从真实案例材料派生，禁止照搬样例。

## 文件清单

- `scripts/nanopub.py` 单脚本多子命令（extract/schema/check/selftest/demo/finalize）
- `scripts/_common.py` 路径、result 骨架（含 `missing_information`）、输入发现、quote 归一化等共享工具
- `resources/schema.json` 三段式字段定义（含 required_fields）
- `resources/predicates.json` 受控谓词词表
- `resources/assertion_rules.md` 断言粒度与证据判据
- `resources/confidence_rubric.md` 置信度 rubric
- `resources/dedup_rules.md` 去重合并规则
- `resources/negative_fixtures.json` 结构错误负例夹具
- `resources/result_schema.json` result.json 字段说明（含 `missing_information`）
- `resources/demo_paper.md` 合成样例论文（自测用）
- `resources/demo_assertions.json` 20 条样例断言（自测用）
- `resources/question_set.md` 18 条可复用复核题集
- `examples/example_result.json` 最小示意输出（标注为示例）
- `CHANGELOG.md` 版本记录
- `GITHUB_URL.txt` 作品公开链接（评审直接打开本目录）
