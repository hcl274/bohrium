# Changelog

## 1.3.3 — 2026-12-01

- 修复（存储单位盲点，LoRA 材料复现）：`_UNIT_RE` 单位表新增字节族 `B/KB/MB/GB/TB/PB/EB`、`KiB/MiB/GiB/TiB/PiB/EiB`、bit 族（`bit/Kbit/Mbit/Gbit/Tbit`）与 bps 族（`Kbps/Mbps/Gbps/Tbps`），`175B`/`350GB`/`35MB`/`1.2TB` 现整体注册为 `number_unit`，`1.2TB` 不再拆出裸 "1"；单位前必须紧跟数字（正则结构性要求，裸 "B" 不受影响），多字母单位被单字母前缀部分匹配时会被尾部 `(?![A-Za-z\d])` 拒绝并继续匹配更长备选（`350GB` 不会停在 "G"），与既有 `M`/`K`/`A` 等单字母单位不冲突。
- 修复（千分位逗号拆分）：`_NUMBER_RE` 数字部分接受 `\d{1,3}(,\d{3})+` 千分位形式，"10,000×"、"12,288" 现作为**一个** number token 注册（逗号保留在 span 文本），不再拆成 "10"+"000"、"12"+"288"；`_UNIT_RE` 数字部分与 `_SLASH_PAIR_RE` 的 `_NUM_PART` 同步支持千分位（如 `1,024 GB`、`12,288/16,384` 整体注册）。
- selftest 扩展：负路径 15 → 21 例（新增 175B/350GB/35MB/1.2TB/12,288/10,000× 篡改），span 检测断言 6 → 8 例（存储单位整体 number_unit、千分位数字整体 number），新增 verify/repair 端到端断言：含全部六个新 token 的草稿逐处篡改后 verify 必须全部拒（protected_changed）、repair 必须整句确定性回退原文；`all_passed=true` 才视为无回归。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.3.3。

## 1.3.2 — 2026-12-01

- 修复（语域识别）：标题含 "abstract" 的期刊论文草稿（如 `Polish BERT draft text (introduction and abstract sections)`）不再误判为"英文摘要"。判定改为信号优先级：审稿回复/基金/学位论文任务型信号 → 期刊论文结构性信号（作者/venue/章节标题/引用编号/作者-年份引用/期刊·投稿·manuscript 字样，含稿件正文）→ 明确的摘要任务信号（英文摘要/摘要/write·generate·polish 等与 abstract 搭配）→ paper/article 兜底 → 孤立 "abstract" 一词；语域检测移入 `_checks.py` 并新增 selftest 断言（journal 压过 abstract、摘要任务、孤立 abstract 三个用例）。
- 修复（span 注册边界）：
  - `80.5%` 现在注册为 `number_unit` 而非 `number`（`_UNIT_RE` 尾部 `\b` 在两个非单词字符之间不成立导致百分数漏配，改为 `(?![A-Za-z\d])`）；
  - `110M`/`340M` 注册为整体 `number_unit`（单位表新增 M=百万，置于多字母单位之后不抢占 mM/mL/mW），不再回溯出 "11"/"34" 碎片（`_NUMBER_RE` 尾部加 `(?![A-Za-z\d])` 挡住部分匹配）；
  - 斜杠数字对 `110M/340M`、`v1.1/v2.0` 整体注册一次（`_SLASH_PAIR_RE`），绝不把数字 token 从斜杠处拆开；版本号 token（`v1.1`）整体注册，不再出现 "1"/"0" 碎片；
  - 作者-年份引用允许 `et al.,` 后逗号（`_CITE_AUTHYEAR_RE`），`(Peters et al., 2018a)` 整体为 citation span；裸露的年份+字母后缀（`2018a`）不再被 IGNORECASE 下 "A" 误判为单位，按 number 整体注册。
- selftest 扩展：负路径 12 → 15 例（新增百分数/斜杠对/版本号篡改）+ 6 个 span 检测行为断言 + 3 个语域判定断言，全部通过（`all_passed=true`）才视为无回归。
- 版本号：SKILL.md frontmatter、README、`polish.py`/`_checks.py`/`_common.py` 同步为 1.3.2。

## 1.3.1 — 2026-12-01

- 修复：`artifacts[].path` 不再硬编码 `/app/output/*`，改由实际输出目录（`WEEKLY_OUTPUT_DIR`，未设置时默认 `/app/output`）推导；`missing_information` 对产物路径的检查同步使用实际输出目录。
- 修复：保护 span 检测不再把引用括号（`[13]`、`[35, 2, 5]`）内的数字重复注册为 number span；公式/图表指向/数字单位 span 内部的数字同样不重复注册，同一内容不再产生重复告警。数字正则加 `(?<!\d)` 前瞻，避免 `P100` 之类 token 的数字片段被误注册。
- 修复：`selftest` 结果改为 merge 保留——`verify`/`repair` 重写 `verification` 时携带此前 `result.verification.selftest` 与 `work/verification.json` 里的 selftest，`selftest` 本身同时写 `work/verification.json`，`finalize` 兜底合入；无论 selftest 在 finalize 前还是后运行，最终 `result.json` 都保留 `verification.selftest`。
- 修复：包内默认术语表（`resources/glossary.json`）条目仅在原文/改文实际命中时进入 `term_table`（并标 `default=true`），0/0 命中的默认术语不再混入结果（术语表回扫/锁定检查不受影响）。
- README 相应更新（产物路径随环境变量、selftest 落盘与保留语义、默认术语过滤说明）。

## 1.3.0 — 2026-12-01

- 拆分脚本：`polish.py`（入口编排 + prepare/finalize）与新增 `_checks.py`（verify/repair/selftest 与全部机械校验），单文件更小、评测链路更稳。
- `finalize`：任务要求双语但缺 `bilingual.md` 时，按段落自动生成原文/改文并列兜底对照稿并标注需人工补译（完整性）。
- `finalize`：`case_id` 取不到时回退输入目录名（`input:<目录名>`），不再直接 `unknown`（契约一致性）。
- `finalize`：从 `case.json`/`task.md` 识别目标文体（期刊/学位/基金/审稿回复/摘要），未明说时按默认中性学术语域处理并写 `uncertainty`（可靠体验）。
- `prepare`：检测中英日等多文种混排，写 `degradations`，日文内容原样保留（异常处理）。
- `selftest`：用例扩到 12 例（新增单位篡改、图表指向改动、中文限定削弱、中文数字篡改），结果落盘 `result.verification.selftest`（增益可验证性）。
- `_common.read_json` 支持 UTF-8 BOM（utf-8-sig 优先）；`runtime.script_versions` 记录各脚本版本。
- 扩展 `resources/hedging_lexicon.json`：weak/strong 各补充中英条目（如 plausibly/reportedly/tentatively、proven/conclusively、初步/推测/尚待、毫无疑问/确凿）。
- `resources/result_schema.json`：verification 增加可选 `selftest` 属性。
- 新增本文件与 `GITHUB_URL.txt`。

## 1.2.0

- 17 字段 result.json 骨架 + `output_contract` 原样回填 + `missing_information` 与 status 自洽。
- 保护 span（数字/单位/引用/公式/图表指向）、限定强度守恒（双向）、否定范围保持、术语 locked 回扫、修改记录五要素、repair 句子级确定性回退、负路径 selftest。

## 1.1.0

- 术语表加载（case.json 内嵌 / resources 兜底 / glossary 文件）、缩写首次出现检查、无术语表轻量一致性回扫。

## 1.0.0

- 首个版本：prepare/verify/repair/selftest/finalize 单脚本多子命令骨架。
