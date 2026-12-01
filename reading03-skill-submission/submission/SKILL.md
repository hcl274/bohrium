---
name: paper-to-bilingual-translation
description: 将科研文献（PDF/TXT/DOCX/HTML 或 case.json 内嵌正文）翻译成段落级、可核验的中英双语对照，含术语表锁定、长文分段续译与机械核验。当任务涉及文献翻译、论文翻译、术语一致性、双语对照、译文核验、段号对齐时使用。触发词：翻译、translate、文献翻译、双语对照、术语表、glossary、paper translation。
version: 1.3.0
license: MIT
---

# 文献翻译 Skill：段落级双语对照 + 术语表 + 机械核验

先**逐条读 output contract**（`resources/result_schema.json` 的 required 字段、`case.json` 里原样回填的 `output_contract`、`examples/example_result.json`），抠出确切文件名（`translation.md`/`glossary.csv`/`extracted_text.md`/`result.json`）、确切 JSON key（`segments[].id`、`translations[].zh`、`evidence[].quote`、`coverage.required/done/rate/missing/notes`）与状态枚举 `ok/partial/failed`。**`status` 由字段值计算，不由乐观决定**；任何必填字段为空都要写进 `missing_information`，绝不静默丢弃。

把一篇科研文献译成**可复核的双语对照结果**，而不是给大意或改写。四个硬约束：

- **术语稳**：同一术语在标题/摘要/正文/图注/结论中始终用同一译名；术语表能被脚本真正执行，而不是只写在提示里。
- **段落全**：跨页、跨栏、跨章节不漏段、不重复、不错位；段号与原文一一对应。
- **关系准**：指代、否定与限定、因果与让步、数字单位、公式编号与文献引用标记与原文一致。
- **可核验**：每段译文能指回原文具体段号并说明译法依据；译不准的地方明确标注，不粉饰。

## 契约与输入输出

- 输入 `/input`：`case.json`（可能带 `output_contract` 与 `case_id`）、`task.md`、科研材料（PDF 或 TXT/DOCX/HTML，或 case.json 内嵌正文）。
- 工作 `/app/work`：中间产物 `segments.json`、`glossary.json`、`translations.json`、`verification.json`。
- 输出 `/app/output`：`translation.md`、`glossary.csv`、`extracted_text.md`、`result.json`（17 个顶层字段 + `output_contract` 原样回填 + `case_id`；字段契约见 `resources/result_schema.json`）。
- 关键子结构：`evidence[]` = `{id, claim, quote（逐字原文）, locator, kind, verified}`；`coverage` = `units_total/units_translated/coverage_rate` + 规范化 `required/done/rate/missing/notes`；`verification` = `checks` + `check_summary`（S4–S8）+ `fail_count/warn_count/basis_missing`；`missing_information` = 必填字段缺口清单（`field/reason/severity`）。
- `case_id` 与 `output_contract` 在 `case.json` 任意层级递归查找；找不到才用 `unknown` / `{}`，不编造。

## Workflow

1. **盘点输入**：`python3 /skills/weekly-skill/scripts/prepare.py run`。递归扫描 `/input`（按 `%PDF-` 识别 PDF，按扩展名识别 TXT/MD/HTML，回退 `case.json` 内嵌正文），纠正双栏阅读顺序、切段并抽术语候选，写 `work/segments.json` 与 `work/glossary.json`，并落早期 partial `result.json`。
2. **读段与术语候选**：读 `work/segments.json`（`segments[]`：`id` 形如 `S0001-001`、`page`、`type`、`text`）与 `work/glossary.json`（`glossary[]`：`source`、`status=candidate`）。
3. **锁定术语表**：为高频、领域关键、缩写词定译名。**没有原文逐字 quote 的术语不得锁定**——锁定条目必须填 `target`、把 `status` 改为 `locked`，并在 `evidence` 写 `quote`（从某段 `text` 逐字复制的原文片段）与 `id`/`page`。不锁定的保持 `candidate`。缩写词通常保留原缩写并给中文全称，如 `NLP` → `自然语言处理（NLP）`。
4. **逐段翻译**：按 `segments[]` 顺序翻译，段号与原文一一对应；按类型处理：
   - `heading` → 翻译为标题，保留编号（`1 Introduction` → `1 引言`）。
   - `text` → 完整直译，不压缩、不扩写、不改变逻辑关系与否定范围。
   - `caption` → 翻译图注/表题，保留 `Figure N:`/`Table N:` 编号。
   - `formula` → **公式保留原文**，`zh` 填原文，`note` 写 `公式保留原文`。
   - `ref` → **参考文献条目保留原文**，`zh` 填原文，`note` 写 `参考文献保留原文`。
   每段写入 `work/translations.json`：`{"translations":[{"id":"S0001-001","zh":"…","status":"done","note":"","basis":"…"}]}`。非公式/参考文献段必须写 `basis`（译法依据/存疑说明，如"直译保留否定范围"、"按术语表译 X 为 Y"或"〔存疑:…〕"），留空会被 S8 记为 warning。**每批（8–12 段）落盘并累加全部已译条目**；长文跨页跨栏按稳定段号续译，不合并、不跳号。
5. **机械核验**：`python3 /skills/weekly-skill/scripts/verify.py`。检查数字/单位/引用标记 `[N]`/公式编号 `(N)`/术语一致率/译法依据，产出 `work/verification.json` 与 `failed_segments`。
6. **只改 fail 的段**：读 `work/verification.json`，仅重译 `failed_segments` 里的段（数字缺失、引用标记缺失、无译文、占位未完成），更新对应 `zh`，再次运行 verify。已通过的段不动。
7. **无条件收尾**：`python3 /skills/weekly-skill/scripts/finalize.py`。无论前序是否全部成功都要执行；它组装 `translation.md`、`glossary.csv`、`result.json`，按实际字段值诚实判定 `ok/partial/failed`。

