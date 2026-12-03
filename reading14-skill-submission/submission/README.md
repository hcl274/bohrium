# paper-to-nanopublication（v1.2.0）

把科研论文关键结论拆成**可独立判断真假、逐条绑定证据、来源可追溯、可机器读取**的 Nanopublication 结构（三段式：assertions / provenance / publication，对应标准 nanopub 的 assertion/provenance/pubinfo 图）。

## 解决什么问题

基础 Agent 做断言抽取的六个失败模式，本 Skill 用结构 + 校验脚本固定：

1. 整段话塞进一个"断言"字段 → 用断言粒度规则强制拆开。
2. 证据片段跨段/错位、只给段落号 → 用逐字 quote + 页码/段落 locator 校验。
3. 关系类型自由填写 → 用受控谓词词表（`predicates.json`）约束。
4. 主体混淆（他人结论当本文结论）→ subject 与 provenance.authors 分离。
5. 来源元数据缺失/编造 → 拿不到写 null，绝不编造年份/版本。
6. 结构文件不合法 → 负例夹具 + 逐条校验脚本捕获。

## 方法

三段式 schema + 受控谓词（含方向元数据与「弱关系优先」备选）+ 断言规则 + 置信度 rubric + 去重/合并规则 + 负例夹具 + 20 条样例断言与 20 题复核题集 + 逐段验收脚本。单脚本多子命令（`extract / schema / check / contract / review / selftest / demo / finalize`）。

- `extract`：解析切段 + 元数据 + **候选句挖掘**（结果动词/数字/因果标记打分，top-10 候选断言源句 → `work/candidates.json`）。
- `check`：结构校验 + **原子性质量检查**（compound_predicate/contrast_bundled 警告拆分；claim_too_long/many_numbers/number_not_in_any_quote/duplicate_claim 判 fail）+ **语义保真检查**（否定/情态/条件/比较丢失 V14–V17、相关≠因果 V18，均 fail 分级）。
- `contract`：quote 自动收缩到最小支持子句（标点/连词为界，保住断言中出现的词；`--apply` 写回后重跑 check）。
- `review`：登记「保留警告 + 理由」，finalize 写入 `result.warning_reviews`。
- `finalize`：三段式 + result.json，并导出 `graph.trig`（命名图 + T01–T10 结构自检）、`claims.jsonl`、`nanopub.jsonld`；每条 quote 补 `char_start/char_end` UTF-8 字节区间。
- `selftest`：23 个负例/正向守卫夹具 + 20 条样例断言逐字/定位回归（防伪造样例）。
- `demo`：用合成样例论文端到端跑一遍（输出仅为示例，非正式案例结果）。

## 依赖

纯 Python 标准库即可运行；PDF 解析按优先级使用 PyMuPDF（`pymupdf`/`fitz`）→ `pdftotext -layout`；页数 `pdfinfo` → fitz → `pdftotext` 三级降级。TXT/MD/DOCX/HTML 或内嵌正文无需第三方依赖（DOCX 用标准库 zipfile+xml 解包）。

## 输入 / 输出

- 输入：`/input/`（`case.json`、`task.md`、PDF/TXT/MD/DOCX/HTML 或内嵌正文）
- 输出：`/app/output/`
  - `assertions.json` 断言 + 证据（quote 带 `char_start/char_end` 字节区间）
  - `provenance.json` 来源元数据
  - `publication.json` 标识符 / 版本
  - `result.json` 16 顶层字段 + `missing_information` + `output_contract` 回填 + `warning_reviews`
  - `graph.trig` Nanopublication 命名图 TriG（附 T01–T10 结构自检）
  - `claims.jsonl` 每行一条断言 JSON（含全部证据 quote + 字节区间）
  - `nanopub.jsonld` JSON-LD 图表示

## 调用步骤

