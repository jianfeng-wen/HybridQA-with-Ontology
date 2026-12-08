"""Conservative, evidence-preserving structural hypotheses (not final semantics)."""
from decimal import Decimal, InvalidOperation
import re

YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
NUMBER = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
UNIT = re.compile(r"\b(?:thousand|million|billion|percent|USD|EUR|GBP|dollars|euros|pounds)\b|[%$€£]", re.I)


def inspect_value(text):
    raw = text.strip()
    result = {"raw_text": text, "years": YEAR.findall(raw), "unit_mentions": [m.group() for m in UNIT.finditer(raw)]}
    if raw in {"", "-", "–", "—", "N/A", "n/a"}:
        return {**result, "kind": "blank" if not raw else "missing_marker", "numeric_value": None}
    value = raw
    negative = value.startswith("(") and value.endswith(")")
    if negative: value = value[1:-1].strip()
    value = re.sub(r"^[$€£]\s*", "", value)
    value = re.sub(r"\s*%$", "", value).strip()
    if NUMBER.fullmatch(value):
        try:
            number = Decimal(value.replace(",", ""))
            if negative: number = -number
            return {**result, "kind": "numeric", "numeric_value": str(number), "numeric_convention": "surface magnitude; percent not divided by 100"}
        except InvalidOperation: pass
    return {**result, "kind": "text", "numeric_value": None}


def profile(source):
    rows = [[] for _ in source["table"]["row_lengths"]]
    for cell in source["table"]["cells"]:
        rows[cell["row"]].append({**cell, "analysis": inspect_value(cell["raw_text"])})
    hypotheses, labels = [], []
    for row_index, cells in enumerate(rows):
        nonempty = [c for c in cells if c["raw_text"].strip()]
        if not nonempty: continue
        # A single year-like number in a body row must not force a header interpretation.
        year_cells = [c for c in nonempty if c["analysis"]["years"]]
        if row_index < 5 and len(year_cells) >= 2:
            hypotheses.append({"role": "period_header_candidate", "evidence_ids": [c["id"] for c in year_cells], "rule": "at least two year-bearing cells in first five rows", "status": "needs_review"})
        if len(nonempty) == 1 and nonempty[0]["analysis"]["kind"] == "text":
            hypotheses.append({"role": "section_or_title_candidate", "evidence_ids": [nonempty[0]["id"]], "status": "needs_review"})
        first = nonempty[0]
        if first["analysis"]["kind"] == "text" and first["column"] == 0:
            labels.append({"text": first["raw_text"], "evidence_id": first["id"], "role": "row_label_candidate", "status": "needs_review"})
    hints = []
    for paragraph in source["paragraphs"]:
        for match in UNIT.finditer(paragraph["text"]):
            hints.append({"text": match.group(), "evidence_id": paragraph["id"], "start": match.start(), "end": match.end(), "scope": "unresolved"})
    return {"context_id": source["context_id"], "table_uid": source["table"]["uid"], "rows": rows, "structure_hypotheses": hypotheses, "alignment_mentions": labels, "paragraphs": source["paragraphs"], "paragraph_unit_hints": hints, "limitations": ["No confirmed header hierarchy, entity identity, subject, metric or unit scope", "Years are lexical hints; no fiscal-period assumption", "Footnote suffixes are preserved, not stripped"]}
