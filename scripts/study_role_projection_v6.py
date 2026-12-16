"""Use the local model only for semantic column choices. Copy values and citations in code."""

import argparse
from collections import Counter
from pathlib import Path

from study_header_cells_v6 import CASES, StrictModel, load_rounds, local_model
from study_linkml_v6 import write

from fibo_hybridqa.requirements_study_v6 import grade_rows, with_headers


class Column(StrictModel):
    header_text: str
    column: int


def cards(source):
    table = source["table"]
    if table["header_rows"] != [0]:
        raise ValueError("Need one header row")
    return [
        {
            "column": h["column"],
            "header_text": h["raw_text"],
            "examples": [
                c["raw_text"] for c in table["cells"] if 1 <= c["row"] <= 6 and c["column"] == h["column"]
            ][:3],
        }
        for h in table["cells"]
        if h["row"] == 0
    ]


def project(source, choices):
    indexed = {c["column"]: c["header_text"] for c in cards(source)}
    records = {}
    for c in with_headers(source)["table"]["cells"]:
        if c["row"] == 0:
            continue
        row = records.setdefault(c["row"], {"row": c["row"]})
        for slot, choice in zip(("first", "second"), choices, strict=True):
            col = choice["column"]
            if c["column"] != col or col < 0 or indexed.get(col) != choice["header_text"]:
                continue
            raw = c["raw_text"]
            row[slot + "_column"] = col
            row[slot] = "" if raw.strip() in ("", "-", "–", "—") else raw
            row[slot + "_source"] = c["id"]
    return list(records.values())


def run(train, output):
    rounds = load_rounds(train, output)
    prompt = (
        "Which ONE table column matches the requested meaning in football? Use domain knowledge "
        "and examples to distinguish similar terms. Return the exact header_text and its zero-based "
        "column as printed in the same item. For ambiguity or missing information use empty text and -1."
    )
    stats = Counter()
    for i, (first, second, a, b) in CASES.items():
        _, src = rounds[i]
        cols = cards(src)
        answers = [
            local_model(
                prompt, {"requested_meaning": role, "table": src["table"]["title"], "choices": cols}, Column
            )
            for role in (first, second)
        ]
        choices = [r["result"] for r in answers]
        rows = project(src, choices)
        check = grade_rows(src["table"], rows, (a, b))
        write(output / f"{i:03d}.json", {"decisions": answers, "projected": rows, "grade": check})
        stats.update(
            {
                "input_tokens": sum(r["input_tokens"] for r in answers),
                "output_tokens": sum(r["output_tokens"] for r in answers),
                "roles": 2,
                "correct_roles": sum(
                    rows[0].get(s + "_column") == j for s, j in [("first", a), ("second", b)]
                ),
            }
        )
        for item in check["checks"]:
            stats.update(
                {
                    "fields": 1,
                    "exact": item["exact"],
                    "empty": item["empty"],
                    "empty_exact": item["empty"] and item["exact"],
                }
            )
            if item["row"] <= 6:
                stats.update({"first_six_fields": 1, "first_six_exact": item["exact"]})
            if item["row"] > 3:
                stats.update({"unshown_fields": 1, "unshown_exact": item["exact"]})
        print(i, choices, flush=True)
    write(output / "summary.json", stats)
    print(stats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.train, args.output)
