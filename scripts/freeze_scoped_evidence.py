"""Gate a small evidence candidate, then check two untouched source contexts."""
from concurrent.futures import ThreadPoolExecutor

from dotenv import dotenv_values

from evaluate_fibo_holdout import CONSTRUCTION, freeze
from evaluate_react_threshold import OUT as THRESHOLD
from fibo_hybridqa.backend import ModelClient
from fibo_hybridqa.candidate.component_react_runtime import ComponentReActRuntime
from fibo_hybridqa.candidate.scoped_evidence_react import evidence_mode, run_scoped_evidence
from fibo_hybridqa.candidate.scoped_evidence_runtime import ScopedEvidenceRuntime
from prepare_formal_evaluation import ENV, ROOT, TEST, adapt_context, digest, read, save, sha, write_jsonl
from prepare_integrated_revision import construct
from prepare_scoped_evidence import OUT, RELEASE, TRAIN
from run_formal_evaluation import read_lines
from score_formal_evaluation import match

HOLDOUT = ROOT / "configs/scoped_evidence_holdout.json"


def gate():
    path = OUT / "release.json"
    if path.exists():
        runtime = ScopedEvidenceRuntime(path, dotenv_values(ENV))
        if runtime.manifest["evidence_pilot"] != {
            "training_report_sha256": sha(OUT / "report.json"),
            "regression_sha256": sha(OUT / "regression.json"),
            "holdout_config_sha256": sha(HOLDOUT),
        }:
            raise ValueError("Frozen evidence package inputs changed")
        return path
    report = read(OUT / "report.json")
    scoped = report["totals"]["scoped_graph"]
    graph_total = [row for row in report["cases"] if row["arm"] == "scoped_graph"]
    if (scoped["definitions_correct"] < 2 or scoped["hybrid_correct_with_evidence"] != 2
            or not scoped["conflict_declined"] or not any(r["basis_guard_observed"] for r in graph_total)):
        raise ValueError("Scoped evidence training gate not met")
    env = dotenv_values(ENV)
    candidate = ScopedEvidenceRuntime(RELEASE, env)
    sources = {r["context_id"]: r for r in read_lines(CONSTRUCTION / "sources.jsonl")}
    chosen = {"fiscal_year_end", "loss_lookup", "cubic_threshold"}
    cases = [r for r in read_lines(THRESHOLD / "traces.jsonl") if r["id"] in chosen]
    client = ModelClient(env)

    def regress(case):
        graph = read(CONSTRUCTION / "graphs" / f"{case['table']}.json")["candidate"]
        if evidence_mode(case["question"]):
            raise ValueError("Scoped route intercepted a different operation")
        result = candidate.answer_candidate(graph, sources[graph["context_id"]], case["question"], client)
        execution = result["execution"] or {}
        passed = match(execution.get("answer"), case["reference"]) and set(case["expected_cells"]) <= {
            c["location"] for c in execution.get("citations", [])
        }
        return {"id": case["id"], "passed": passed, "trace": result}

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(regress, cases))
    finally:
        client.close()
    save(OUT / "regression.json", results)
    if len(results) != len(chosen) or not all(r["passed"] for r in results):
        raise ValueError("Regression gate failed")
    release = read(RELEASE)
    release["version"] = ScopedEvidenceRuntime.version
    release["evidence_pilot"] = {"training_report_sha256": sha(OUT / "report.json"),
                                 "regression_sha256": sha(OUT / "regression.json"),
                                 "holdout_config_sha256": sha(HOLDOUT)}
    release["files"].update({p.relative_to(ROOT).as_posix(): sha(p) for p in
                             (ROOT / "src/fibo_hybridqa/candidate").glob("scoped_evidence*.py")})
    freeze(path, release)
    return path


def holdout(release):
    path = OUT / "heldout"
    path.mkdir(exist_ok=True)
    if (path / "report.json").exists():
        report = read(path / "report.json")
        manifest = read(path / "manifest.json")
        if (report["traces_sha256"] != sha(path / "traces.jsonl")
                or manifest["release_sha256"] != sha(release) or manifest["config_sha256"] != sha(HOLDOUT)):
            raise ValueError("Heldout evaluation differs from the locked evidence run")
        print(report["results"], flush=True)
        return
    sources, questions, references = [], [], {}
    databases = {"test_gold": TEST, "train": TRAIN}
    seen = {r["context_id"].split(":")[1] for file in (ROOT / "outputs").rglob("sources.jsonl")
            if path not in file.parents and "prepared" not in file.parts for r in read_lines(file)}
    for spec in read(HOLDOUT)["tables"]:
        split, uid = spec["split"], spec["uid"]
        if uid in seen:
            raise ValueError(f"Previously evaluated held-out context: {uid}")
        raw = next(r for r in read(databases[split]) if r["table"]["uid"] == uid)
        source, prompts, _ = adapt_context(raw, split)
        sources.append(source)
        item = spec["case"]
        questions.append({"id": item["id"], "context_id": source["context_id"],
                          "question": item.get("question") or next(q["question"] for q in prompts
                                                                  if q["order"] == item["order"])})
        references[item["id"]] = item
    freeze(path / "manifest.json", {"release_sha256": sha(release), "config_sha256": sha(HOLDOUT),
                                    "sources_digest": digest(sources), "questions_digest": digest(questions)})
    write_jsonl(path / "sources.jsonl", sources)
    write_jsonl(path / "questions.jsonl", questions)
    freeze(path / "source_profile.json", {"development": [r["context_id"] for r in sources]})
    if not (path / "interpretation/summary.json").exists():
        construct(path)
    env = dotenv_values(ENV)
    runtime = ScopedEvidenceRuntime(release, env)
    v13 = ComponentReActRuntime(RELEASE, env)
    graphs = {}
    for row in read(path / "interpretation/summary.json")["results"]:
        if row["status"] == "success":
            record = read(path / "interpretation" / row["file"])
            _, graphs[row["context_id"]], _ = runtime.build_views(record)
    freeze(path / "graphs.json", graphs)
    by_context = {s["context_id"]: s for s in sources}
    client = ModelClient(env)
    results = []
    try:
        for case in questions:
            cid = case["context_id"]
            g = graphs.get(cid, {"context_id": cid, "dimensions": [], "observations": []})
            source, q, expected = by_context[cid], case["question"], references[case["id"]]
            for arm, run in (
                ("v13", lambda: v13.answer_candidate(g, source, q, client)),
                ("scoped_graph", lambda: runtime.answer_candidate(g, source, q, client)),
                ("same_evidence_raw", lambda: run_scoped_evidence(g, source, q, client, raw=True)),
            ):
                trace = run()
                execution = trace["execution"] or {}
                evaluation = {"id": case["id"], "arm": arm, "answer": execution.get("answer"),
                              "correct": match(execution.get("answer"), {"answer": expected["answer"], "scale": ""}),
                              "paragraph_cited": expected["paragraph"] in {c["location"] for c in execution.get("citations", [])},
                              "operands_match": set(expected["operands"]) == set(execution.get("operand_cells", []))
                              if expected.get("operands") else None}
                results.append({**evaluation, "trace": trace})
    finally:
        client.close()
    write_jsonl(path / "traces.jsonl", results)
    report = [{k: v for k, v in r.items() if k != "trace"} for r in results]
    save(path / "report.json", {"results": report, "traces_sha256": sha(path / "traces.jsonl")})
    print(report, flush=True)


if __name__ == "__main__":
    holdout(gate())
