# Changelog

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
