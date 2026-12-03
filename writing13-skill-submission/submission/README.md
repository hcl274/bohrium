# latex-writing-compilation

把稿件（Markdown/纯文本/章节稿/PDF 文本）与模板（.cls/.sty）整理成可编译、可维护的 LaTeX 源码，交付完整源码树 + .bib + BUILD.md + 可复核日志/构建收据 + PDF 页面渲染预览；支持 `run` 单命令闭环、静态 lint、真实编译日志根因定位（file:line + 宏包映射 + 级联假设）、安全 `repair`、修复闭环（verify/rollback）、句级引用审计 `cites`、页面预览与目检记录 `preview`、fact guard（含模板文件改动告警）、evidence/sources 映射与契约回填校验。

## 解决什么问题

基础 Agent 做 LaTeX 的六类失败模式，本 Skill 用脚本固定：

1. 只交 PDF/截图 → 强制交完整可编辑源码树 + BUILD.md + 渲染页预览。
2. 无编译环境不声明 → 无编译器诚实写 `unverified`。
3. 报错只处理第一条 / 修症状不修根因 → `-file-line-error` 收集全部错误 + 根因分类 + 级联假设，`verify` 实测闭环；顽固级联用一次性副本二分隔离（`\iffalse`→MRE→宏包剔除），隔离修改不进交付。
4. 见未定义命令就补宏包 → 先做富解释（自定义宏/已加载宏包/缺子文件/缺宏包），再决定。
5. 全局替换 `&` 或删内容压报错 → 逐字符判断 `&` 环境（文本/表格/数学对齐），禁止全局替换/删除。
6. 旧 PDF 冒充本轮产物 / 契约字段对不上 → 隔离构建目录 + 源码树 SHA-256 新鲜度校验 + 契约/产物路径复核。
7. 只编译通却没做题面修改 → `tasks.json` 记录要求、目标、动作与证据；自动播种项仅作审阅索引，Agent 明确 `pending_human` 或伪造 `done` 证据仍会降级，避免把“未回填台账”误判为交付失败。
8. 评审看不到编译证据 → 把 `build.json`、`logs/build.log`、`logs/main.log`、`verification.json`、`changes.diff` 与 `preview/*.png` 一并写入输出；`evidence[]`/`sources[]` 给出真实路径与 SHA-256。
9. 引用键存在但引用与句子无关 → `cites` 输出每个 `\cite` 的句子上下文与 `.bib` 命中，逐句核对；不支持该句的移除/改写并记录。
10. 为压编译错误篡改官方模板 → `.cls/.sty/.bst` 改动进入 `template_files_edited` 并 `pending_human` 要求人工确认理由。
11. biblatex 后端猜错 → 按 `backend=` 选项选择 bibtex/biber；缺 biber 时以 bibtex 尝试并如实记录。
12. 宣称“可复现”但无证据 → 同源码树连续构建 PDF 哈希比对给出 `byte_identical` true/false/null，null 不冒充证明。

## 方法

稿件/模板/文献库发现 + Markdown→LaTeX 脚手架（`tabularx` 可换行三线表、原生 `.bib`、提供 `.sty`、中文 `xeCJK`）+ 全工程静态 lint（递归子文件、剔除注释/verbatim、花括号/数学定界符/重复 label/未定义 ref-cite/环境配对）+ 隔离目录真实编译（主文件支持子目录，`\input/\include` 与 `.bib/.sty/.cls` 相对主文件/工程根解析，bibtex/biber 按 `backend=` 选择）+ 引擎显式探测 + 日志错误分类 + 最终 ref/cite/rerun/Overfull 检查 + 模板必填项与题目要求台账 + fact guard（数字/单位/上下标/符号/引用键/label-ref/公式编号/模板文件改动）+ 句级引用审计 + PDF 渲染预览与目检记录 + 同源码树重复构建字节一致性弱证据 + 源码/PDF 新鲜度 + output_contract 与产物路径回填校验。单脚本多子命令：

`run / prep / scaffold / lint / build / repair / repair --safe / cites / preview / ampersands / verify / rollback / check / check --require / doctor / selftest / selftest --bad-projects / finalize`

## 依赖

脚本纯 Python 标准库；编译依赖 TeX 发行版，按引擎回退链探测：`% !TEX program` 指令与 `case.json` 的 `engine` 字段优先（只在二进制真实存在时采用）→ 正文 CJK 优先 xelatex → latexmk → xelatex → pdflatex → lualatex → tectonic（latexmk 驱动级失败标 superseded 回退直引擎）；全部缺失时如实声明 `unverified`。仅按 PATH 探测，不硬编码发行版路径。

## 输入 / 输出

- 输入：`/input/`（稿件 `.md/.txt/.docx`、模板 `.cls/.sty`、`.bib`，或已存在的 `.tex` 工程（含子文件/图片）、`case.json`、`task.md`）
- 输出：`/app/output/`
  - `src/` 可编辑源码树（子文件/图片/模板/bib 相对路径保留）
  - `BUILD.md` 构建记录（主文件/引擎/轮次/宏包/命令/日志/根因/PDF 哈希）
  - `build.json`、`verification.json`、`requirements.json` 机器可读构建与校验记录
  - `logs/build.log`、`logs/main.log` 真实编译日志（脱离 `/app/work` 仍可复核）
  - 编译成功附 PDF 预览 + `preview/*.png` 渲染页
  - `changes.diff` + `change_log.json` 真实修改记录
  - `result.json` 结构化结果（`output_contract` 各键回填**实际产物值**（主稿/PDF/编译状态/构建日志/预览页/结果文件路径，不复刻输入 null 模板）+ `case_id` 原类型保留 + `evidence`/`sources` + `missing_information`（确实未回填的键+原因）+ `contract_validation` + `visual_check` + `citation_audit`）