```bash
python3 scripts/nanopub.py extract     # 解析+切段+抽元数据+候选句挖掘（candidates.json）
python3 scripts/nanopub.py schema      # 看 schema 与谓词词表（含方向/弱关系元数据）
# 分批写 work/part_1.json、part_2.json…（assertions + evidence）
python3 scripts/nanopub.py check       # 校验必填/唯一/受控/逐字/页码+段落/置信度自洽/原子性/语义保真
# 只改 issues[] 对应条目
python3 scripts/nanopub.py contract    # quote 自动收缩到最小支持子句（--apply 写回）
python3 scripts/nanopub.py review --id ev-0005 --problem quote_too_long --keep --reason "最小充分片段"
python3 scripts/nanopub.py finalize    # 无条件组装三段式 + result.json + graph.trig/claims.jsonl/nanopub.jsonld
python3 scripts/nanopub.py selftest    # 跑负例夹具 + 20 条 demo 断言逐字/定位回归
python3 scripts/nanopub.py demo        # 用 resources/demo_paper.md + demo_assertions.json 端到端跑一遍
```

### 用真实论文复现 demo（可选）

`demo` 默认用合成样例论文跑通整条管线（输出仅为示例）。评审可用真实 PDF 复现真实提取链路：

```bash
# 只做真实 PDF 的解析/切段/元数据（随后可自行写 work/part_*.json 后 check/finalize）
NANOPUB_DEMO_PDF=/path/to/your-paper.pdf python3 scripts/nanopub.py demo

# 解析真实 PDF + 用你自己的断言文件（与 demo_assertions.json 同构：assertions + evidence）跑 check/finalize
NANOPUB_DEMO_PDF=/path/to/your-paper.pdf \
NANOPUB_DEMO_ASSERTIONS=/path/to/your-assertions.json \
python3 scripts/nanopub.py demo
```

不提供断言时，demo 如实以 0 断言收尾（`status=failed`、missing_information 记「未产出任何断言」），不会拿合成样例断言冒充真实论文断言。正式案例请用 `extract → 写 part → check → finalize` 流程。

## 样例与题集

- `resources/demo_paper.md`：合成样例论文（明确标注合成，非真实论文）。
- `resources/demo_assertions.json`：20 条从样例论文逐字派生的断言 + 20 条证据，覆盖 15 个受控谓词。
- `resources/question_set.md`：A–E 共 20 条可复用复核题。
- `examples/example_result.json`：最小示意输出（仅示例）。

## 限制与失败处理

- `quote` 必须逐字（允许去换行、以及软换行连字符双向归一：保留 PDF 原始 `-\n` 或规范化回连字符 `English-to-German` 均可，命中形态记录在 `verification.quote_match_forms`；不改写/翻译/拼接），否则判 `bad_quote`。
- **双栏 PDF 跨栏换行（已知限制）**：布局顺序提取会把右栏文字插进横跨栏缝的 quote 中间，导致逐字匹配失败。脚本会额外用内容流顺序（column-major，`pdftotext` 纯文本 / fitz 原始顺序）的语料兜底匹配一次，多数跨栏 quote 可命中；对仍失败的 quote，请改选**单行 quote**（一行之内不跨栏缝）。
- `predicate` 只能在受控词表内，不发明新谓词；强因果拿不准时选弱关系 `associated_with`（词表带 direction 方向与 weak_alternative 元数据）。
- 原子性/语义保真由 check 机械判定：>45 词、≥4 个数字、数字不在 quote、否定/情态/条件/比较丢失、相关当因果、Jaccard≥0.85 近似重复均 fail（详见 SKILL.md Validation 8–9）。
- 元数据拿不到写 `null`，不编造年份/版本；标题优先取第 1 页最大字号行的完整聚合（多行标题合并，字母间距/小大写标题自动折叠复原并跨行拼接，优先于被截断的首行或 PDF 元数据标题）；作者无法与机构/邮箱行可靠拆分时保持 `authors=[]` 并在 `provenance.paper.authors_note` 说明（case.json 提供 `authors` 时优先采用）。
- 扫描件无文本层：写 degradation 且 `status=failed`，不伪造文字；PDF 解析工具全部缺失时如实记 `text_layer=null`（未知），不把工具缺失写成无文本层。
- 断言找不到支撑证据：不写该断言，或 conditions 注明"待人工确认"且 confidence=low。

## 版本与链接

- 版本历史见 `CHANGELOG.md`。
- 作品公开链接见 `GITHUB_URL.txt`。
