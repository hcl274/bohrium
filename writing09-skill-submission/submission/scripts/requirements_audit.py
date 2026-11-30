"""Audit specific, recognized reproducibility requirements against final prose."""

import re


_RULES = {
    "repetition": (
        r"\brepetitions?\b|\brepeat(?:s|ed| count)?\b|\b(?:number of |independent )?runs\b|重复(?:实验)?(?:次数|运行)|实验次数|\b(?:num_repeats|repetition_count|num_runs)\b",
        {"repetition", "repetitions", "repeat", "repeats", "num_repeats", "n_repeats",
         "num_runs", "n_runs", "trials", "num_trials", "repetition_count"},
    ),
    "training_seed": (
        r"\b(?:training |random )?seeds?\b|随机种子|训练种子",
        {"seed", "random_seed", "random_state", "training_seed", "randomseed"},
    ),
    "split_seed": (
        r"\b(?:data[ _])?split(?:ting)?[ _](?:random[ _])?seed\b|(?:数据)?划分(?:随机)?种子",
        {"split_seed", "data_split_seed", "split_random_seed"},
    ),
    "dataset_version": (
        r"\bdataset[ _]version\b|\bversion of the dataset\b|数据集版本",
        {"dataset_version", "data_version", "corpus_version"},
    ),
    "execution_command": (
        r"\b(?:run(?:ning)?|execution|reproduction|shell) commands?\b|运行命令|复现命令|执行命令",
        {"command", "run_command", "execution_command", "reproduction_command"},
    ),
    "environment": (
        r"\b(?:runtime|execution|software) environment\b|\b(?:software|dependency) versions?\b|运行环境|软件版本|依赖版本",
        {"runtime_environment", "environment", "software_version", "dependency_version"},
    ),
}
_PATTERNS = {key: re.compile(pattern, re.I) for key, (pattern, _) in _RULES.items()}
_EXPLICIT = re.compile(
    r"(?:^\s*(?:[-*]\s*|\d+[.)]\s*)?(?:please\s+)?(?:write|describe|specify|include|report|state|document|record|list|provide)\b|\b(?:must|required|requirements?)\b)"
    r"|要求|必须|请|应|说明|报告|写明|写清|列出|提供|记录|明确|交代|保留",
    re.I,
)
_CAUTION = re.compile(r"\b(?:do not|don't|never)\s+(?:invent|fabricate|assume|guess)\b|\bnot required\b|不得(?:编造|补造)|不要(?:编造|补造)|无需|不要求", re.I)
_GAP = re.compile(
    r"\b(?:not\s+(?:reported|provided|specified|available|known)|unknown|unreported|missing|needs confirmation)\b"
    r"|未报告|未提供|未知|缺失|待(?:作者)?确认|待补",
    re.I,
)


def _canonical(value):
    return re.sub(r"[\s.-]+", "_", str(value).lower())


def _matches_field(key, text):
    if key == "training_seed":
        text = _PATTERNS["split_seed"].sub("", text)
    return bool(_PATTERNS[key].search(text))


def _source_facts(key, facts):
    keys = _RULES[key][1]
    selected = []
    for fact in facts:
        field = _canonical(fact.get("key", ""))
        kind = _canonical(fact.get("kind", ""))
        path = _canonical(fact.get("path", ""))
        value = fact.get("value")
        if value is None or value == "" or _GAP.search(str(value)):
            continue
        matches = field in keys
        if key == "training_seed" and ("split" in path or kind == "split"):
            matches = False
        elif key == "split_seed":
            matches |= field in _RULES["training_seed"][1] and ("split" in path or kind == "split")
        elif key == "dataset_version":
            matches |= field == "version" and (
                kind in ("data", "dataset") or path.startswith(("dataset_", "data_", "corpus_"))
            )
        elif key == "execution_command":
            matches |= kind == "command"
        elif key == "environment":
            matches |= kind in ("software", "environment")
        if matches:
            selected.append({
                "fact_id": fact.get("id"),
                "file": fact.get("file"),
                "line": fact.get("line"),
                "scope": fact.get("scope"),
                "value": value,
                "quote": fact.get("quote", ""),
            })
    return selected


def reproducibility_checklist(facts):
    """List observed reproducibility facts with source locators."""
    return [
        {"key": key, **source}
        for key in _RULES
        for source in _source_facts(key, facts)
    ]


def _contains_value(key, text, value):
    literal = " ".join(str(value).split())
    if not literal:
        return False
    text = " ".join(text.split())
    if key == "repetition":
        term = _PATTERNS[key].pattern
        number = r"(?<![A-Za-z0-9_.+-])" + re.escape(literal) + r"(?![A-Za-z0-9_]|\.\d)"
        connector = r"\s*(?:(?:was|were|is|totaled|of|为|共)\s*)?[:=：]?\s*"
        return bool(re.search(rf"(?:{term}){connector}{number}|{number}\s*(?:{term})",
                              text, re.I))
    return bool(re.search(r"(?<![\w.+-])" + re.escape(literal) + r"(?![\w]|\.\d)", text, re.I))


def audit_requirements(task_text, draft, facts, *, extraction_issues=()):
    """Audit recognized explicit requests, leaving unrelated requirements to the agent.

    A mention and value only constitute a local coverage check. Multiple
    distinct candidate values need human review for condition and conflict.
    """
    requests = {}
    for line_no, line in enumerate(task_text.splitlines(), 1):
        if _EXPLICIT.search(line) and not _CAUTION.search(line):
            for key in _RULES:
                if _matches_field(key, line):
                    requests.setdefault(key, (line_no, line.strip()))
    rows = []
    for key, (task_line, task_excerpt) in requests.items():
        sources = _source_facts(key, facts)
        mentions = [(number, line) for number, line in enumerate(draft.splitlines(), 1)
                    if not line.lstrip().startswith("#") and _matches_field(key, line)]
        matches = [number for number, line in mentions if not _GAP.search(line) and any(
                       item["file"] and isinstance(item["line"], int) and item["line"] > 0
                       and _contains_value(key, line, item["value"])
                       for item in sources
                   )]
        if sources:
            distinct_values = {_canonical(item["value"]) for item in sources}
            if matches and len(distinct_values) == 1:
                status = "covered"
            elif mentions:
                status = "needs_review"
            else:
                status = "missing_from_draft"
        elif extraction_issues:
            status = "source_unreadable"
        elif any(_GAP.search(line) for _, line in mentions):
            status = "acknowledged_gap"
        else:
            status = "missing_from_sources"
        rows.append({"key": key, "task_line": task_line, "task_excerpt": task_excerpt,
                     "status": status, "draft_lines": [number for number, _ in mentions],
                     "matched_draft_lines": matches, "sources": sources})
    return rows
