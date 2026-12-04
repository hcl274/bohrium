"""Resolve common author–year citations to the existing numbered bibliography."""

import re
import unicodedata

__version__ = "1.0"

_AUTHOR = r"[^\W\d_][\w’'\-]*"
_NAMES = rf"{_AUTHOR}(?:\s+(?:et al\.|等)|\s*(?:&|and|和)\s*{_AUTHOR})?"
_YEAR = r"(?:19|20)\d{2}[a-z]?"
_PARENT = re.compile(rf"^\s*({_NAMES})\s*[,，]\s*({_YEAR})(?:\s*,\s*(?:pp?\.\s*)?\d+(?:[–-]\d+)?)?\s*$", re.I)
_NARRATIVE = re.compile(rf"(?<!\w)({_NAMES})\s*[(（]\s*({_YEAR})\s*[)）]", re.I)
_GROUP = re.compile(r"[(（]([^()（）\n]+)[)）]")


def _normalized_name(value):
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _first_surname(authors):
    first = str(authors).strip()
    if "," in first:
        return _normalized_name(first.split(",", 1)[0])
    return _normalized_name(first.split()[-1]) if first.split() else ""


def resolve_author_year(text, sources):
    """Return source numbers, unresolved labels and text with parsed labels removed."""
    lookup = {}
    for source in sources:
        authors = re.split(r"\s+and\s+|;|\s+&\s+", str(source.get("authors", "")), flags=re.I)
        surnames = [_first_surname(author) for author in authors]
        key = (surnames[0], str(source.get("year", "")).strip().lower())
        lookup.setdefault(key, []).append((source["number"], surnames))
    numbers, unresolved = set(), set()

    def resolve(author, year):
        surname = re.split(r"\s+(?:et al\.|and)\b|\s*&\s*|\s*等(?:人)?$|\s*和\s*", author,
                           maxsplit=1, flags=re.I)[0]
        surname = re.sub(r"\s+et al\.$", "", surname, flags=re.I)
        candidates = lookup.get((_normalized_name(surname), year.lower()), [])
        pair = re.split(r"\s*(?:&|\band\b|和)\s*", author, maxsplit=1, flags=re.I)
        if len(pair) == 2:
            candidates = [entry for entry in candidates
                          if len(entry[1]) >= 2 and entry[1][1] == _normalized_name(pair[1])]
        if len(candidates) == 1:
            numbers.add(candidates[0][0])
        else:
            unresolved.add(f"{author}, {year}")

    def parent(group):
        parts = re.split(r"[;；]", group[1])
        entries = [_PARENT.fullmatch(part) for part in parts]
        if not all(entries):
            return group[0]
        for entry in entries:
            resolve(entry[1], entry[2])
        return ""

    def narrative(match):
        resolve(match[1], match[2])
        return ""

    cleaned = _NARRATIVE.sub(narrative, _GROUP.sub(parent, text))
    return numbers, unresolved, cleaned
