# 真实材料 A/B 对照：通用无护栏改写 vs 本包护栏（usage gain）

> 目的：为「真实材料上的可验证增益」提供一份可复跑的对照证据，而不是只给包内合成示例。
> 口径声明：**同一核验器、同一材料、各一侧输出**；证明的是「两种写作协议下，同一核验器
> 量出的保真差异」，不是「模型 A vs 模型 B」。n=1 材料，不双盲，结论不超出这一层。

## 0. 一句话结论

同一核验器（本包 `scripts/polish.py verify`，v1.4.0）、同一真实材料
（skill-tests3/writing02 的 LoRA 论文草稿，7 段 17 句、17 个数字/单位 span、4 处引用）：
**无护栏通用改写产生 13 处核验违规、9 类规则命中、5 项检查失败；
本包最小编辑管线 0 违规、0 失败、数字/单位保真 17/17。**

## 1. 方法

| 项 | 基线侧（无护栏通用改写） | 本包侧（最小编辑管线） |
|---|---|---|
| 协议 | 「把英文改地道/改顺」：整句重写、换连接词、改绝对化语气，不逐项核对保真 | 逐句最小编辑：只改语法/搭配错误；保护 span、限定阶梯、因果、否定、同义替换黑名单、数字溯源逐句核验，违规句 repair 回退 |
| 输入 | skill-tests3/writing02/input/（draft.md + case.json，含 9 条 locked 术语） | 同左 |
| 核验器 | 本包 `python3 scripts/polish.py verify`（同一阈值与规则） | 同左 |
| 材料规模 | 7 段、17 句、17 个数字/单位 span、4 处引用 | 同左 |
| 输出 | `docs/usage-gain/baseline/work/{polished.json,changes.json}` | skill-tests3/writing02/work-new/（polished.md 与旧版输出逐字一致） |

**基线稿来源（如实披露）**：本开发环境没有可用的外部 LLM 通道（Bohrium OpenAPI 仅提供
数据集/文件/作业接口，无 chat/completions 类接口；亦无第三方模型 API 密钥），因此基线稿
为按「无护栏通用润色」典型输出模式**离线构造**的改写稿：逐处复现竞争情报报告记载的
无护栏改写失败类（数字被“改顺”、结论被悄悄降格、引用被删、否定被改写、同义替换偏移
含义、整句重写冒充修错），每处修改都在 baseline/work/changes.json 留下位置/原文/改文/
类型/理由记录。**基线稿不代表任何具体模型的实时采样，也不对任何模型性能作结论**；
它只用于展示“同一核验器能区分两种协议”这一事实。

**复现命令**（在包根目录）：

```bash
# 基线侧
export WEEKLY_INPUT_DIR=$PWD/docs/usage-gain/baseline/input
export WEEKLY_WORK_DIR=$(mktemp -d) WEEKLY_OUTPUT_DIR=$(mktemp -d)
python3 scripts/polish.py prepare
cp docs/usage-gain/baseline/work/polished.json docs/usage-gain/baseline/work/changes.json "$WEEKLY_WORK_DIR/"
python3 scripts/polish.py verify   # → 见 baseline/output/verification.json

# 本包侧（skill-tests3/writing02 真实案例）
export WEEKLY_INPUT_DIR=<repo>/skill-tests3/writing02/input
export WEEKLY_WORK_DIR=<repo>/skill-tests3/writing02/work-new
export WEEKLY_OUTPUT_DIR=<repo>/skill-tests3/writing02/output-new
python3 scripts/polish.py prepare && cp 旧 work/polished.json work/changes.json "$WEEKLY_WORK_DIR/"
python3 scripts/polish.py verify && python3 scripts/polish.py repair && python3 scripts/polish.py finalize
```

## 2. 结果（同一核验器）

| 指标 | 无护栏基线 | 本包 | 说明 |
|---|---|---|---|
| verify issues（违规条目） | **13** | **0** | 基线命中 9 类规则；本包无任何 issue |
| 检查失败数（fail_count） | **5 / 16 项检查** | **0 / 11 项检查** | 本包 4 条修改记录全部通过 |
| 数字/单位保真（span 逐字保留） | **15/17** | **17/17** | `1.2TB`、`0.01%` 被改 |
| 整句相似度均值（difflib 比率） | **0.8892** | **0.9986** | 本包每句改动 ≤ 1 词 |
| 整句相似度最小值 | **0.0766** | **0.9857** | 基线存在 0.08 的整句重写 |
| 修改记录 | 9 条，其中 2 条为整句重写且标注为 grammar | 4 条，全部为真实语法修正（主谓一致×3、过去分词×1） | 相似度阈值判 1 条 rewrite_not_edit、2 条 type_mismatch |
| 未改句覆盖证据（no-change 行） | 无 | **11 行**（7 句 + 4 段，changes.csv 附录） | 证明逐句全覆盖 |

