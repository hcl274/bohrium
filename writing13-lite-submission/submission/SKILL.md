---
name: latex-writing-compilation
description: 交付优先的 LaTeX 写作与编译：读 /input/case.json+task.md 契约与 .tex/模板，prep 定位工程 → build 真实编译（xelatex→pdflatex 引擎回退）→ 必要时 repair 安全修复 → check+finalize 回填 result.json；交付 .tex/.bib/BUILD.md 与编译 PDF，preview/PNG 默认跳过，脚本只做确定性 lint/编译、不代写正文。触发词：LaTeX、tex、编译、公式、表格、交叉引用、pdflatex、xelatex、模板、compile。
version: 1.7.4-lite
license: MIT
---

# LaTeX 写作与编译（Lite）

**交付优先**：先保证每个案例真实编译成功并交付 `.tex`/`.bib`/`BUILD.md`/编译 PDF，再跑校验；校验失败不阻塞已编译交付。脚本只做确定性 lint/编译/契约回填，**不代写正文**；`preview`/PNG 渲染**默认跳过**（可选、非必需）。

## 工作流（4 步）

**① 读契约与工程**：读 `/input/case.json`（`output_contract` 字段名、`main_file`）与 `/input/task.md`；定位 `.tex` 主文件、模板（`.cls`/`.sty`）、`.bib`。契约字段按实际产物回填（常见 `compiled_pdf`/`fixed_source`/`compile_status`/`unresolved_citations`/`root_causes`，以案例为准，不另造字段名）。

**② `prep` 定位工程**：`python3 /skills/weekly-skill/scripts/latex.py prep` —— 整树复制到 `work/src`（可编辑）+ `work/orig`（输入快照），写 `project.json`。核对 `project.json.main_rel` 指向真实主文件：按字母序可能被 `acl2019.tex` 之类模板说明文件抢占，需改回 `main.tex`。

**③ `build` 真实编译**：`python3 /skills/weekly-skill/scripts/latex.py build` —— 隔离目录真实编译，日志转根因 file:line；引擎回退 xelatex→pdflatex（英文/pdfTeX 论文可在前导加 `% !TEX program = pdflatex` 指定）；无引擎时如实 `unverified`，绝不伪造编译成功。

**④ 修复与交付**：失败先 `python3 /skills/weekly-skill/scripts/latex.py repair`（安全修复：仅缺宏包/引擎错配，不动正文/公式/引用）；仍失败则做最小前导补丁 → 重跑 `build`，同一根因 ≤3 轮。然后 `python3 /skills/weekly-skill/scripts/latex.py check` + `python3 /skills/weekly-skill/scripts/latex.py finalize` 回填 `result.json`（status 由编译 + lint + 契约必填字段决定）。

- **预览默认跳过**：不渲染 `preview/*.png`（pdftoppm 非必需），交付文本 + 编译 PDF + `BUILD.md`；确需目检再手动跑 `preview`。
- **预算**：64 请求 / 900 秒，主路径 `prep→build→(repair)→check→finalize`；紧张时先保三案例编译成功，再补校验。
