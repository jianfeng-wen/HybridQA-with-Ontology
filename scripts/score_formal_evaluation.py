"""Score already persisted predictions, with source-coordinate checks and a Judge queue."""
from collections import Counter
from decimal import Decimal, InvalidOperation

from evaluate_frozen import FACTORS, NUMBER
from fibo_hybridqa.data import adapt_context
from prepare_formal_evaluation import OUT, SPLIT, STRATA, TEST, read, save, sha, write_jsonl
from run_formal_evaluation import DIRECT_PROMPT, inputs, read_lines
from fibo_hybridqa.schema_workflow import digest


def text(value):
    return " ".join(str(value).casefold().split()).strip(" .;,:!?«»“”\"'")


def number(value, scale=""):
    candidate = NUMBER.fullmatch(str(value))
    if not candidate:
        return None
    _, digits, suffix = candidate.groups()
    factor = FACTORS.get(scale or (suffix or "").lower())
    if factor is None:
        return None
    digits = digits.replace(",", "").replace("−", "-").replace(" ", "")
    if digits.startswith("(") and digits.endswith(")"):
        digits = "-" + digits[1:-1]
    return Decimal(digits) * factor


def match(answer, gold):
    if not answer:
        return False
    kind, value = answer["kind"], answer["value"]
    expected = gold["answer"] if isinstance(gold["answer"], list) else [gold["answer"]]
    if len(expected) != 1 or kind == "list":
        if kind != "list" or not isinstance(value, list):
            return False
        values = [v["value"] if isinstance(v, dict) else v for v in value]
        predicted = Counter((number(v), None) if number(v) is not None else (None, text(v)) for v in values)
        reference = Counter((number(v, gold["scale"]), None) if number(v, gold["scale"]) is not None
                            else (None, text(v)) for v in expected)
        return predicted == reference
    target = number(expected[0], gold["scale"])
    if target is not None:
        try:
            predicted = Decimal(str(value)) if kind == "numeric" else number(value) if kind == "text" else None
        except InvalidOperation:
            return False
        tolerance = Decimal("0.000050000001") if gold["scale"] == "percent" else Decimal("0.00000001")
        return predicted is not None and predicted.is_finite() and abs(predicted - target) <= tolerance
    return kind == "text" and text(value) == text(expected[0])


def gold_by_id():
    result = {}
    for raw in read(TEST):
        source, _, annotations = adapt_context(raw, SPLIT)
        paragraph_ids = {str(p["order"]): f"p{i}" for i, p in enumerate(source["paragraphs"])}
        for record in annotations:
            gold = record["annotations"]
            table, paragraphs = set(), set()
            for mapping in gold.get("mappings", []):
                if "table" in mapping:
                    row, column = mapping["table"]
                    table.add(f"r{row}c{column}")
                for key in mapping:
                    if key.startswith("paragraph_") and key[10:] in paragraph_ids:
                        paragraphs.add(paragraph_ids[key[10:]])
            result[record["id"]] = (gold, table, paragraphs)
    return result


def metrics(rows):
    return {"questions": len(rows), "answered": sum(r["answer"] is not None for r in rows),
            "correct": sum(r["correct"] for r in rows), "answers_with_valid_citation": sum(
                r["answer"] is not None and bool(r["valid_locations"]) for r in rows),
            "questions_with_invalid_citation": sum(bool(r["invalid_citations"]) for r in rows),
            **{f"{key}_evidence": {
                    "annotated_questions": sum(bool(r[f"gold_{key}"]) for r in rows),
                    "any_hit": sum(bool(r[f"{key}_hits"]) for r in rows),
                    "all_hit": sum(bool(r[f"gold_{key}"]) and r[f"{key}_hits"] == r[f"gold_{key}"] for r in rows),
                } for key in ("table", "paragraph")}}


def paired(rows, a, b):
    first, second = ({r["question_id"]: r for r in rows if r["arm"] == name} for name in (a, b))
    common = sorted(first.keys() & second.keys())
    pairs = []
    for key in common:
        left, right = first[key], second[key]
        local = [x["cell_id"] for x in left.get("ranking", [])]
        fibo = [x["cell_id"] for x in right.get("ranking", [])]
        pairs.append({"question_id": key, "before_correct": left["correct"], "after_correct": right["correct"],
                      "before_failure": left["failure"], "after_failure": right["failure"],
                      **({"ranking_changed": local != fibo, "candidate_set_changed": set(local) != set(fibo),
                          "positive_fibo_boosts": sum(hit["fibo_boost"] > 0 for hit in right["ranking"]),
                          "before_gold_table_in_top8": sorted(set(local) & set(right["gold_table"])),
                          "after_gold_table_in_top8": sorted(set(fibo) & set(right["gold_table"]))}
                         if "ranking" in right else {})})
    return {"before": metrics([first[key] for key in common]), "after": metrics([second[key] for key in common]),
            "improved": sum(not r["before_correct"] and r["after_correct"] for r in pairs),
            "regressed": sum(r["before_correct"] and not r["after_correct"] for r in pairs), "cases": pairs}


