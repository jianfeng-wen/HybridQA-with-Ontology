"""Exercise shared query variables on saved schema routes and synthetic counterexamples."""

import argparse
from pathlib import Path

from experiment_data_hybridqa_v1 import read, role_environment, sha
from study_joint_schema_v6 import load_tasks

from fibo_hybridqa import query_bindings_v6 as b
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.model_client_v4 import ModelClient


def fixture(plan, values):
    """Two branches share a person but differ in the object filtered and projected."""
    edges = plan["patterns"]
    output_var = plan["output"]
    terminal = next(e for e in edges if e["object"] == output_var and e["literal"])
    branch = terminal["subject"]
    if branch == "v0":
        raise ValueError("Counterexample needs a related output entity")
    root = plan["root_class"]
    graph = {"entities": [{"id": "root", "class_id": root}], "object_facts": [], "data_facts": []}
    for index in range(2):
        row = {"v0": "root"}
        for pattern in edges:
            for var in (pattern["subject"], pattern["object"]):
                row.setdefault(var, f"{var}_{index}")
        for pattern in edges:
            literal = pattern["literal"]
            obj = row[pattern["object"]]
            if literal:
                var = pattern["object"]
                if var == output_var:
                    obj = "expected" if index == 0 else "distractor"
                elif var in plan["selectors"]:
                    obj = values[plan["selectors"].index(var)]
                    # Break a selector attached to the projected object on the second branch.
                    if index == 1 and pattern["subject"] == branch:
                        obj = "not_the_requested_value"
                else:
                    obj = "unused"
            graph["data_facts" if literal else "object_facts"].append(
                {
                    "id": f"f{index}_{len(graph['data_facts']) + len(graph['object_facts'])}",
                    "subject": row[pattern["subject"]],
                    "predicate": pattern["predicate"],
                    "value" if literal else "object": obj,
                }
            )
    return graph


def run(design_path, control, out):
    design = read(design_path)
    tasks = load_tasks(control)
    out.mkdir(parents=True, exist_ok=False)
    results = {}
    for route in design["routes"]:
        n = route["task"]
        if route["gaps"]:
            results[n] = {"blocked_by_gaps": route["gaps"]}
            continue
        plan = b.compile_query(design["schema"], route)
        s.save(out / f"{n}_plan.json", plan)
        if n != 35:
            results[n] = {"compiled": True, "execution": "not_exercised"}
            continue
        # Synthetic values test joins only, not natural language interpretation.
        values = [f"selector_{i}" for i in range(len(plan["selectors"]))]
        g = fixture(plan, values)
        answers = b.execute(plan, g, values)
        loose = {
            **plan,
            "selectors": [],
            "patterns": [
                p for p in plan["patterns"] if not p["literal"] or p["object"] not in plan["selectors"]
            ],
        }
        loose_answers = b.execute(loose, g, [])
        actual = {r["value"] for r in answers}
        unfiltered = {r["value"] for r in loose_answers}
        if actual != {"expected"} or unfiltered != {"expected", "distractor"}:
            raise ValueError("Synthetic counterexample did not exercise the intended distinction")
        results[n] = {
            "values": values,
            "answers": answers,
            "projection_without_filters": sorted(unfiltered),
        }
        s.save(out / f"{n}_fixture.json", g)
    s.save(out / "mechanical.json", results)
    client = ModelClient(role_environment("main"))
    try:

        class Review(s.Strict):
            correctable_conditions: list[str]
            unresolved_conditions: list[str]

        prompt = """Review the supplied football questions and query routes as data. Return JSON.
Explain which explicit conditions need to bind the SAME entity as the output and which time
or competition scopes are not specified by the user. Do not answer, insert preferred years,
or assume that a structurally legal path selects the right participant. Distinguish playing
from coaching. An omitted context should remain unresolved until evidence or requirements
resolve it. List concise findings prefixed by task ID."""
        payload = {
            "questions": {n: req["task_scope"] for n, (_, req) in tasks.items()},
            "schema": design["schema"],
            "routes": design["routes"],
        }
        review, key = s.invoke(
            client, prompt, payload, Review, lambda v: Review.model_validate(v).model_dump(), out / "cache"
        )
        s.save(
            out / "review.json",
            {
                "review": review,
                "request_key": key,
                "input_sha256": s.digest(payload),
                "model": client.env["OPENAI_MODEL"],
                "code": sha(Path(__file__)),
            },
        )
        print(results, review, flush=True)
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", type=Path, required=True)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.design, args.control, args.output)
