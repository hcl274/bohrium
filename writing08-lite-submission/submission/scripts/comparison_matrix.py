"""Audit the evidence behind a cross-study comparison."""

from collections import defaultdict

__version__ = "1.0"


def audit_matrix(document, source_documents, quote_locations, normalize):
    """Check each row against the study it names, keeping unknowns explicit."""
    rows = document.get("rows", []) if isinstance(document, dict) else None
    if not isinstance(rows, list):
        return {"rows": [], "comparisons": [], "issues": ["comparison_rows_invalid"]}
    audited, groups, issues, seen = [], defaultdict(list), [], set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            issues.append(f"comparison_row_invalid={index}")
            continue
        fields = {}
        for key in ("id", "dimension", "finding", "evaluation_scope", "limitation", "quote", "limitation_quote"):
            fields[key] = str(row.get(key) or "").strip()
        row_id = fields["id"]
        number = row.get("source_number")
        if (not row_id or row_id in seen or not fields["dimension"] or not fields["finding"]
                or type(number) is not int or str(number) not in source_documents):
            issues.append(f"comparison_row_invalid={index}")
            continue
        seen.add(row_id)
        docs = source_documents[str(number)]
        quote = normalize(fields["quote"])
        locators = quote_locations(docs, quote) if quote else []
        limit_quote = normalize(fields["limitation_quote"])
        limit_locators = quote_locations(docs, limit_quote) if limit_quote else []
        if not locators:
            issues.append(f"comparison_evidence_unlocated={row_id}")
        if fields["limitation"] and not limit_locators:
            issues.append(f"comparison_limitation_unlocated={row_id}")
        audited.append({**fields, "source_number": number, "locators": locators,
                        "limitation_locators": limit_locators})
        if locators:
            groups[fields["dimension"].casefold()].append(audited[-1])
    comparisons = []
    for group in groups.values():
        if len({row["source_number"] for row in group}) >= 2:
            comparisons.append({"dimension": group[0]["dimension"], "row_ids": [row["id"] for row in group]})
    return {"rows": audited, "comparisons": comparisons, "issues": issues}


def audit_gap_basis(link, matrix, cited_numbers):
    """A declared cross-study gap must link to located limitations it cites."""
    ids = link.get("basis_ids")
    if ids is None:
        return [], []
    if (not isinstance(ids, list) or not ids or any(not isinstance(item, str) for item in ids)
            or len(set(ids)) != len(ids)):
        return [], ["invalid_basis_ids"]
    rows = {row["id"]: row for row in matrix["rows"]}
    if any(item not in rows for item in ids):
        return [], ["unknown_basis_id"]
    selected = [rows[item] for item in ids]
    issues = []
    if any(not row["limitation"] or not row["limitation_locators"] or not row["locators"] for row in selected):
        issues.append("unlocated_limitation")
    numbers = {row["source_number"] for row in selected}
    if numbers != cited_numbers:
        issues.append("basis_citations_mismatch")
    if len(numbers) < 2 or len({row["dimension"].casefold() for row in selected}) != 1:
        issues.append("basis_requires_shared_dimension_and_two_sources")
    return selected, issues
