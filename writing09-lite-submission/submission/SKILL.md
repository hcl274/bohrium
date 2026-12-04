---
name: methods-experiments-writing
description: 交付优先的方法与实验章节写作：读 /input 契约（case.json/task.md）与材料（config.yaml/notes.md/train.log 等），extract 一条命令产出六段 brief 与 file:line 事实库，Agent 亲自写完整 methods.md（步骤/设置/参数/数据/对照/复现六要素成节），build/finalize 只做数字/版本/命令溯源校验并按契约回填 result.json，默认不生成任何二进制产物。触发词：方法章节、实验章节、实验设置、参数、复现、methods、experiments。
version: 2.5.0-lite
license: MIT
---

# 方法与实验章节写作（Lite）

**交付优先**：先由 Agent 亲自产出完整、可追溯的方法章节，再跑脚本核验；脚本只做数字/版本/命令溯源校验，不代写正文。预算紧张（64 请求 / 900 秒）时，优先保证三案例六要素齐全、交付 methods.md 与 result.json。

## 工作流（3 步）

**① 读契约与材料**：读 `/input/case.json` 的 `output_contract`（确切字段名以案例为准，常见 `methods_section`/`parameter_table`/`source_map`/`open_questions`）与 `/input/task.md` 要求；材料通常为 `config.yaml`/`notes.md`/`train.log`，也支持 .json/.toml/.ini/.py/.csv/.md/.txt/PDF 文本层。

**② 提取 brief，直接写出完整 methods.md**：

- `python3 /skills/weekly-skill/scripts/methods.py extract` —— 一次性产出 `/app/work/brief.md`（六段写作 brief + 冲突/缺口清单）与 `facts.md`/`facts.json`（带 file:line 的事实库），这是唯一需要了解其细节的脚本命令。
- Agent 读 brief.md + facts.md + task.md，**亲自写** `/app/work/draft.md`（交付时的 methods.md 即此稿），六要素各自 `## 标题` 成节：`## 数据与划分`、`## 方法与步骤`、`## 实验设置与参数`、`## 对照与评价`、`## 复现清单`、`## 限制与待确认`。正文每个数字/版本/命令必须来自材料原文，没有的值不写。

**③ build + finalize 回填 result.json**：

- `python3 /skills/weekly-skill/scripts/methods.py build` —— 把正文数字/版本/命令逐字（空白规范化）回映射到事实库，产出 review.md；有 fail 只改 review 指出的行，重跑 build（最多两轮）。
- `python3 /skills/weekly-skill/scripts/methods.py finalize` —— 组装 methods.md/参数表/questions.md，按契约回填字段并写 result.json（status 取 ok/partial/failed，由校验结果决定）。
- 数值溯源与 quote 校验：build 已把每个数值、版本号、完整命令逐字核对回材料 file:line，无来源即报 N01/V01/P02，改完再 finalize。
- 与 v2.5.0 一致：默认不生成任何二进制产物（docx/PDF）；确需时 `export WEEKLY_METHODS_BINARIES=1` 再跑 finalize。
