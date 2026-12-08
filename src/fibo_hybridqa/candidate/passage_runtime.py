"""Extend the integrated candidate with a guarded source-paragraph route."""
import argparse
import json
from pathlib import Path
import re

from dotenv import dotenv_values

from ..backend import ModelClient
from ..list_retrieval import listing_requested
from ..semantic_linking import payload
from .paragraph_evidence import answer_paragraphs
from .runtime import CandidateRuntime

VERSION = "integrated-paragraph-candidate-v2"
SOURCE_FAILURES = {"graph_empty", "interpretation_unavailable", "insufficient_information",
                   "no_matching_observation", "ambiguous_observation", "no_linked_candidate",
                   "insufficient_text_evidence", "text_scope_not_direct", "missing_text_link"}
# A failed arithmetic plan must not silently turn into a passage answer. This also covers obvious
# computation requests for which the graph planner abstained before it could provide an operation.
COMPUTATION = re.compile(r"\b(?:calculate|compute|sum|average|mean|difference|percentage change|growth rate|"
                         r"how many more|how much more|how much less|increased by how much|decreased by how much)\b", re.I)
EXPLANATION = re.compile(r"\b(?:why|what caused|reason for|how is .+ calculated|what formula)\b", re.I)


def should_try_paragraphs(prior, question):
    failure = prior.get("failure") or {}
    if failure.get("code") not in SOURCE_FAILURES or (prior.get("execution") or {}).get("answer"):
        return False
    query = (prior.get("plan") or {}).get("query") or {}
    if query.get("operation") not in {None, "lookup", "text"} or listing_requested(question):
        return False
    return not COMPUTATION.search(question) or bool(EXPLANATION.search(question))


class ParagraphRuntime(CandidateRuntime):
    def extend_with_paragraphs(self, prior, source, question, client):
        result = {**prior, "candidate_version": VERSION}
        if not source["paragraphs"] or not should_try_paragraphs(prior, question):
            return result
        passage = answer_paragraphs(question, source, client)
        if passage["failure"]:
            return {**result, "paragraph_attempt": passage}
        return {**result, "execution": passage, "failure": None,
                "graph_attempt": {"failure": prior.get("failure"), "execution": prior.get("execution")}}

    def answer_candidate(self, graph, source, question, client):
        prior = super().answer_candidate(graph, source, question, client)
        return self.extend_with_paragraphs(prior, payload(source), question, client)

    def answer_source(self, source, question, client, env_file):
        prior = super().answer_source(source, question, client, env_file)
        if (prior.get("failure") or {}).get("code") == "interpretation_unavailable":
            return self.extend_with_paragraphs(prior, payload(source), question, client)
        return prior

    def answer_paragraph_only(self, source, question, client):
        clean = payload(source)
        trace = answer_paragraphs(question, clean, client)
        return {"question": question, "context_id": clean["context_id"], "release_id": self.release_id,
                "candidate_version": VERSION, "plan": None, "execution": trace, "failure": trace["failure"]}


def main(runtime_type=ParagraphRuntime):
    parser = argparse.ArgumentParser()
    for field in ("release", "source", "question"):
        parser.add_argument(f"--{field}", required=True)
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--paragraph-only", action="store_true")
    args = parser.parse_args()
    env = dotenv_values(args.env_file)
    runtime = runtime_type(args.release, env)
    client = ModelClient(env)
    try:
        source = json.loads(Path(args.source).read_text(encoding="utf-8"))
        result = (runtime.answer_paragraph_only(source, args.question, client) if args.paragraph_only
                  else runtime.answer_source(source, args.question, client, args.env_file))
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        client.close()


if __name__ == "__main__":
    main()

