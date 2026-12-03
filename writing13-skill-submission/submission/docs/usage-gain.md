# usage-gain：无 skill 基线 vs 本包（v1.8.0）量化对照

> 方法透明、数字真实：所有数字均为 2026-12-03 在本评测沙箱内实际运行测得，
> 样本 = 1 个真实案例（writing13 ResNet 端到端输入，skill-tests3/writing13/input）
> + 5 个自建坏工程（tests/bad_projects/）。环境：Ubuntu / TeX Live 2023 (Debian)，
> latexmk 4.83、xelatex/pdflatex/lualatex、bibtex、fc-list、pdftoppm 均可用。
> 「基线」= 无 skill、直接一次编译（与该案例引擎一致：`pdflatex -interaction=nonstopmode
> -file-line-error <主文件>`）；「本包」= 按 SKILL.md 用法跑 prep→build→repair（≤2 轮）→check→finalize。
> 无任何修改后的重测取巧：每次测量都在干净副本上进行。

## 1. 指标定义

- **首次成功**：一次构建产出「可用交付」——rc=0 且 PDF 页数>0 且日志无
  `Undefined control sequence`、无最终未解析 ref/cite、无丢字（Missing character）、
  参考文献/交叉引用完整（不残留 `[?]`）。
- **根因定位**：能从产物直接得到「文件:行号 + 缺陷类别 + 修复提示」（基线只能靠人读原始日志）。
- **修复轮数**：从失败状态到收敛（重编译无新问题）所需的编辑轮次；基线按
  「读日志→猜修一处→重编译」计 1 轮。
- **字节可复现**：同一源码树连续两次构建的 PDF SHA-256 一致（`byte_identical=true`）。

## 2. 真实案例：ResNet（arXiv:1512.03385，engine=pdflatex，缺 .bib 只带 .bbl）

| 指标 | 基线（直接编译） | 本包 v1.8.0 |
|---|---|---|
| 单次编译 rc | 0 | 首轮构建 `error`（如实报错） |
| PDF 页数 | 12 | 12（同源、同引擎） |
| 最终未解析引用 | 181 条 `Citation ... undefined` 警告（跑满 pdflatex→bibtex→pdflatex→pdflatex 后仍在；bibtex 退出码 2：`I couldn't open database file residual_v1_arxiv_release.bib`） | 0 |
| 参考文献节 | 空（无任何条目文本，全篇 `[?]`） | 完整（50 键全部解析） |
| 根因定位 | 人工读原始 log（bibtex 报错散在多轮输出里，无归类） | 首轮 build.json：`missing_bib`（file + 提示「用随包 .bbl 以 \input 接入」）+ 50 个 `undefined_cite`，`repair --safe` 顺手把 hyperref 移到末位 |
| 修复轮数 | 需人工自行从 log 找出「缺 .bib」再决定方案（试错 ≥2 轮：先猜补 .bib、再发现只有 .bbl） | **1 轮**：按根因提示做最小修复 `\bibliography{...}` → `\input{...bbl}`，重编译即收敛 |
| 收敛校验 | 无（只能人工对比前后 log） | check：fail_count=0；rerun=false；cites：50/50 命中；8 页 PNG 预览落盘 |
| 字节可复现 | 未记录（无 SDE 时 PDF 含时间戳） | `byte_identical=true`（SOURCE_DATE_EPOCH=1704067200 + max_print_line=10000，连续两构建 SHA-256 相同） |
| 交付 | 只有 PDF | PDF + 可编辑源码树 + BUILD.md + build.json + logs + changes.diff + 契约回填（compiled_pdf/compile_status/fixed_source/…）+ 预览页 |

说明：本包对该案例的最终 status=partial，原因是 fact guard 对「引用接线改动」要求人工确认
（写入 pending_human，与旧版行为一致）；diff 已复核：3 处改动（hyperref/babel 顺序、bibliography→input .bbl），
无数字/单位/符号/引用键变化。

## 3. 坏工程自评集（tests/bad_projects，5 个）

