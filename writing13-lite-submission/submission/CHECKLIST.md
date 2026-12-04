# 交付前检查清单

用于每个固定案例；逐项勾选后再 `finalize`。不能用“PDF 存在”代替内容与契约检查。下文命令中的 `SKILL_DIR` 默认指 `/skills/weekly-skill`。

## 1. 输入与事实

- [ ] 已读取 `/input/case.json`、`task.md` 和实际材料；未按文件名/领域标签臆测内容。
- [ ] `case_id` 保留原值与类型（int 仍为 int，str 不转数字）。
- [ ] 稿件、模板、`.bib`、已有 `.tex`/图片均被识别；`task.md`/`case.json` 未混入正文。
- [ ] 公式符号、上下标、单位、表格数值、引用键与输入材料逐项核对。
- [ ] 任何数字/单位/符号/引用/公式编号变化均有 `changes.diff` 或 `change_log.json` 记录；不能判断等价的已标 `pending_human`。
- [ ] 材料缺失、冲突、无法判断的内容已写入 `uncertainty`/`pending_human`，没有补造数据。

## 2. 编译与结构

- [ ] `python3 "$SKILL_DIR/scripts/latex.py" doctor` 已确认引擎与文献工具；无引擎时结果标 `unverified`，不谎报成功。
- [ ] 主文件是真正含 `\documentclass` + `\begin{document}` 的根文件；章节片段不会被单独当作主文件。
- [ ] 子目录主文件、`\input/\include`、`.bib`、`.sty/.cls`、图片路径在隔离构建目录中可解析。
- [ ] 引擎/文献链已收敛：最终 pass 无 undefined ref/cite、无 rerun 要求、无重复 label。
- [ ] 编译失败时已定位到 `file:line` + 根因；没有用空壳命令、删除公式/表格、全局替换 `&` 等方式压错。
- [ ] 编译后又改源码时已重新 build；旧 PDF 不得作为当前源码预览。

## 3. 内容与模板

- [ ] 标题、作者、单位、摘要、关键词、参考文献按模板/题面要求填写，非空占位符不算完成。
- [ ] 表格使用三线表/可换行列宽；宽表没有靠整体缩放掩盖溢出。
- [ ] 图表有标题/位置约束；公式编号与正文叙述一致。
- [ ] 引用键与 `.bib` 条目对应；参考文献样式符合提供的 `.bst`/模板。
- [ ] `cites` 已跑：每个 `\cite` 键所在句子与该条目标题/摘要逐条核对；不支持的已移除/改写，无法判断已标 `needs_human_check`。
- [ ] `.cls/.sty/.bst` 如被修改，理由已写入 changes/uncertainty（禁止为压编译错误删改模板）。
- [ ] `preview` 已渲染页面并完成目检：公式/表格/引用/版式与模板要求一致；目检发现已修复并重 build；未目检时 `visual_check.inspected=false` 如实保留。
- [ ] 交付源码是可继续编辑的 `src/` 树，不是只有 PDF、截图或一段片段。

## 4. 结果与证据

- [ ] `result.json` 含 `case_id`、`status`、`summary`、`artifacts`、`primary_result`、`evidence`、`sources`、`coverage`、`verification`、`uncertainty`、`pending_human`、`errors`、`degradations`、`changes`、`runtime`、`output_contract`、`missing_information`。
- [ ] `output_contract` 的每个字段已按实际值回填；未知字段写入 `missing_information`，没有硬编码猜测。
- [ ] `compiled_pdf`（或契约别名）指向真实文件；`fixed_source` 的 `main_tex/source_dir/diff/change_log` 均可解析。
- [ ] `evidence[]` 指向真实 `changes.diff`、`src/*`、`build.json`、`verification.json`；`sources[]` 有输入路径和 SHA-256。
- [ ] `BUILD.md`、`build.json`、`logs/build.log`、`logs/main.log`、`preview/*.png` 已随输出打包，审阅者不依赖 `/app/work`。
- [ ] `result.json` 含 `visual_check`（渲染/目检如实）与 `citation_audit`（键 + 未解析键）。
- [ ] `status` 与证据一致：编译失败不得写 ok；未验证不得写成功；明确 `pending_human` 不静默通过。

## 5. 资源与可复现性

- [ ] Skill 包 ≤50 个 UTF-8 文件、单文件 ≤500KB、总计 ≤2MB、无 symlink、无 `__pycache__`/`.pyc`。
- [ ] `SKILL.md` frontmatter 的 `name`/`description` 可解析，版本与 `CHANGELOG.md` 一致。
- [ ] 记录 TeX 发行版、文档类/宏包版本、字体、命令序列、构建轮次与源码/PDF 哈希。
- [ ] 不声称字节级可复现；`SOURCE_DATE_EPOCH` 只代表去时间戳来源，跨环境重建需另做哈希比较。
- [ ] 自建回归仅作为开发证据，未冒充平台固定案例或官方得分。

## 6. 快速命令

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
python3 "$SKILL_DIR/scripts/latex.py" doctor
python3 "$SKILL_DIR/scripts/latex.py" run
python3 "$SKILL_DIR/scripts/latex.py" selftest
```

出现失败时：

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
python3 "$SKILL_DIR/scripts/latex.py" repair
python3 "$SKILL_DIR/scripts/latex.py" build
python3 "$SKILL_DIR/scripts/latex.py" verify
python3 "$SKILL_DIR/scripts/latex.py" cites
python3 "$SKILL_DIR/scripts/latex.py" check
python3 "$SKILL_DIR/scripts/latex.py" finalize
```

同一根因 3 轮手工修复无进展时：停止修改，把诊断、已试策略与所需证据写入 `pending_human`/`uncertainty`；顽固级联在一次性副本二分隔离（`\iffalse`→MRE→宏包剔除），隔离修改不进交付。
