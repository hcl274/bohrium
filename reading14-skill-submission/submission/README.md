# paper-to-nanopublication

把科研论文关键结论拆成**可独立判断真假、逐条绑定证据、来源可追溯、可机器读取**的 Nanopublication 结构（三段式：assertions / provenance / publication）。

## 解决什么问题

基础 Agent 做断言抽取的六个失败模式，本 Skill 用结构 + 校验脚本固定：

1. 整段话塞进一个"断言"字段 → 用断言粒度规则强制拆开。
2. 证据片段跨段/错位、只给段落号 → 用逐字 quote + 页码 locator 校验。
3. 关系类型自由填写 → 用受控谓词词表（`predicates.json`）约束。
4. 主体混淆（他人结论当本文结论）→ subject 与 provenance.authors 分离。
5. 来源元数据缺失/编造 → 拿不到写 null，绝不编造年份/版本。
6. 结构文件不合法 → 负例夹具 + 逐条校验脚本捕获。

## 方法

三段式 schema + 受控谓词 + 断言规则 + 置信度 rubric + 去重/合并规则 + 负例夹具 + 20 条 demo 断言 + 逐段验收脚本。单脚本多子命令（`extract / schema / check / selftest / demo / finalize`）。

## 依赖

纯 Python 标准库即可运行；PDF 解析按优先级使用 PyMuPDF（`pymupdf`/`fitz`）→ `pdftotext -layout`。TXT/DOCX/HTML 或内嵌正文无需第三方依赖。

## 输入 / 输出

- 输入：`/input/`（`case.json`、`task.md`、PDF/TXT/DOCX/HTML 或内嵌正文）
- 输出：`/app/output/`
  - `assertions.json` 断言 + 证据
  - `provenance.json` 来源元数据
  - `publication.json` 标识符 / 版本
  - `result.json` 16 字段结构化结果

## 调用步骤

```bash
python3 scripts/nanopub.py extract     # 解析+切段+抽元数据
python3 scripts/nanopub.py schema      # 看 schema 与谓词词表
# 分批写 work/part_1.json、part_2.json…（assertions + evidence）
python3 scripts/nanopub.py check       # 校验必填/唯一/受控/逐字/页码+段落/置信度自洽
# 只改 issues[] 对应条目
python3 scripts/nanopub.py finalize    # 无条件组装三段式 + result.json
python3 scripts/nanopub.py selftest    # 跑负例夹具 + 20 条 demo 断言逐字回归
python3 scripts/nanopub.py demo        # 用 resources/demo_paper.md + demo_assertions.json 端到端跑一遍
```

## 限制与失败处理

- `quote` 必须逐字（允许去换行与连字符，不改写/翻译/拼接），否则判 `bad_quote`。
- `predicate` 只能在受控词表内，不发明新谓词。
- 元数据拿不到写 `null`，不编造年份/版本。
- 扫描件无文本层：写 degradation 且 `status=failed`，不伪造文字。
- 断言找不到支撑证据：不写该断言，或 conditions 注明"待人工确认"且 confidence=low。

## 示例

见 `examples/example_result.json`（示意输出，仅说明接口，非正式案例结果）。


## v1.1.0 校验改进

终稿会重新校验当前断言与证据。证据引文必须出现在指定页与段落，重复证据 ID 不能用于证明断言。运行时保留原始案例 ID，按实际契约补齐已产出的字段，未能核验的必填字段列入缺失清单。

本地回归使用两段合成文本：先校验通过，再把真实引文移到无关段落。v1.0.0 的终稿保留了旧的零失败记录，v1.1.0 报出证据定位错误及引用它的断言无法核验。原 7 项自检通过。

合成材料用于本地回归。正式案例表现待平台核验。
