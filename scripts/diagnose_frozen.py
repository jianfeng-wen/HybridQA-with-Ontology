"""Attach construction clues to failures from the frozen evaluation."""
from collections import Counter
from pathlib import Path

from evaluate_planner import jsonl
from fibo_hybridqa.sales_pilot import read, save

OUT = Path(__file__).resolve().parents[1] / "outputs/frozen_dev"


def main():
    issues = {
        row["context_id"]: Counter(issue["code"] for issue in
            read(OUT / "graphs" / row["folder"] / "issues.json")["issues"])
        for row in read(OUT / "graphs/summary.json")["results"]
        if row["status"] == "success"
    }
    failures = []
    for arm in ("table", "table_text"):
        for trace in jsonl(OUT / f"{arm}_traces.jsonl"):
            if trace["answer_match"]:
                continue
            fields = ("arm", "question_id", "context_id", "stratum", "failure",
                      "graph_has_paragraph_amount", "graph_has_text_links")
            failure = trace["failure"]
            failures.append({**{field:trace[field] for field in fields},
                             "classification":failure["stage"] if failure else "answer_mismatch",
                             "construction_issue_counts":dict(issues.get(trace["context_id"], {}))})
    paired = read(OUT / "evaluation.json")["paired"]
    assert len(failures) == 2 * len(paired["neither_matches"]) + len(paired["table_text_only"]) + len(paired["table_only"])
    counts = {arm:dict(Counter(r["classification"] for r in failures if r["arm"] == arm))
              for arm in ("table", "table_text")}
    save(OUT / "failure_diagnostics.json", {"counts":counts, "items":failures})


if __name__ == "__main__":
    main()