## Validation

脚本真实执行的机械检查（对应 `verify.py` S4–S8 与 `finalize.py` 状态判定）：

1. **输入发现/切段非空**（`prepare.py`）：`segments[]` 非空且每个 `id` 形如 `S+页码+序号`、`src_chars>0`；PDF 无文本层时写 `degradations`，不伪造文字。
2. **S4 数字守恒**：原文每个数字 token 都出现在译文（`numbers_missing` 计 failure）。
3. **S5 单位守恒**：原文"数字+单位"组合的单位后缀仍出现在译文（`unit_unverified` 计 warning）。
4. **S6 引用/公式编号守恒**：`[N]` 引用与 `(N)` 公式编号保留（`citations_missing`/`formula_numbers_missing` 计 failure）。
5. **S7 术语一致**：locked 术语的目标译名在术语出现的每段译文内出现（逐段映射，输出 `glossary_consistency.ratio`）。
6. **S8 译法依据**：非 `formula`/`ref` 段必须写 `basis`（`basis_missing` 计 warning）。
7. **状态自洽**（`finalize.py`）：`status` 从实际字段值计算，`ok` 要求 `primary_result.unit_index` 非空、`coverage_rate==1.0`、`fail_count==0`、`evidence[].verified` 全为 true、锁定术语都有逐字 quote、且 `verification.json` 确已执行；任何缺口写入 `missing_information` 并按缺口降级为 `partial`/`failed`。

## Failure modes

| 症状 | 动作 | 落点 |
|---|---|---|
| 无文字层/扫描件 | 走 OCR 降级声明，`status=failed` 注明"需 OCR"，不伪造文字 | `degradations` |
| PDF 加密/损坏致 0 段 | 仍输出合法 17 字段 `result.json`，`errors[]` 记录原因 | `errors` |
| 双栏/多栏错序 | 先做栏缝检测再按列排序；无法判定时按 (col, y, x) 稳定排序 | `segments[].col` |
| 术语冲突（同一源词多个译名） | 只保留一个 `locked`，冲突记录进 `uncertainty`/`pending_human`，不得静默择一 | `uncertainty` |
| 公式/参考文献被要求翻译 | 按本 Skill 约定保留原文并写 `note`，不判为未译 | `translations[].note` |
| 必填字段缺失（某段未译/机械 fail/证据未通过/核验未执行） | 逐项写入 `missing_information`（field+reason+severity），`status` 降级 `partial`/`failed` | `missing_information` |
| 输出目录不可写 / 依赖缺失 | 所有脚本退出码恒 0，异常写入 `result.json.errors`；fitz→pdfplumber→`pdftotext -bbox`→`pdftotext -layout` 逐级降级 | `errors`/`degradations` |

## 预算与断点

- 硬预算：**64 次模型请求 / 900 秒 / 单次响应 16384 token**（含 reasoning）。
- 到约 **780 秒或 56 次请求**时停止扩写新段，直接 `verify.py` + `finalize.py`；已写条目不删。
- 每批翻译写一次 `translations.json`，确保超时/被杀也有可收尾的 partial 结果。

## 术语表格式与占位符语义

`glossary.json` / `glossary.csv`（列 `source,target,status,evidence_id,quote`）：

```json
{"glossary": [
  {"source": "reading order", "target": "阅读顺序", "status": "locked",
   "evidence": {"quote": "reading order detection", "id": "S0001-003", "page": 1}},
  {"source": "NLP", "target": "自然语言处理（NLP）", "status": "locked",
   "evidence": {"quote": "NLP", "id": "S0001-001", "page": 1}}
]}
```

锁定 10–40 条即可，关键是**全篇一致**，不是数量多。占位符务必分开：

| 占位符 | 含义 | 计入完成？ |
|---|---|---|
| `〔待补:原因〕` | 尚未翻译 | 否（coverage 缺口） |
| `〔未译:原因〕` | 脚本占位（如公式/引用保留原文应改用 `note`） | 否 |
| `〔存疑:原因〕` | 已译但不确定（如术语歧义、原文残缺） | 是，但记 warning |

公式/参考文献的"保留原文"不是"未译"，应 `status=done` + `note=公式保留原文/参考文献保留原文`。

## 最小示例

输入 `case.json`：`{"case_id":"demo"}`；材料为 3 段正文的 PDF/TXT。调用：

```bash
python3 /skills/weekly-skill/scripts/prepare.py run
# 读 work/segments.json，锁定术语并写 work/glossary.json
# 逐段翻译并写 work/translations.json（示意输出见 examples/example_result.json，仅作示例）
python3 /skills/weekly-skill/scripts/verify.py
# 重译 failed_segments
python3 /skills/weekly-skill/scripts/finalize.py
```

## 文件清单

- `scripts/prepare.py` 解析 + 切段 + 术语候选 + `selftest` 端到端回归（含必填字段缺失负例）
- `scripts/verify.py` 数字/单位/引用/公式/术语/译法依据机械核验（S4–S8）
- `scripts/finalize.py` 组装 translation.md + glossary.csv + result.json，计算 `missing_information` 并按字段值定 status
- `scripts/_common.py` 路径、17 字段骨架、输入发现、quote 归一化等共享工具
- `resources/result_schema.json` result.json 字段契约（17 顶层字段，与脚本实际输出一致）
- `examples/example_result.json` 最小示意输出（标注为示例）

交付前的 `finalize.py` 会重新核验当前译文，而非沿用旧报告。重复段号、数字或引用漏失、可直接识别的数量单位错配，以及锁定术语漏用，均在报告中定位到受影响段落。译成中文文字的单位由 Agent 根据上下文核对。
