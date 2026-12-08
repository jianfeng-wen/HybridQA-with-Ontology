import argparse
from pathlib import Path
import json
import shutil
import yaml
from dotenv import dotenv_values
from .backend import ModelClient
from .function_library import answer_with_function, load_validated_function, run_function
from .frozen_runtime import run_cli as answer_frozen
from .hybrid_retrieval import build_vectors, HybridRetriever
from .schema_workflow import run as draft_schema
from .scoped_review import run as scoped_review
from .sales_pilot import run as sales_pilot
from .table_interpretation import interpret as interpret_tables, build as build_interpreted
from .qa_operators import execute as query_observations
from .query_planner import run as answer_observations
from .observation_retrieval import candidate_graph, rank
from .list_retrieval import enumerate_candidates, listing_graph, listing_requested
from .schema_workflow import digest
from .semantic_linking import run as semantic_link
from .review import make_packets, validate_file
from .dependencies import sync
from .alignment import analyze
from .data import prepare
from .ontology import build_index, search


def main():
    parser = argparse.ArgumentParser(description="FIBO hybrid pipeline foundation tools")
    parser.add_argument("command", choices=["check", "prepare", "index", "search", "analyze", "sync-deps", "review-packets", "validate-review", "link-sources", "draft-schema", "build-vectors", "hybrid-search", "hybrid-concepts", "review-scopes", "build-sales-pilot", "interpret-tables", "build-interpreted", "query-observations", "answer-observations", "run-function", "answer-frozen"])
    parser.add_argument("--release")
    parser.add_argument("--function-registry")
    parser.add_argument("--function-name",default="category_share_same_period")
    parser.add_argument("--query-file")
    parser.add_argument("--observations")
    parser.add_argument("--fibo-observation-index")
    parser.add_argument("--candidate-limit", type=int)
    parser.add_argument("--cohort", choices=["development","evaluation"], default="development")
    parser.add_argument("--schema")
    parser.add_argument("--profile")
    parser.add_argument("--pilot-dir")
    parser.add_argument("--config", default="configs/default.yaml")
    parser.add_argument("--split", choices=["train", "dev", "test", "test_gold"], default="train")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--output")
    parser.add_argument("--index")
    parser.add_argument("--query")
    parser.add_argument("--sources")
    parser.add_argument("--catalog")
    parser.add_argument("--analysis-dir")
    parser.add_argument("--packets")
    parser.add_argument("--decisions")
    parser.add_argument("--env-file")
    parser.add_argument("--semantic-dir")
    parser.add_argument("--concept-limit", type=int, default=30)
    parser.add_argument("--role", default="metric")
    parser.add_argument("--target-kind", choices=["class","object_property","data_property"])
    parser.add_argument("--vectors")
    parser.add_argument("--concepts")
    parser.add_argument("--retrieval-mode", choices=["lexical","hybrid"], default="lexical")
    args = parser.parse_args()
    config_path = Path(args.config).resolve()
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    paths = config["paths"]
    base = Path(paths["output"])
    if not base.is_absolute(): base = config_path.parent.parent / base
    index = Path(args.index) if args.index else base / paths.get("ontology_index", "fibo_index.json")
    if args.command == "answer-frozen":
        if not args.release or not args.query or bool(args.observations) == bool(args.sources):
            parser.error("answer-frozen requires --release, --query and exactly one of --observations or --sources")
        result = answer_frozen(args.release,args.query,args.env_file or config_path.parent.parent / ".env",
                              args.observations,args.sources)
    elif args.command == "run-function":
        if not args.observations or not args.function_registry or bool(args.query) == bool(args.query_file):
            parser.error("run-function requires --observations, --function-registry and exactly one of --query or --query-file")
        definition = load_validated_function(args.function_registry,args.function_name)
        observations = json.loads(Path(args.observations).read_text(encoding="utf-8"))
        if args.query_file:
            arguments = json.loads(Path(args.query_file).read_text(encoding="utf-8"))
            result = run_function(observations,definition,arguments)
        else:
            client = ModelClient(dotenv_values(args.env_file or config_path.parent.parent / ".env"))
            try:
                result = answer_with_function(observations,args.query,client,definition)
            finally:
                client.close()
    elif args.command == "answer-observations":
        if not args.query or not args.observations:
            parser.error("answer-observations requires --query and --observations")
        observations = json.loads(Path(args.observations).read_text(encoding="utf-8"))
        candidates = None
        if args.candidate_limit is not None or args.fibo_observation_index or listing_requested(args.query):
            limit = args.candidate_limit if args.candidate_limit is not None else 8
            if limit < 1:
                parser.error("--candidate-limit must be positive")
            refs = None
            if args.fibo_observation_index:
                entries = json.loads(Path(args.fibo_observation_index).read_text(encoding="utf-8"))
                matches = [entry for entry in entries.values() if entry["context_id"] == observations["context_id"]]
                if len(matches) != 1 or matches[0]["graph_sha256"] != digest(observations):
                    parser.error("FIBO observation index does not match this graph")
                refs = matches[0]["dimensions"]
            if listing_requested(args.query):
                candidates, listing = enumerate_candidates(observations,args.query,refs,limit)
                observations = listing_graph(observations,candidates,listing)
            else:
                candidates = rank(observations,args.query,refs,limit)
                observations = candidate_graph(observations,candidates)
        result = answer_observations(observations, args.query, args.env_file or config_path.parent.parent / ".env")
        if candidates is not None:
            result["candidates"] = candidates
    elif args.command == "query-observations":
        if not args.query_file or not args.observations:
            parser.error("query-observations requires --query-file and --observations")
        observations = json.loads(Path(args.observations).read_text(encoding="utf-8"))
        query = json.loads(Path(args.query_file).read_text(encoding="utf-8"))
        result = query_observations(observations, query)
    elif args.command == "interpret-tables":
        result = interpret_tables(args.sources or base / "prepared/train/sources.jsonl", args.profile or config_path.parent / "table_pilot.json", args.cohort, args.output or base / "table_interpretation" / args.cohort, args.env_file or config_path.parent.parent / ".env")
    elif args.command == "build-interpreted":
        result = build_interpreted(args.analysis_dir or base / "table_interpretation" / args.cohort, args.schema or base / "schema_hybrid_pilot/schema.json", args.output or base / "interpreted_graphs" / args.cohort)
    elif args.command == "build-sales-pilot":
        result = sales_pilot(args.profile or config_path.parent / "sales_pilot.json", args.pilot_dir or base / "schema_hybrid_pilot", args.decisions or base / "scoped_review/scoped_review.json", args.output or base / "sales_pilot")
    elif args.command == "review-scopes":
        result = scoped_review(args.pilot_dir or base / "schema_hybrid_pilot", args.output or base / "scoped_review", args.env_file or config_path.parent.parent / ".env")
    elif args.command == "build-vectors":
        result = build_vectors(index,args.output or base / "hybrid_vectors",config_path.parent.parent / "data/models")
    elif args.command in {"hybrid-search","hybrid-concepts"}:
        retriever=HybridRetriever(index,args.vectors or base / "hybrid_vectors",config_path.parent.parent / "data/models")
        if args.command=="hybrid-search":
            if not args.query:parser.error("hybrid-search requires --query")
            item={"label":args.query,"semantic_role":args.role}
            if args.target_kind:item["target_kind"]=args.target_kind
            result=retriever.retrieve(item,args.limit or 20)
        else:
            concepts=json.loads(Path(args.concepts or base / "schema_pilot/concepts.json").read_text(encoding="utf-8"))
            result=[{"concept_id":c["concept_id"],"label":c["label"],**retriever.retrieve(c,args.limit or 20)} for c in concepts]
            output=Path(args.output or base / "hybrid_retrieval/concepts_candidates.json")
            if output.exists():raise FileExistsError("Use a new output file")
            output.parent.mkdir(parents=True,exist_ok=True)
            output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
            result={"concepts":len(result),"output":str(output),"status":"candidates only; no schema updates"}
    elif args.command == "draft-schema":
        result = draft_schema(args.semantic_dir or base / "role_eval" / "v2", index, args.output or base / "schema_pilot", args.env_file or config_path.parent.parent / ".env", config["ontology"]["namespace"], args.concept_limit, args.retrieval_mode, args.vectors or base / "hybrid_vectors", config_path.parent.parent / "data/models")
    elif args.command == "link-sources":
        result = semantic_link(args.sources or base / "prepared" / args.split / "sources.jsonl", args.output or base / "semantic_links" / args.split, args.env_file or config_path.parent.parent / ".env", args.limit if args.limit is not None else 3)
    elif args.command == "review-packets":
        result = make_packets(args.analysis_dir or base / "analysis" / args.split, args.output or base / "review" / args.split, args.limit if args.limit is not None else 20)
    elif args.command == "validate-review":
        if not args.packets or not args.decisions or not args.output: parser.error("validate-review requires --packets --decisions --output")
        result = validate_file(args.packets, args.decisions, args.output)
    elif args.command == "sync-deps":
        result = sync(paths["fibo"], paths["fibo_entry"], args.output or base / "dependencies")
    elif args.command == "analyze":
        result = analyze(args.sources or base / "prepared" / args.split / "sources.jsonl", index, args.output or base / "analysis" / args.split, args.limit if args.limit is not None else 50)
    elif args.command == "prepare":
        result = prepare(paths["tatqa"], args.output or base / "prepared", args.split, args.limit)
    elif args.command == "index":
        result = build_index(paths["fibo"], paths["fibo_entry"], args.output or index, args.catalog or (base / "dependencies" / "catalog-v001.xml" if (base / "dependencies" / "catalog-v001.xml").is_file() else None))
    elif args.command == "search":
        if not args.query: parser.error("search requires --query")
        result = search(index, args.query, args.limit or 10)
    else:
        train = Path(paths["tatqa"]) / "tatqa_dataset_train.json"
        entry = Path(paths["fibo"]) / paths["fibo_entry"]
        if not train.is_file() or not entry.is_file(): raise SystemExit("Missing configured data")
        result = {"train_contexts": len(json.loads(train.read_text(encoding="utf-8"))), "fibo_entry_exists": True, "java": shutil.which("java"), "pipeline_status": "data preparation and local ontology index implemented; remaining stages pending"}
    print(json.dumps(result, ensure_ascii=False, indent=2))

if __name__ == "__main__": main()
