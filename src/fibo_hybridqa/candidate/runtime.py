"""End-to-end source entry for the integrated arithmetic candidate."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from dotenv import dotenv_values

from ..backend import ModelClient
from ..frozen_runtime import ROUTING_GUIDANCE, Runtime
from ..function_library import run_function
from ..list_retrieval import enumerate_candidates, listing_graph, listing_requested
from ..observation_retrieval import candidate_graph, rank
from ..qa_operators import execute
from ..query_planner import PROMPT, answer_question
from ..schema_workflow import digest
from ..semantic_linking import payload
from ..table_interpretation import interpret
from ..text_evidence import select_span
from .arithmetic import YEAR, execute_annual_revenue, with_revenue_partitions
from .kpi_comparison import GUIDANCE as KPI_GUIDANCE, execute_kpi_difference
from .monetary_units import observation_views

VERSION = "integrated-arithmetic-candidate-v1"
ANNUAL_GUIDANCE = """
If asked to sum the same explicitly labeled annual revenue or sales line across named fiscal years,
use sum with one selector per year, even if the line is named total revenue. The runner checks the
original annual headers. For sums of distinct categories for one period, retain the detail-only rule.
"""


class CandidateRuntime(Runtime):
    def build_views(self, record):
        source = payload(record["source"])
        baseline, scaled, audit = observation_views(record, self.schema)
        revised = with_revenue_partitions(scaled, source)
        original_partitions = {part["id"] for part in baseline["partitions"]}
        return baseline, revised, {
            "baseline_observations": len(baseline["observations"]),
            "candidate_observations": len(revised["observations"]),
            "unit_events": audit,
            "added_partitions": [part for part in revised["partitions"] if part["id"] not in original_partitions],
        }

    def answer_candidate(self, graph, source, question, client):
        source = payload(source)
        if source["context_id"] != graph["context_id"]:
            raise ValueError("Candidate graph belongs to a different context")
        references = next((entry["dimensions"] for entry in self.fibo_index.values()
                           if entry["context_id"] == graph["context_id"] and entry["graph_sha256"] == digest(graph)), None)
        candidates = None
        limit = self.manifest["top_k"]
        if listing_requested(question):
            candidates, listing = enumerate_candidates(graph, question, references, limit)
            graph = listing_graph(graph, candidates, listing)
        elif references:
            candidates = rank(graph, question, references, limit, include_evidence=True)
            graph = candidate_graph(graph, candidates)

        def route(observations, query):
            if (query.operation == "share" and len(query.selectors) >= 2
                    and query.value_mode == "normalized" and query.presentation == "signed"):
                selectors = [s.model_dump(exclude_none=True) for s in query.selectors]
                maturity = [part for part in observations.get("partitions", []) if part["kind"] == "debt_maturity"]
                use_native = False
                if maturity:
                    lookups = [execute(observations, {"operation": "lookup", "selectors": [s]}) for s in selectors]
                    if all(result["answer"] for result in lookups):
                        ids = [result["operands"][0]["id"] for result in lookups]
                        use_native = any(p["whole"] == ids[-1] and set(ids[:-1]) <= set(p["members"]) for p in maturity)
                if not use_native:
                    return {"route": "registered_function", **run_function(
                        observations, self.definition, {"members": selectors[:-1], "whole": selectors[-1]})}
            if query.operation == "difference":
                result = execute_kpi_difference(observations, source, question, query)
            elif query.operation == "sum":
                result = execute_annual_revenue(observations, source, question, query)
            else:
                result = execute(observations, query, text_resolver=lambda row: select_span(question, row, client))
            return {"route": "native_operator", **result}

        metadata = {"release_id": self.release_id, "candidate_version": VERSION, "used_fibo_index": bool(references),
                    "candidate_cells": [c["cell_id"] for c in candidates] if candidates is not None else None}
        if not graph["observations"]:
            return {**metadata, "question": question, "context_id": graph["context_id"], "plan": None,
                    "execution": None, "failure": {"stage": "construction", "code": "graph_empty"}}
        prompt = PROMPT + ROUTING_GUIDANCE
        if (len(set(YEAR.findall(question))) >= 2
                and re.search(r"\b(?:revenue|revenues|sales)\b", question, re.I)
                and re.search(r"\b(?:total|combined|sum|altogether)\b", question, re.I)):
            prompt += ANNUAL_GUIDANCE
        if all(re.search(rf"\b{word}\b", question, re.I) for word in ("actual", "target")):
            prompt += KPI_GUIDANCE
        return {**answer_question(graph, question, client, planner_prompt=prompt, query_executor=route), **metadata}

    def answer_record(self, record, question, client):
        _, candidate, audit = self.build_views(record)
        return {**self.answer_candidate(candidate, record["source"], question, client), "construction": audit}

    def answer_source(self, source, question, client, env_file):
        clean = payload(source)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            raw, profile, output = folder / "sources.jsonl", folder / "profile.json", folder / "interpretation"
            raw.write_text(json.dumps(clean, ensure_ascii=False) + "\n", encoding="utf-8")
            profile.write_text(json.dumps({"evaluation": [clean["context_id"]]}), encoding="utf-8")
            summary = interpret(raw, profile, "evaluation", output, env_file)
            row, = summary["results"]
            if row["status"] != "success":
                return {"question": question, "context_id": clean["context_id"], "release_id": self.release_id,
                        "candidate_version": VERSION, "execution": None, "plan": None,
                        "failure": {"stage": "construction", "code": "interpretation_unavailable"}, "construction": row}
            record = json.loads((output / row["file"]).read_text(encoding="utf-8"))
            return self.answer_record(record, question, client)


def main():
    parser = argparse.ArgumentParser()
    for field in ("release", "source", "question"):
        parser.add_argument(f"--{field}", required=True)
    parser.add_argument("--env-file", default=".env")
    args = parser.parse_args()
    env = dotenv_values(args.env_file)
    runtime = CandidateRuntime(args.release, env)
    client = ModelClient(env)
    try:
        source = json.loads(Path(args.source).read_text(encoding="utf-8"))
        print(json.dumps(runtime.answer_source(source, args.question, client, args.env_file), ensure_ascii=False, indent=2))
    finally:
        client.close()


if __name__ == "__main__":
    main()

