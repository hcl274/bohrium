---
name: paper-to-nanopublication
description: 把科研论文关键结论拆成可独立判断真假的原子断言（subject/predicate/object/conditions），逐条绑定逐字 quote+页码证据与来源元数据，输出三段式可机器读取结构（assertions/provenance/publication）。触发词：Nanopublication、断言、知识单元、证据绑定、来源元数据、nanopub、assertion。
version: 1.1.6-lite
license: MIT
---

# Nanopublication Skill（Lite）：断言拆解 + 证据绑定 + 来源追溯

**交付优先**：唯一目标是跑完 4 步工作流、产出完整 nanopub（assertions.json / provenance.json / publication.json / result.json 四件套）。**先一次性写完完整断言集，再跑脚本**；脚本（extract / check / finalize）只做提取、校验与组装，不代写断言内容。预算（64 次模型请求 / 900 秒）紧张时，优先保证三个固定案例的断言完整：每条断言与证据逐条配对、quote 逐字、locator 可回原文，其余花样一律舍弃。status 只能取 ok/partial/failed 且由字段实际值算出；元数据拿不到写 null，绝不编造。

## 工作流（4 步）

1. 读契约与材料：读 /input/case.json + task.md，逐条抠出 output_contract 的 required_outputs 与字段名、case_id；定位材料文件（PDF/TXT/MD/DOCX/HTML/内嵌正文）。字段必填项以 resources/result_schema.json、schema.json（断言：id/subject/predicate/object/evidence_ids/locator；证据：id/quote/locator）、predicates.json（受控谓词）为准。
2. 提取并直接写出完整断言集：`python3 /skills/weekly-skill/scripts/nanopub.py extract`（切段 segments.json + 元数据 + 早期 result.json）。随后按「断言四态」一次性把完整断言集写入 work/assertions.json（推荐一步写全）；分批写 work/part_*.json 亦可（无 assertions.json 时 check 自动合并 part_*）：
   - **拆得细**：一条断言一个可判真假的主张，复合句拆开，条件/限定写进 conditions。
   - **对得上**：每条断言绑定最小充分证据，quote 逐字来自原文（仅容去换行/连字符，不改写不拼接），优先单行 quote 避开双栏跨栏缝。
   - **追得回**：断言-证据-论文-作者-年份链路完整，locator 带 page/paragraph。
   - **读得懂**：字段符合 schema，predicate 用受控词表，id 唯一，evidence_ids 可解析到证据。
   task.md 每个重点结论至少一条断言，总数 ≥5。结构：
   ```json
   {"assertions":[{"id":"np-0001","subject":"方法M","predicate":"proposes","object":"…","conditions":"在数据集D上","confidence":"high","confidence_basis":"direct_evidence","evidence_ids":["ev-0001"],"locator":{"page":1,"paragraph":2,"section":"…"}}],
    "evidence":[{"id":"ev-0001","quote":"…逐字…","locator":{"page":1,"paragraph":2},"type":"direct"}]}
   ```
3. 跑一次 check 校验：`python3 /skills/weekly-skill/scripts/nanopub.py check`（产出 verification.json 的 issues[]：必填字段非空、id 唯一、谓词受控、quote 逐字在正文、page 在范围内、quote 长度 8–400、indirect_inference 不得标 high）。只修 fail 项后重跑（预算内 ≤1 次），warning 不改；断言不足 5 条先补足再 check。
4. 收尾：`python3 /skills/weekly-skill/scripts/nanopub.py finalize`（合并 part_*、组装三段式、回填 result.json 的 output_contract/case_id/missing_information 并重算校验与覆盖率）。ok＝断言≥5 且 fail=0 且覆盖率全满且 missing_information 空；至少 1 条断言否则 partial；0 条 failed。即使漏跑 check，finalize 也给出诚实状态。

细规则备查：resources/assertion_rules.md、confidence_rubric.md、dedup_rules.md；示意输出：examples/example_result.json。
