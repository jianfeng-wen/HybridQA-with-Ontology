"""Rebuild the fixed validation inputs and recover an explicit years unit if needed."""
import json
from pathlib import Path

from evaluate_frozen import paths, write_jsonl
from fibo_hybridqa.data import adapt_context
from fibo_hybridqa.sales_pilot import read, save
from fibo_hybridqa import table_interpretation as interpreter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/fibo_qa_validation"


def main():
    manifest = read(ROOT/"configs/fibo_qa_validation_cases.json")
    contexts = set(manifest["tables"].values())
    sources = [adapt_context(row,"dev")[0] for row in read(paths()[0])
               if f"dev:{row['table']['uid']}" in contexts]
    assert {r["context_id"] for r in sources} == contexts
    OUT.mkdir(parents=True,exist_ok=True)
    source_path = OUT/"sources.jsonl"
    profile = OUT/"construction_profile.json"
    write_jsonl(source_path,sources)
    save(profile,{"evaluation":[r["context_id"] for r in sources]})
    output = OUT/"interpretation"
    summary = interpreter.interpret(source_path,profile,"evaluation",output,ROOT/".env")
    retry = [r["context_id"] for r in summary["results"] if r["status"]=="failed"
             and "Unit requires unit_kind" in r.get("validation_detail","")]
    if retry:
        initial_failures = [r for r in summary["results"] if r["status"]=="failed"]
        save(OUT/"construction_recovery.json", {"initial_failures":initial_failures,"retried_contexts":retry,
             "prompt_addition":"When the source gives a useful life in years, its unit_kind is count, label years and scale 1. "
                              "For a table of acquired assets without a date, use an evidence-backed acquisition period label without adding a date."})
        retry_profile = OUT/"recovery_profile.json"
        save(retry_profile,{"evaluation":retry})
        instruction = read(OUT/"construction_recovery.json")["prompt_addition"]
        original_prompt = interpreter.PROMPT
        try:
            interpreter.PROMPT += "\n" + instruction
            recovered = interpreter.interpret(source_path,retry_profile,"evaluation",output/"recovery",ROOT/".env")
        finally:
            interpreter.PROMPT = original_prompt
        fixed = {row["context_id"]:{**row,"file":str(Path("recovery")/row["file"])}
                 for row in recovered["results"] if row["status"]=="success"}
        summary["results"] = [fixed.get(row["context_id"],row) for row in summary["results"]]
        save(output/"summary.json",summary)
        (OUT/"graphs/recovery").mkdir(parents=True,exist_ok=True)
    print(json.dumps(interpreter.build(output,ROOT/"outputs/schema_hybrid_pilot/schema.json",OUT/"graphs"),
                     ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

