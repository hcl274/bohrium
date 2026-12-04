---
name: academic-language-polish
description: 对学术文本（纯文本/Markdown/LaTeX/章节稿）做逐句最小编辑润色：修正语法、搭配、标点、术语与语域，保持原意、数据、单位、引用编号、公式、图表指向与限定强度不变，交付 polished.md、changes.csv、before_after.md 与 result.json。触发词：润色、polish、proofread、语法、术语统一、学术语言。不适用：纯翻译或无润色要求的改写。
version: 1.3.3-lite
license: MIT
---

# 学术语言润色（Lite）

## 交付优先

- 完整交付 > 过程展示：先产出完整润色结果再跑核验；解释性输出可省，交付物不可缺。
- 预算 64 请求 / 900 秒；约 780 秒或 56 次请求时立即 finalize 落盘 partial；预算紧张优先保证三案例润色完整。
- 脚本只核验与确定性回退，不代写润色：润色由 Agent 亲自完成；脚本入口退出码恒为 0，失败也写 result.json。

## Workflow（3 步）

1. **读契约与草稿**：读 `/input/case.json` + `task.md` 的 `output_contract`/风格/术语约束/目标语域，以及 `/input` 原稿（`.md/.txt/.tex`；`task.md`/`README` 不是原稿）。再跑 `python3 /skills/weekly-skill/scripts/polish.py prepare` 切句并注册保护 span（数字/单位/引用/公式/图表指向）到 `work/segments.json`。
2. **亲自润色（核心）**：Agent 逐句最小编辑，直接写 `work/polished.json`（每段 `{"id","polished"}` 全文，即 polished.md 草稿）与 `work/changes.json`（`{"changes":[{"position","original","revised","type","reason"}]}`；`type` 取 `resources/edit_types.json`，未改句不进 changes）。数字/单位/引用编号/公式/图表指向与限定强度逐字不动。
3. **核验与收尾**：`python3 /skills/weekly-skill/scripts/polish.py verify`；数字/引用等保护项被改、限定漂移或否定删除即 fail，命中则 `python3 /skills/weekly-skill/scripts/polish.py repair` 句子级回退原文并重跑 verify。最后 `python3 /skills/weekly-skill/scripts/polish.py finalize` 组装 polished.md/changes.csv/before_after.md 并回填 result.json（case_id/summary/artifacts/primary_result/coverage/verification；status=ok 需全段润色 + fail=0 + 必填字段齐全）。时间充裕可选 `selftest` 自检。
