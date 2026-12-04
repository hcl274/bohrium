---
name: paper-to-bilingual-translation
description: 把科研文献（PDF/TXT/DOCX/HTML 或 case.json 内嵌正文）翻译成段落级、可核验的中英双语对照。交付优先：先一次性写完逐段译文再跑脚本核验，脚本只做确定性校验不代写译文；术语/数字/单位/引用标记/公式编号逐字保留。触发词：翻译、translate、文献翻译、双语对照、术语表、glossary、paper translation。
version: 1.0.0-lite
license: MIT
---

# 文献翻译 Skill（Lite）：交付优先 + 4 步工作流

**交付优先**：先一次性写完逐段译文，再跑脚本。脚本（prepare/verify/finalize）只做解析、确定性校验与组装，**绝不代写译文**。预算（64 次模型请求 / 900 秒）紧张时，优先保证三个案例的翻译完整，宁 partial 不 failed；未译段落如实标缺口，不粉饰、不伪造。

## 工作流（4 步；脚本命令与 v1.0.0 相同）

**① 读契约与材料**
读 `/input/case.json`（`output_contract` 的 required 字段与 `case_id`）与 `/input/task.md` 的翻译边界；定位材料（PDF/TXT/DOCX/HTML/内嵌正文）。`python3 /skills/weekly-skill/scripts/prepare.py run` 产出 `work/segments.json`（`id` 如 `S0001-001`、`page`、`type`、`text`）与 `work/glossary.json`。

**② 直接完成逐段翻译**
读 `work/segments.json`，按序逐段翻译，写 `work/translations.json`：`{"translations":[{"id":"S0001-001","zh":"…","status":"done","note":"","basis":"…"}]}`，累加全部已译条目、每批落盘，不要最后才写。规则：
- 术语：case.json 自带 glossary 最高优先级，锁定（`status=locked`+`target`+逐字 `evidence.quote`）后全篇同一译名；缩写词保留原缩写并给中文全称。
- 数字/单位/引用标记 `[N]`/公式编号 `(N)`/专名/邮箱令牌/脚本命令逐字保留，不改、不漏。
- `formula`/`ref` 保留原文：`status=done`+`note=公式保留原文/参考文献保留原文`，不用 `〔未译〕`。
- 未译段：`〔待补:原因〕` 占位或直接缺条目，缺口如实暴露。

**③ 跑一次 verify 核验**
`python3 /skills/weekly-skill/scripts/verify.py`。确定性校验数字多重集、单位、引用/公式编号、术语一致率，产出 `work/verification.json` 与 `failed_segments`。**先翻译后核验**；只修 `failed_segments` 重跑 ≤1 次，已通过段不动，warning 不改。

**④ 无条件收尾**
`python3 /skills/weekly-skill/scripts/finalize.py`。组装 `translation.md`/`glossary.csv`/`result.json`（16 字段 + `output_contract` 原样回填 + `case_id`），诚实判定 `ok`（coverage_rate==1.0 且 fail_count==0）/`partial`（有译文但未全覆盖）/`failed`（无译文）。未译段豁免：缺口写进 `coverage` 与占位标记，不伪造。

细规则见 `resources/result_schema.json`；示意输出见 `examples/example_result.json`。
