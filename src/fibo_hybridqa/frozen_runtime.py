"""Load a pinned inference release and route each plan to its checked executor."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from dotenv import dotenv_values

from .backend import ModelClient
from .function_library import load_validated_function, run_function
from .list_retrieval import enumerate_candidates, listing_graph, listing_requested
from .observation_retrieval import candidate_graph, rank
from .qa_operators import execute
from .query_planner import PROMPT, answer_question
from .schema_workflow import digest
from .semantic_linking import payload
from .table_interpretation import build_record, interpret
from .text_evidence import select_span

ROOT = Path(__file__).resolve().parents[2]
FUNCTION = "category_share_same_period"
ROUTING_GUIDANCE = """
Use share for an explicit proportion of category members over a stated total, with numerator selectors
before the total selector. When the asked-for observations exist, submit their selectors even if the
catalog has no partition: deterministic execution will verify membership and explain any missing evidence.
Do not use a plain ratio for a part-of-total question. Use ratio for quotients between independent metrics.
Existing table-only values, cross-year growth, and explicit footnote wording use their normal operations.
"""


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def model_signature(env):
    keys = ("OPENAI_MODEL","OPENAI_BASE_URL","LLM_PROTOCOL","LLM_MAX_TOKENS","LLM_THINKING")
    return digest({key:env.get(key) for key in keys})


class Runtime:
    def __init__(self, release_path, env):
        self.manifest = json.loads(Path(release_path).read_text(encoding="utf-8"))
        if self.manifest["format_version"] != 1 or self.manifest["model_configuration_sha256"] != model_signature(env):
            raise ValueError("Release model configuration mismatch")
        for relative, expected in self.manifest["files"].items():
            if sha(ROOT/relative) != expected:
                raise ValueError(f"Frozen release file changed: {relative}")
        for relative in self.manifest["resources"].values():
            if relative not in self.manifest["files"]:
                raise ValueError("Unpinned release resource")
        files = self.manifest["resources"]
        self.definition = load_validated_function(ROOT/files["registry"],FUNCTION)
        self.fibo_index = json.loads((ROOT/files["fibo_observations"]).read_text(encoding="utf-8"))
        self.schema = json.loads((ROOT/files["schema"]).read_text(encoding="utf-8"))
        self.release_id = digest(self.manifest)

    def answer(self, graph, question, client):
        matches = [entry for entry in self.fibo_index.values()
                   if entry["context_id"]==graph["context_id"] and entry["graph_sha256"]==digest(graph)]
        references = matches[0]["dimensions"] if matches else None
        candidates = None
        if listing_requested(question):
            candidates, listing = enumerate_candidates(graph,question,references,self.manifest["top_k"])
            graph = listing_graph(graph,candidates,listing)
        elif references:
            candidates = rank(graph,question,references,self.manifest["top_k"],include_evidence=True)
            graph = candidate_graph(graph,candidates)

        def route(observations,query):
            if query.operation == "share" and len(query.selectors) >= 2 and query.value_mode == "normalized" and query.presentation == "signed":
                selectors = [s.model_dump(exclude_none=True) for s in query.selectors]
                maturity = [part for part in observations.get("partitions",[]) if part["kind"]=="debt_maturity"]
                if maturity:
                    lookups = [execute(observations,{"operation":"lookup","selectors":[s]}) for s in selectors]
                    if all(item["answer"] for item in lookups):
                        ids = [item["operands"][0]["id"] for item in lookups]
                        if any(p["whole"]==ids[-1] and set(ids[:-1])<=set(p["members"]) for p in maturity):
                            return native(observations,query)
                return {"route":"registered_function",**run_function(observations,self.definition,
                              {"members":selectors[:-1],"whole":selectors[-1]})}
            return native(observations,query)

        def native(observations,query):
            result = execute(observations,query,text_resolver=lambda row:select_span(question,row,client))
            return {"route":"native_operator",**result}

        if not graph["observations"]:
            result = {"question":question,"context_id":graph["context_id"],"plan":None,"execution":None,
                      "failure":{"stage":"construction","code":"graph_empty"}}
        else:
            result = answer_question(graph,question,client,planner_prompt=PROMPT+ROUTING_GUIDANCE,
                                     query_executor=route)
        return {**result,"release_id":self.release_id,"used_fibo_index":bool(references),
                "candidate_cells":[c["cell_id"] for c in candidates] if candidates is not None else None}

    def answer_source(self, source, question, client, env_file):
        clean = payload(source)
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            raw = folder/"sources.jsonl"
            profile = folder/"profile.json"
            raw.write_text(json.dumps(clean,ensure_ascii=False)+"\n",encoding="utf-8")
            profile.write_text(json.dumps({"evaluation":[clean["context_id"]]}),encoding="utf-8")
            output = folder/"interpretation"
            summary = interpret(raw,profile,"evaluation",output,env_file)
            row, = summary["results"]
            if row["status"] != "success":
                return {"question":question,"context_id":clean["context_id"],"release_id":self.release_id,
                        "execution":None,"failure":{"stage":"construction","code":"interpretation_unavailable"},
                        "construction":row}
            record = json.loads((output/row["file"]).read_text(encoding="utf-8"))
            obs, issues, _ = build_record(record,self.schema)
            graph = {"context_id":row["context_id"],"observations":obs,
                     "dimensions":record["interpretation"]["dimensions"]+issues["inferred_units"]+issues["text_metrics"],
                     "decompositions":issues["decompositions"],"partitions":issues["partitions"]}
            return {**self.answer(graph,question,client),"construction":issues}


def run_cli(release, question, env_file, observations=None, source_path=None):
    env = dotenv_values(env_file)
    runtime = Runtime(release,env)
    client = ModelClient(env)
    try:
        if observations:
            graph = json.loads(Path(observations).read_text(encoding="utf-8"))
            return runtime.answer(graph,question,client)
        return runtime.answer_source(json.loads(Path(source_path).read_text(encoding="utf-8")),question,client,env_file)
    finally:
        client.close()