## 调用步骤

推荐单命令闭环：

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
python3 "$SKILL_DIR/scripts/latex.py" doctor    # 可选：探测 latexmk/xelatex/pdflatex/lualatex/tectonic/bibtex/biber/pdftotext/TeX 版本
python3 "$SKILL_DIR/scripts/latex.py" run       # prep→scaffold→lint→build→安全repair→cites→check(渲染预览)→finalize
```

需要手工控制时：

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
python3 "$SKILL_DIR/scripts/latex.py" prep       # 发现材料，整树复制 src+orig，播种 tasks.json（状态 noted）
# 需要审计时再编辑 work/tasks.json：target/action/evidence/status；pending_human 需写 reason
python3 "$SKILL_DIR/scripts/latex.py" scaffold   # Markdown→LaTeX 骨架 → src/main.tex
# 精修/修复 src/；只改题面要求的最小范围
python3 "$SKILL_DIR/scripts/latex.py" lint       # 静态检查
python3 "$SKILL_DIR/scripts/latex.py" build      # 隔离目录真实编译 + 根因 + 级联假设
python3 "$SKILL_DIR/scripts/latex.py" repair     # 仅缺宏包/引擎错配的安全修复
python3 "$SKILL_DIR/scripts/latex.py" ampersands # 判断 & 环境（文本/表格/数学对齐）
python3 "$SKILL_DIR/scripts/latex.py" verify     # 前后错误对比：消失/保留/新增
python3 "$SKILL_DIR/scripts/latex.py" rollback   # 恢复上一快照
python3 "$SKILL_DIR/scripts/latex.py" cites      # 句级引用审计：键 + 句子上下文 + .bib 命中
python3 "$SKILL_DIR/scripts/latex.py" check      # 必填项 + lint + 编译汇总 + 渲染页面预览
python3 "$SKILL_DIR/scripts/latex.py" preview    # 单独重渲染 PDF 页面并记录目检状态
python3 "$SKILL_DIR/scripts/latex.py" finalize   # src/ + BUILD.md + 日志 + result.json（契约/证据校验）
python3 "$SKILL_DIR/scripts/latex.py" selftest   # 负例
```

## 限制与失败处理

- 无 TeX 编译器：诚实标 `unverified`，不把未验证源码当成品。
- 缺宏包/字体：分类 + 修复提示；装不了标 `pending_human`。
- 模板 .cls 缺失：退回 `article` 并在 BUILD.md 说明。
- 同一个根因最多 3 轮手工修复；3 轮无进展即停止，把诊断、已试策略与所需证据写入 `pending_human`/`uncertainty`。
- `.cls/.sty/.bst` 被改动会记录 `template_files_edited` 并要求人工确认理由；不允许为压编译错误删改官方模板。
- `cites` 只证明键存在；引用是否支持该句仍需逐句人工核对（键+句子上下文已索引好）。
- `preview` 渲染页面不代表已目检：`visual_check.inspected` 保持 false 直到回填 findings。
- `SOURCE_DATE_EPOCH` 只去除时间戳，不等于已证明字节可复现；同源码树连续构建的 `byte_identical` 是弱证据，跨环境复现需重建后比对哈希。
- `status` 由「契约必填字段是否非空 + 编译/lint + 源码/PDF 新鲜度」共同决定；空字段写入 `missing_information` 并降级 `partial`，不静默丢弃。自动播种的 `noted` 台账只提示，不单独降级；Agent 明确 `pending_human` 或 `done` 但缺真实 evidence 仍不会得到 ok。
- 模板必填项（关键词/摘要等）仅当 `case.json`（`optional_fields` 等）或 `task.md` **显式声明不要求**时豁免（记入 `verification.waived_required_fields`）；无声明则契约仍要求，如实失败（如 arXiv v1 无关键词 → `missing_required=keywords`、status=partial），不推测豁免。
- 每次新 build 先撤销上一轮输出 PDF；失败、无引擎或编译后源码变化均不会留下可冒充当前源码的旧预览。

## 示例

- `examples/example_project/` 可编译示例工程（main.tex + refs.bib）。
- `examples/example_result.json` 示意输出（非正式案例结果）。
- `tests/bad_projects/` 坏工程自评集 + `tests/run_bad_projects.py`（`selftest --bad-projects` 跑 5 个故意缺陷工程，断言根因定位与修复）。
- `docs/usage-gain.md` 「无 skill 基线 vs 本包」实测对照（真实案例 + 坏工程集）。
- `BENCHMARK.md` 自建缺陷回归与消融记录（非官方案例、非平台得分）
- `CHECKLIST.md` 交付前逐项检查清单。
- `RUBRIC.md` 按公开五维组织的自评与证据索引。
- `CHANGELOG.md` 版本与行为变更记录。
- `LICENSE` MIT 许可证。

## 回归测试（开发期，不进提交包）

开发回归位于候选包外，可用 `LATEX_SCRIPT=<本包>/scripts/latex.py python3 work/writing13/round4/tests/run_regression.py` 运行 15 条自建用例（环境错配、双独立根因、自定义宏/缺子文件/缺宏包、多文件模板、BibTeX 收敛、引擎字体、旧 PDF、fact guard、自定义契约、全工程 lint、编译后源码变化、scaffold 保真、级联假设驳回、非标准案例文件名、模板与二进制改动记录）。测试材料与结果不进入 Skill 包，不冒充正式案例；汇总只统计本轮用例，子命令非零直接失败，不复用旧 verdict。