def score():
    sample, sources, questions = inputs()
    gold = gold_by_id()
    filenames = [OUT / f"{name}_predictions.jsonl" for name in ("direct", "frozen_auto", "controls")]
    rows = []
    for path in filenames:
        for row in read_lines(path):
            cid, key = row["context_id"], row["question_id"]
            annotation, table, paragraphs = gold[key]
            valid, invalid = set(), []
            for citation in row["citations"]:
                location, quote = citation.get("location"), citation.get("quote")
                if (isinstance(location, str) and location in sources[cid] and isinstance(quote, str)
                        and quote.strip() and quote in sources[cid][location]["text"]):
                    valid.add(location)
                else:
                    invalid.append(citation)
            rows.append({**row, "correct": match(row["answer"], annotation),
                         "reference": {"answer": annotation["answer"], "scale": annotation["scale"],
                                       "answer_from": annotation["answer_from"],
                                       "answer_type": annotation["answer_type"]},
                         "valid_locations": sorted(valid), "invalid_citations": invalid,
                         "gold_table": sorted(table), "gold_paragraph": sorted(paragraphs),
                         "table_hits": sorted(valid & table), "paragraph_hits": sorted(valid & paragraphs)})
    expected = {case["question_id"] for case in sample["questions"]}
    for name in ("direct", "frozen_auto"):
        ids = [r["question_id"] for r in rows if r["arm"] == name]
        if set(ids) != expected or len(ids) != len(expected):
            raise ValueError(f"Incomplete or duplicate predictions for {name}")
    controls = read(OUT / "control_audit.json")
    graph_status = read(OUT / "graphs/summary.json")["results"]
    primary = [r for r in rows if r["stratum"] != "targeted"]
    report = {"release_id": sample["release_id"], "sample_sha256": sha(OUT / "sample.json"),
              "direct_prompt_sha256": digest(DIRECT_PROMPT),
              "input_sha256": {name: sha(OUT / name) for name in
                               ("sources.jsonl", "questions.jsonl", "control_audit.json")},
              "prediction_sha256": {p.name: sha(p) for p in filenames},
              "score_policy": sample["score_policy"],
              "graph_coverage": {"contexts": len(graph_status), "constructed": sum(r["status"] == "success" for r in graph_status),
                                 "nonempty": sum(r.get("built_observations", 0) > 0 for r in graph_status)},
              "primary": {name: {"overall": metrics([r for r in primary if r["arm"] == name]),
                                 "strata": {k: metrics([r for r in primary if r["arm"] == name and r["stratum"] == k])
                                            for k in STRATA}}
                          for name in ("direct", "frozen_auto")},
              "primary_paired": paired(primary, "direct", "frozen_auto"),
              "fibo_control": paired(rows, "top8_local", "top8_fibo"),
              "reviewed_relation_control": paired(rows, "frozen_auto", "reviewed_graph"),
              "partition_reviews": controls["partition_reviews"]}
    queue = []
    baseline = {r["question_id"]: r for r in rows if r["arm"] == "direct"}
    for r in primary:
        if r["arm"] != "frozen_auto" or r["correct"]:
            continue
        failure = r["failure"] or {"stage": "answer_review", "code": "answer_mismatch"}
        code = failure["code"]
        action = {"graph_empty": "Check whether the source lacks numeric observations but has primary prose evidence.",
                  "insufficient_text_evidence": "Compare the selected paragraph scope and the gold location.",
                  "insufficient_information": "Check whether table fields/text spans are in the graph and planner catalog.",
                  "incompatible_scope": "Review operand bindings and distinguish real scope conflicts from extraction errors.",
                  "unverified_membership": "Check source-backed partition membership and whether the question really requests a part of a total.",
                  "invalid_operation_arguments": "Review selector count against the selected operation's arity."}.get(
                      code, "Replay the operation with the recorded plan, source evidence, and normalization.")
        queue.append({"question_id": r["question_id"], "context_id": r["context_id"], "stratum": r["stratum"],
                      "question": questions[r["question_id"]], "failure": failure,
                      "baseline_correct": baseline[r["question_id"]]["correct"], "answer": r["answer"],
                      "reference": r["reference"], "used_locations": r["valid_locations"],
                      "gold_locations": r["gold_table"] + r["gold_paragraph"], "suggested_check": action})
    report["judge"] = {"cases": len(queue), "by_code": dict(Counter(r["failure"]["code"] for r in queue))}
    save(OUT / "report.json", report)
    write_jsonl(OUT / "scored_predictions.jsonl", rows)
    write_jsonl(OUT / "judge_queue.jsonl", queue)
    print({name: value["overall"]["correct"] for name, value in report["primary"].items()})
    print(report["judge"])


if __name__ == "__main__":
    score()

