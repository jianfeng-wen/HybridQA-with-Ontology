"""Re-run the exact frozen cohort under the current numeric and construction rules."""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import shutil

import evaluate_frozen as frozen
from fibo_hybridqa.qa_operators import execute
from fibo_hybridqa.sales_pilot import read, save

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "outputs/frozen_dev"
OUT = ROOT / "outputs/frozen_dev_numeric_revision"
TARGETS = {
    "6ce427fa": ("share",["r2c3","r2c4","r2c1"]),
    "ff90c9d7": ("ratio",["r6c1","r3c1"]),
    "263d03ec": ("share",["r7c2","r9c2"]),
    "65581c66": ("mean",["r3c1","r3c2"]),
}


def rounded_match(answer, reference):
    """Supplement the frozen score with two-place display for unscaled ratios."""
    if not answer or answer.get("unit") != "ratio" or reference["gold_scale"]:
        return False
    gold = reference["gold_answer"]
    if not isinstance(gold, (float,int)):
        return False
    rounded = Decimal(answer["value"]).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    return rounded == Decimal(str(gold))


def main():
    original = read(BASELINE/"frozen_sample.json")
    OUT.mkdir(parents=True,exist_ok=True)
    shutil.copytree(BASELINE/"interpretation/cache",OUT/"interpretation/cache",dirs_exist_ok=True)
    frozen.OUT = OUT
    save(OUT/"frozen_sample.json",{**original,"code_sha256":frozen.fingerprints(),
                                  "baseline_sample_sha256":frozen.sha(BASELINE/"frozen_sample.json"),
                                  "revision_runner_sha256":frozen.sha(Path(__file__))})
    frozen.run()
    reports = read(OUT/"graphs/summary.json")["results"]
    folders = {r["context_id"]:r["folder"] for r in reports if r["status"]=="success"}
    old = {arm:{t["question_id"]:t for t in frozen.jsonl(BASELINE/f"{arm}_traces.jsonl")}
           for arm in ("table","table_text")}
    manual = []
    changes = []
    for arm in old:
        for row in frozen.jsonl(OUT/f"{arm}_traces.jsonl"):
            qid = row["question_id"]
            previous = old[arm][qid]
            execution = row["execution"] or {}
            new_answer = execution.get("answer")
            changes.append({"question_id":qid,"question":row["question"],"arm":arm,
                            "baseline_match":previous["answer_match"],"revision_match":row["answer_match"],
                            "ratio_display_match":rounded_match(new_answer,row),
                            "baseline_failure":previous["failure"],"revision_failure":row["failure"],
                            "baseline_answer":(previous["execution"] or {}).get("answer"),
                            "revision_answer":new_answer,"gold_answer":row["gold_answer"],"gold_scale":row["gold_scale"]})
            if arm != "table_text" or (previous["failure"] or {}).get("code") != "unsupported_operation":
                continue
            prefix = qid.split(":")[1][:8]
            target = TARGETS.get(prefix)
            if target is None and "assets to total liabilities" in row["question"]:
                target = ("ratio",["r9c1","r17c1"])
            if target is None:
                raise ValueError(f"Unmapped legacy unsupported case {qid}")
            operation, cells = target
            graph = read(OUT/"graphs"/folders[row["context_id"]]/"observations.json")
            dimensions = {d["id"]:d["label"] for d in graph["dimensions"]}
            observations = {o["cell_id"]:o for o in graph["observations"]}
            selectors = [{k:dimensions[ids[0]] for k,ids in observations[cell]["bindings"].items() if len(ids)==1}
                         for cell in cells]
            result = execute(graph,{"operation":operation,"selectors":selectors})
            chosen = [o["cell_id"] for o in result["operands"]]
            saved = {"question_id":qid,"question":row["question"],"reference_cells":cells,
                     "evidence_match":chosen==cells,"strict_match":frozen.score(result["answer"],
                         {"answer":row["gold_answer"],"scale":row["gold_scale"]}),
                     "ratio_display_match":rounded_match(result["answer"],row),
                     "execution":result}
            manual.append(saved)
    groups = {}
    for arm in old:
        rows = [r for r in changes if r["arm"]==arm]
        groups[arm] = {**dict(Counter(
            "both" if r["baseline_match"] and r["revision_match"] else
            "gained" if r["revision_match"] else "lost" if r["baseline_match"] else "neither"
            for r in rows)), "strict_score":sum(r["revision_match"] for r in rows),
            "score_with_ratio_display":sum(r["revision_match"] or r["ratio_display_match"] for r in rows)}
    save(OUT/"comparison.json",{"groups":groups,"items":changes})
    save(OUT/"manual_numeric_checks.json",{"items":manual})
    print(groups)
    print([(row["question_id"], row["strict_match"], row["ratio_display_match"]) for row in manual])


if __name__ == "__main__":
    main()