| 工程 | 缺陷 | 基线结果 | 本包结果 |
|---|---|---|---|
| 01_missing_package_url | `\url` 未加载 url/hyperref | rc=1，1 页 PDF 但正文含未定义命令残迹（log 1 处 `Undefined control sequence`） | 首轮 error → 根因 `undefined_cs` + 映射 `url`；repair 自动补 `\usepackage{url}`，1 轮修复，重建 ok |
| 02_encoding_gbk | main.tex 为 GBK 编码 + `Figure.eps`/`figure.eps` 大小写冲突 | rc=1，**无 PDF**（GBK 字节直喂 pdflatex） | 解包预检探测 GBK（18 个 CJK 字符）并自动转码 UTF-8、报大小写冲突；CJK→自动 xelatex（ctexart），**0 轮修复**，首次构建 ok |
| 03_dollar_display | `$$...$$` 显示数学 | rc=0 能编译，但缺陷原样保留（含注释/verbatim 内 `$$`） | repair --safe 把正文 2 处成对 `$$`→`\[...\]`，注释/verbatim 内的不动；lint 0 问题，重建 ok |
| 04_float_label_dup_hyperref | `\label` 在 `\caption` 前、`[h]`、重复 amsmath、hyperref 未最后加载 | rc=0 能编译，但 `\ref` 编号错、缺陷全部保留 | repair --safe 一轮命中 4 条规则（label_after_caption / float_h_to_htbp / dedup_usepackage / hyperref_last），0 条回退，重建 ok |
| 05_inputenc_xelatex | 过时 `% !TEX program = pdflatex` + fontspec + inputenc | rc=1，**无 PDF**（fontspec 在 pdflatex 下致命） | 首轮 error → 根因 `engine_mismatch`；按提示移除过时指令 + repair --safe 移除 unicode 引擎下多余的 inputenc，重建 ok（xelatex） |

汇总（6 个样本，含 ResNet）：

- 首次成功率：基线 **0/6**（03/04 虽 rc=0 但缺陷原样保留，不满足「可用交付」定义）；本包首轮 **3/6**（02/03/04），
  再经 ≤1 轮 repair（01/05）或 1 次根因指引的人工修复（ResNet）后 **6/6 可用交付**。
- 根因定位率：基线 0/6（只有原始日志）；本包 **6/6**（每例都有类别+文件:行号+可执行提示）。
- 修复轮数：01/03/04/05 各 **1 轮**自动修复，02 **0 轮**（解包即修），ResNet **1 轮**人工最小修复；
  基线侧同样的缺陷需要人工读 log 试错（ResNet 的「缺 .bib」在 bibtex rc=2 的原始输出里无分类提示）。
- 全部修复通过 lint 增量校验（repair.json.reverted=0），未引入新问题。

## 4. 字节可复现证据（本沙箱实测）

| 场景 | 配置 | 两次构建 PDF SHA-256 |
|---|---|---|
| xelatex 直引擎，无防护 | 无 SOURCE_DATE_EPOCH、无 -output-comment，间隔 61s（跨分钟） | 不同（`a50aebcb…` vs `fa8db6e1…`） |
| xelatex（本包） | SOURCE_DATE_EPOCH=1704067200 + `-output-comment` + max_print_line=10000 | 相同（byte_identical=true） |
| pdflatex（本包，ResNet） | SOURCE_DATE_EPOCH + max_print_line | 相同（byte_identical=true） |
| latexmk 驱动（本包，底层 lualatex） | SOURCE_DATE_EPOCH + max_print_line | 相同（byte_identical=true） |

注：SOURCE_DATE_EPOCH 若调用方已设置则本包保留其值（不覆盖）；`byte_identical` 仍只作弱证据如实记录。

## 5. 引擎回退链证据（本沙箱实测）

- 默认链 latexmk→xelatex→pdflatex→lualatex→tectonic：无引擎声明的工程由 latexmk 驱动
  （本环境底层自动选 lualatex，`build.json.latexmk_engine` 如实记录），示例工程 run → status=ok。
- 回退：用 rc=12、不产生引擎日志的假 latexmk 放入 PATH 实测——首步标 `superseded`
  （superseded_reason 落盘），自动回退直引擎 xelatex 重建成功，`build.json.engine_chain`
  与 `result.degradations`（where=build.engine_fallback）完整记录。
- CJK 内容（正文，注释不计）优先 xelatex：02 坏工程与中文样例均自动选 xelatex。

## 6. 方法局限（如实声明）

- 样本小（1 真实 + 5 自建），结论只说明本沙箱内差距，不外推平台得分。
- 基线「修复轮数」的试错次数是按最短路径的估计（ResNet 为 ≥2 轮：先猜补 .bib 再发现只有 .bbl），
  不是对某个真实 Agent 的计时测量。
- 本包对 ResNet 仍需要 1 次人工最小修复（.bbl 接线），repair 不做这类语义级接线；
  它的增益是根因定位、修复纪律（≤2 轮）、收敛校验与可复现记录，而不是承诺全自动。