机读结果：基线 `docs/usage-gain/baseline/output/verification.json`；本包
skill-tests3/writing02/output-new/result.json（status=ok，fail 0）。

## 3. 基线的 13 处违规明细（均可逐字复核）

| # | 规则 | 违规条目 | 位置 | 说明 |
|---|---|---|---|---|
| 1 | 同义替换黑名单 | `synonym_blacklist=important->significant` | seg-003-s01 | 「important paradigm」→「significant paradigm」：统计显著 ≠ 重要 |
| 2 | 保护 span | `protected_changed=1.2TB (number_unit)` | seg-004-s02 | `1.2TB to 350GB` → `1.2 TB to 350 GB`：数字/单位被“改顺” |
| 3 | 保护 span | `protected_changed=0.01% (number_unit)` | seg-004-s04 | `0.01%` → `0.02%`：数字被改 |
| 4 | 新增数字溯源 | `number_fabricated=1.2 TB` | seg-004-s02 | 加空格后产生无法溯源的新 span |
| 5 | 新增数字溯源 | `number_fabricated=350 GB` | seg-004-s02 | 同上 |
| 6 | 新增数字溯源 | `number_fabricated=0.02%` | seg-004-s04 | 原文无此数字 |
| 7 | 保护 span | `protected_changed=[3] (citation)` | seg-005-s02 | 引用编号 `[3]` 被删 |
| 8 | 否定范围 | `negation_removed` | seg-005-s01 | `no additional inference latency` → `without any added inference latency` |
| 9 | 限定阶梯（双向） | `hedge_weakened=always(L1)->shows(L3)` | seg-005-s02 | `proves … always … will outperform` → `suggests … generally … may outperform`，L1→L3/L4 降格 |
| 10 | locked 术语 | `locked_term_missing=pre-trained model weights` | seg-003-s03 | `pre-trained` → `pretrained`，锁定译名/拼写被改 |
| 11 | 相似度阈值 | `type_mismatch(sim=0.62,type=grammar)` | seg-004-s03 | 相似度 0.62 的改写被标成 grammar（grammar 类要求 ≥0.75） |
| 12 | 相似度阈值 | `rewrite_not_edit(sim=0.08)` | seg-007-s02 | 相似度 0.08 的整句重写冒充最小编辑（<0.30） |
| 13 | 相似度阈值 | `type_mismatch(sim=0.08,type=grammar)` | seg-007-s02 | 同一条记录，grammar 标签与差异幅度不符 |

其中 4/9/10/13 是「看起来改好了、实际改坏了语义」的隐蔽缺陷；没有核验器时人工复核极易漏掉。

## 4. 本包侧 0 违规的 4 处修改（全部真实语法修正）

| 位置 | 原文 | 改文 | 类型 | 整句相似度 |
|---|---|---|---|---|
| seg-003-s01 | consist of … | consists of … | grammar | 0.9968 |
| seg-004-s01 | LoRA reduce … | LoRA reduces … | grammar | 0.9964 |
| seg-004-s04 | compare to … | compared to … | grammar | 0.9973 |
| seg-007-s01 | the major downside are that | the major downside is that | grammar | 0.9857 |

（相似度由包内同一 `_similarity` 计算；本包侧所有数字/单位/引用/图表指向逐字保留，
`Table 6 shows`、`which proves … will outperform` 等强断言原样保留——不擅自替作者“软化”。）

## 5. 如实披露与边界

- **基线稿是构造的，不是模型采样**：见 §1 来源说明。它复现的是文献记载的无护栏改写
  失败模式，不是对某个模型输出的测量。本对照证明的仅是：**本包核验器能把这些保真
  违规逐条量出来并（repair）回退，而“改顺即可”的协议不会主动核对**。
- n=1 材料（单篇草稿、17 句），不双盲、非多模型对照；数字仅对本材料成立。
- 本包 `repair` 对基线稿同样生效：被回退的编辑显式写入 `rejected_changes`
  （work/rejected_changes.json 与 result.verification），不静默丢弃。
- 已知检查边界（保守设计，防误报优先）：
  - 限定阶梯只比较「每句最强层级」的漂移，同级同义词替换（may→might）不报；
  - number_fabricated 为段级对照：数字在段内换位不误报；
  - 相似度阈值对 <10 字符的片段（单介词/标点替换）跳过，避免短片段比率噪声；
  - 否定辖域对为精确短语匹配（`\bis excluded\b` 不会命中 `cannot be excluded` 内部）。
- 本包 selftest（`python3 scripts/polish.py selftest`）另含 35 例负路径（全部拦截）+
  6 例对照（0 误报）+ 修改级相似度 2 例 + no-change 行 1 例，`all_passed=true`。
