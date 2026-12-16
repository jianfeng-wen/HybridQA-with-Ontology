"""Optional source views and training-only ontology requirements experiments."""

from collections import Counter
from copy import deepcopy


def with_headers(source):
    """Keep the v6 source contract and all evidence addresses. Never infer a missing header."""
    result = deepcopy(source)
    table = result["table"]
    cells = table["cells"]
    positions = {(c["row"], c["column"]): c for c in cells}
    if len(positions) != len(cells) or len({c["id"] for c in cells}) != len(cells):
        raise ValueError("Ambiguous cell address")
    headers = table["header_rows"]
    if len(set(headers)) != len(headers) or not set(headers) <= {c["row"] for c in cells}:
        raise ValueError("Invalid header rows")
    for cell in cells:
        if cell["row"] not in headers:
            cell["column_headers"] = [
                positions[r, cell["column"]]["raw_text"] if (r, cell["column"]) in positions else None
                for r in headers
            ]
    return result


def grade_rows(table, predictions, columns):
    """A value and its column must both be correct. Missing and duplicated predictions never get credit."""
    expected = {(c["row"], c["column"]): c for c in table["cells"] if c["row"] not in table["header_rows"]}
    counts = Counter(p["row"] for p in predictions)
    by_row = {p["row"]: p for p in predictions if counts[p["row"]] == 1}
    rows = sorted({i for i, _ in expected})
    checks = []
    for i in rows:
        for slot, column in zip(("first", "second"), columns, strict=True):
            cell = expected[i, column]
            raw = cell["raw_text"]
            empty = raw.strip() in ("", "-", "–", "—")
            proposal = by_row.get(i, {})
            value = proposal.get(slot)
            correct = value == ("" if empty else raw)
            cited = proposal.get(slot + "_column") == column
            checks.append(
                {
                    "row": i,
                    "slot": slot,
                    "cell": cell["id"],
                    "empty": empty,
                    "text": correct,
                    "column": cited,
                    "exact": correct and cited,
                }
            )
    return {"checks": checks, "invalid_rows": sum(n for i, n in counts.items() if i not in rows or n != 1)}


def summarize_training_source(number, question, source):
    """Explicit training questions, source descriptions, column profiles and short text anchors."""
    import re

    from .domain_kernel_v6 import domain_sample

    if source.get("split") != "train":
        raise ValueError("Only training sources can shape the requirements")
    table = source["table"]
    if table["header_rows"] != [0]:
        raise ValueError("This study needs a single header row")
    sample = domain_sample(source)
    headers = {c["column"]: c for c in table["cells"] if c["row"] == 0}
    columns = []
    for p in sample["column_profiles"]:
        j = p["column"]
        columns.append(
            {
                "index": j,
                "name": headers[j]["raw_text"],
                "nonempty": p["nonempty"],
                "distinct": p["distinct"],
                "links": p["linked"],
            }
        )

    # Only the best overlapping passage excerpt. Retain the actual source address outside the prompt.
    def words(text):
        return set(re.findall(r"[a-z0-9]{4,}", text.casefold())) - {
            "which",
            "where",
            "what",
            "when",
            "whose",
            "that",
            "with",
            "from",
            "this",
            "were",
            "they",
            "their",
            "have",
        }

    query = words(question)
    candidates = []
    for p in source["paragraphs"]:
        if p["kind"] != "linked_passage":
            continue
        for sentence in re.split(r"(?<=\.)\s+", p["text"]):
            quote = sentence[:220].strip()
            common = query & words(quote)
            if common and quote:
                candidates.append((len(common), p["id"], quote))
    best = max(candidates, default=None)
    address = {"context": source["context_id"], "columns": {j: c["id"] for j, c in headers.items()}}
    profile = {
        "id": number,
        "task": question,
        "table": table["title"],
        "section": [
            p["text"][:160]
            for p in source["paragraphs"]
            if p.get("source_uid") in ("intro", "section_title")
        ],
        "rows": sample["sampling"]["total_data_rows"],
        "columns": columns,
        "example": [c["text"][:60] for c in sample["sample_rows"][0]["cells"]],
    }
    if best:
        profile["passage"] = best[2]
        address["passage"] = best[1]
    return profile, address


def specification(rounds, indices):
    """An ORSD-style draft built before consulting the previous graph, scores or answers."""
    from collections import defaultdict

    if not indices or len(indices) != len(set(indices)):
        raise ValueError("A round needs distinct examples")
    samples, refs, glossary = [], {}, defaultdict(list)
    for i in indices:
        sample, refs[i] = summarize_training_source(i, *rounds[i])
        samples.append(sample)
        for c in sample["columns"]:
            term = " ".join(c["name"].casefold().split())
            if term:
                glossary[term].append([i, c["index"]])
    return {
        "purpose": "Support football questions over a table and its linked passages.",
        "scope": "One source per answer. Distinguish stable entities, time-scoped events and aggregate rows.",
        "users": ["schema author", "question answering agent"],
        "uses": ["type source fields", "trace relation paths", "identify gaps before function composition"],
        "quality": [
            "Preserve source and column identity.",
            "Never use a different example as evidence.",
            "Proposals from domain knowledge require verification before adoption.",
        ],
        "priority": "Required tasks precede optional analogies and unverified hypotheses.",
        "competency_tasks": samples,
        "glossary": dict(glossary),
        "source_index": refs,
    }


def key_evidence(source, key):
    """Test a proposed physical key against every original row, without treating it as entity identity."""
    from .key_learning_v6 import metrics, norm

    table = source["table"]
    rows = {}
    valid = {c["column"] for c in table["cells"] if c["row"] in table["header_rows"]}
    if not key or len(set(key)) != len(key) or not set(key) <= valid:
        return {"status": "invalid_or_abstained"}
    for c in table["cells"]:
        if c["row"] in table["header_rows"]:
            continue
        row = rows.setdefault(c["row"], {})
        text = norm(c["raw_text"])
        if text not in ("", "-", "–", "—", "?", "n/a", "unknown", "none"):
            row[c["column"]] = text
    score = metrics({source["context_id"]: list(rows.values())}, key)
    supported = score["total"] > 1 and not score["unbound"] and not score["collision_pairs"]
    return dict(score, status="locally_unique" if supported else "insufficient_or_refuted")
