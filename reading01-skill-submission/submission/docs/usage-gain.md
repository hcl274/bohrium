# usage-gain：裸 pdftotext 基线 vs 本包（真实案例实测）

本文用「阅读01」真实测试案例量化本包相对**裸 `pdftotext -layout`**（不写任何后处理）的增益。所有数字来自 2026-12-03 在本沙箱的复跑，方法是公开命令，样本是同一份 PDF；不含平台正式案例得分。

## 1. 样本与方法

- **样本**：`skill-tests3/reading01/input/gpt3.pdf`（arXiv:2005.14165，*Language Models are Few-Shot Learners*，75 页，6,768,044 字节，sha256 `97fd272f1fdfc18677462d0292f5fbf26ca86b4d1b485c2dba03269b643a0e83`）。案例 `gpt3-reading-01`，合同要求 `document_structure.{title,authors,affiliations,abstract,sections,tables,figures,references}`、`answers`（q1–q6：标题/作者数/摘要首句/最大模型参数量/TriviaQA few-shot 准确率/参考文献数）与 `notes.md`。
- **环境**：Linux，Python 3.12.4（仅标准库），Poppler `pdftotext`/`pdfinfo`/`pdftoppm`，无 PyMuPDF/pdfplumber/tesseract。
- **基线**：`pdftotext -layout input/gpt3.pdf` → `gpt3_baseline_layout.txt`（280,654 字节），不做任何后处理——即一个没有本包的 Agent 拿到的最常见全文文本。
- **本包**：`scripts/parse_pdf.py run` → `parsed.json` + `extracted_text.md`（242,319 字节）+ `extracted_chrome.md` + `result.json`；随后重放参考运行中同一份 Agent 答案与 14 条证据（保证对比的是同一答题内容），再跑 `scripts/finalize.py`。
- **命中判定**：NFKC 归一 + 空白折叠 + 断词连字符还原后的**连续子串**命中（与本包 `_match_quote` 同一归一化）。

```bash
# 复跑命令
pdftotext -layout input/gpt3.pdf gpt3_baseline_layout.txt
SKILL_ROOT=<submission> WEEKLY_INPUT_DIR=input WEEKLY_WORK_DIR=verify_work WEEKLY_OUTPUT_DIR=verify_output \
  python3 -B "$SKILL_ROOT/scripts/parse_pdf.py" run
python3 -B "$SKILL_ROOT/scripts/finalize.py"
```

## 2. 结果对比

### 2.1 关键答案字符串逐字命中

| 答案项 | 裸 pdftotext | 本包 |
|---|---|---|
| q1 论文标题 | ✓ | ✓ |
| q3 摘要第一句话 | ✓ | ✓ |
| q4 最大参数量 "175 billion" | ✓ | ✓ |
| q5 TriviaQA few-shot "71.2" | ✓ | ✓ |
| q2 作者姓名（31 位，不含 ∗/† 符号） | 31/31 | 31/31 |
| q2 含脚注符号的逐字 quote（如 "Tom B. Brown ∗"） | ✗（layout 把 ∗ 拆到另一视觉行，连续命中失败） | ✓（C1 块级校验通过） |
| q6 参考文献 | 144 行以 `[` 开头的原始标记行（References 标题之后；含跨页/跨栏被拆断的行，无条目分组、无页码定位） | **143 条结构化条目**（每条含 page/block 定位，编号与续行归并） |

### 2.2 证据覆盖率（同一批 14 条 Agent 证据）

| 指标 | 裸 pdftotext | 本包 |
|---|---|---|
| 逐字 quote 在输出文本中连续命中的条数 | **10/14** | 正文 dump 13/14；块级逐字校验（finalize C1）**14/14** |

- 基线未命中的 4 条：`answers.q2.names`、`answers.q2.count`（作者名与 `∗` 被 layout 拆行）、`answers.q6.first_entry`（`[ADG + 16]` 的空格被 layout 改写为 `[ADG+ 16]`）、`answers.q6.last_entry`（quote 截断在断词连字符 "Chris-" 处，layout 把后续块拼成 "Christiano"）。
- 本包正文 dump 未命中的 1 条（`answers.q6.last_entry`）：quote 在原始 block `U0075000` 内逐字存在，dump 归一化跨块把 "Chris-\ntiano" 还原成 "Christiano" 所致——块级校验（最终 `result.json` 的 verified 口径）通过；正文 13/14、块级 14/14。
- 终态：`result.json` 证据 195/195 verified（结构证据随 22 表/89 图增加），`fail_count=0`。

### 2.3 页眉页脚/页码分离

| 指标 | 裸 pdftotext | 本包 |
|---|---|---|
| 正文中混入的裸数字行 | 86 条（其中 74 条是页码，其余为图表内数字标签） | 正文剩 13 条（坐标轴标签等），**74 个页码 + 29 条脚注 + 5 个侧轨块全部移入 `extracted_chrome.md` 并保留坐标** |

本包页眉页脚规则：外缘 8% 高度带内、同文重复 ≥2 页才标记；只标记不删除（块坐标仍在 `parsed.json`，正文 dump 排除、侧车保留）。

### 2.4 表格结构

| 指标 | 裸 pdftotext | 本包 |
|---|---|---|
| 结构化表格 | 0 张（只有视觉散排文本） | **22 张**（等长 `rows` + `ncols` + 题注 + bbox + 续表分组） |
| 空单元格语义 | 无 | `cells` 与 `rows` 平行：文本=内容、`""`=有框无文本、`null`=该行无此单元格（11 张表含 null 单元格、3 张含 "" 单元格） |

### 2.5 页码定位与证据回查

裸 pdftotext 只有按 `\f` 分页的文本流，没有块坐标；本包每条答案证据带物理页码 + block id，`finalize.py` 逐条校验页码在 1..75 内、quote 在声明页块内连续命中，并为通过校验的 quote 自动补所在块 `context`（原文 + bbox）。

### 2.6 解析预算（--pages）

| 指标 | 全量解析 | `run --pages 1-3` |
|---|---|---|
| 区块数 | 4,159 | 147 |
| `extracted_text.md` 大小 | 242,319 字节 | 8,598 字节（**3.5%**） |
| 实际解析页 | 75 | 仅物理页 1–3（`source.page_scope=[1,2,3]`；`source.pages` 仍为 75，证据页码校验不受影响） |

只问 q1–q3（标题/作者/摘要）时，Agent 需要读的材料从 75 页降到 3 页，请求预算留给作答与证据核对。

## 3. 局限与诚实声明

- 本样本为**单栏**论文，无法在此案例上演示双栏阅读顺序增益（双栏由 `selftest` 合成样张回归覆盖）。
- 基线数字给了“整文连续命中”的宽松口径（不要求页码定位）；本包则按更严的“同页单块连续 + 页码”口径校验，口径上本包已偏严，结论仍占优。
- 表格空单元格的 `""`/`null` 是列带几何推断（`cell_semantics` 字段明示），不是画线识别；边框确凿的表格由原生 PDF 库路径提供 None→""。
- 以上是本地可复现测量，不是玻尔平台正式评分，也不应外推为分数差。
