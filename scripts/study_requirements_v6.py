"""Inspect ORSD drafts on training data, crossing sample size with domain-prior prompting."""

import argparse
from collections import Counter
from pathlib import Path
from typing import Literal

from study_header_cells_v6 import StrictModel, load_rounds, local_model
from study_linkml_v6 import write

from fibo_hybridqa.requirements_study_v6 import key_evidence, specification

# Disjoint development batches. Each anchor is compared with itself under four interventions.
BATCHES = {
    9: [3, 12, 15, 18, 21, 24],
    16: [1, 4, 7, 10, 13, 22],
    19: [6, 8, 20, 26, 28, 30],
    23: [2, 5, 11, 17, 27, 32],
    35: [14, 25, 29, 31, 33, 34],
}

# Local modeling preferences, set before generation. Kept out of model inputs.
# Two physical roles whose evidence columns can be checked independently of the target question.
CASES = {
    9: (
        "national_summary",
        [0],
        "number of times a nation finished second",
        2,
        "names of second-place clubs",
        4,
    ),
    16: ("record_progression", [0, 2], "goal record total", 1, "opposing national side", 3),
    19: ("jersey_retirement", [0, 1], "retiring organization", 0, "retired shirt number", 1),
    23: ("home_ground_assignment", [0], "headquarters of the team", 1, "site of its venue", 2),
    35: ("staff_and_sponsors", [0], "employer of the coach", 0, "shirt advertiser", 4),
}


class Proposal(StrictModel):
    competency_question: str
    row_kind: Literal[
        "national_summary",
        "record_progression",
        "jersey_retirement",
        "home_ground_assignment",
        "staff_and_sponsors",
        "appearance_total",
        "match_result",
        "player_profile",
        "other",
    ]
    proposed_class: str
    proposed_parent: str
    first_column: int
    second_column: int
    key_columns: list[int]
    typed_relation: str
    constraint_to_test: str
    counterexample: str


PROMPT = """Draft a football ontology requirement and a tentative schema for the FOCUS table only.
Other examples can clarify distinctions, never supply evidence about the focus table.
Write one reusable competency_question abstracting the focus task without answers or named individuals.
Classify the meaning of one whole row. Propose a class, a superclass and one domain-predicate-range relationship.
Map both requested roles to their zero-based focus column indices (-1 if unsupported).
Propose a minimal conceptual key for a row within this table, as column indices. Avoid counts, measures,
arbitrary row numbers and accidental uniqueness. Give one constraint to check and a short counterexample.
Use empty strings or arrays for unknowns. Keep each string under 20 words."""
PRIOR = "Use your football and world knowledge to propose class hierarchies, roles, identity and realistic counterexamples. These are hypotheses only."
GROUNDED = "Use only the supplied observations to propose the schema and counterexamples. Leave claims unsupported by this input empty."


class Review(StrictModel):
    selected_columns: list[int]
    rationale: str
    risk: str


def review_key(source, task, draft):
    """Separate domain judgment from uniqueness. Check sensitivity to candidate order."""
    from fibo_hybridqa.key_learning_v6 import discover, norm

    rows = {}
    headers = {}
    for c in source["table"]["cells"]:
        if c["row"] == 0:
            headers[c["column"]] = c["raw_text"]
            continue
        row = rows.setdefault(c["row"], {})
        value = norm(c["raw_text"])
        if value not in ("", "-", "–", "—", "?", "n/a", "unknown", "none"):
            row[c["column"]] = value
    candidates = discover({1: list(rows.values())}, headers)
    attempts = []
    prompt = """Review the proposed row identity in the focus ontology. The candidates are all minimally
unique and complete in this table. Use football knowledge to choose a stable conceptual identity,
considering future rows, role changes and repeated events. Avoid transient observations and totals.
The draft may be wrong. Return selected_columns exactly as in one candidate or [] to abstain.
Give a short reason and a plausible failure case, each under 20 words."""
    for order in [candidates, candidates[::-1]] if len(candidates) > 1 else [candidates]:
        payload = {
            "focus": task,
            "draft": draft,
            "candidates": [{"columns": k, "terms": [headers[j] for j in k]} for k in order],
        }
        attempts.append(local_model(prompt, payload, Review))
    votes = [sorted(r["result"]["selected_columns"]) for r in attempts]
    proposed = votes[0] if votes[0] in candidates and all(v == votes[0] for v in votes) else []
    return {"candidates": candidates, "attempts": attempts, "proposed": proposed}


def run(train, output):
    rounds = load_rounds(train, output)
    if sorted(n for anchor, peers in BATCHES.items() for n in [anchor, *peers]) != sorted(rounds):
        raise ValueError("Batches must partition training")
    totals = {}
    for i, peers in BATCHES.items():
        kind, preferred, first, a, second, b = CASES[i]
        for grouping, indices in [("single", [i]), ("batch", [i, *peers])]:
            doc = specification(rounds, indices)
            write(output / f"{i:03d}_{grouping}_spec.json", doc)
            context = {k: v for k, v in doc.items() if k not in ("source_index", "glossary")}
            inputs = {
                "focus": i,
                "first_role": first,
                "second_role": second,
                "requirements": context,
                "allowed_row_kinds": Proposal.model_json_schema()["properties"]["row_kind"]["enum"],
            }
            for prior, instruction in [("observed", GROUNDED), ("prior", PRIOR)]:
                arm = grouping + "_" + prior
                record = local_model(PROMPT + "\n" + instruction, inputs, Proposal)
                answer = record["result"]
                score = key_evidence(rounds[i][1], answer["key_columns"])
                grade = {
                    "proposals": 1,
                    "row_kind": int(answer["row_kind"] == kind),
                    "roles": int(answer["first_column"] == a) + int(answer["second_column"] == b),
                    "preferred_key": int(sorted(answer["key_columns"]) == preferred),
                    "locally_unique": int(score["status"] == "locally_unique"),
                    "input_tokens": record["input_tokens"],
                    "output_tokens": record["output_tokens"],
                }
                totals.setdefault(arm, Counter()).update(grade)
                if arm == "batch_prior":
                    task = doc["competency_tasks"][0]
                    scope = {k: v for k, v in task.items() if k not in ("task", "passage")}
                    for mode, description, draft in [("task_key", task, answer), ("table_key", scope, {})]:
                        review = review_key(rounds[i][1], description, draft)
                        write(output / f"{i:03d}_{mode}.json", review)
                        totals.setdefault(mode, Counter()).update(
                            {
                                "trials": 1,
                                "agreed_or_single": int(bool(review["proposed"])),
                                "preferred_key": int(review["proposed"] == preferred),
                                "shortest_then_index": int(review["candidates"][:1] == [preferred]),
                                "preferred_available": int(preferred in review["candidates"]),
                            }
                        )
                write(
                    output / f"{i:03d}_{arm}.json",
                    dict(
                        record,
                        grade=grade,
                        key_audit=score,
                        disposition="hypothesis_only",
                        focus=doc["source_index"][i],
                    ),
                )
                print(i, arm, answer["row_kind"], answer["key_columns"], grade["roles"], flush=True)
    write(output / "summary.json", totals)
    print(totals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.train, args.output)
