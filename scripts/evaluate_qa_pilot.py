"""Evaluate structured plans after construction, using references only at scoring time."""
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from fibo_hybridqa.qa_operators import execute
from fibo_hybridqa.sales_pilot import read, save

ROOT = Path(__file__).resolve().parents[1]


def score(result, expected):
    if "failure_code" in expected:
        return (result["failure"] or {}).get("code") == expected["failure_code"]
    answer = result["answer"]
    if not answer or answer["kind"] != expected["kind"]:
        return False
    if answer["kind"] == "text":
        return " ".join(answer["value"].split()) == " ".join(expected["value"].split())
    return abs(Decimal(answer["value"]) - Decimal(expected["value"])) <= Decimal(expected.get("tolerance", "0"))


def main():
    output = ROOT / "outputs/qa_pilot"
    cases = read(ROOT / "configs/qa_pilot_cases.json")
    sources = ROOT / "outputs/prepared/train"
    ids = {case["question_id"] for case in cases if "question_id" in case}
    def records(name):
        with (sources / name).open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if row["id"] in ids:
                    yield row
    questions = {q["id"]:q for q in records("questions.jsonl")}
    gold = {g["id"]:g["annotations"] for g in records("supervision.jsonl")}
    traces = []
    graphs = {}
    for case in cases:
        path = case["graph"]
        if path not in graphs:
            graphs[path] = read(ROOT / path)
        graph = graphs[path]
        result = execute(graph, case["query"])
        expected = case.get("expected")
        question = case.get("question")
        if "question_id" in case:
            qid = case["question_id"]
            assert graph["context_id"] == questions[qid]["context_id"]
            question = questions[qid]["question"]
            answer, scale = gold[qid]["answer"], gold[qid]["scale"]
            answer = answer[0] if isinstance(answer,list) and len(answer)==1 else answer
            factor = {"":1,"thousand":1000,"million":1000000,"billion":1000000000,"percent":Decimal("0.01")}[scale]
            numeric = Decimal(str(answer).strip().replace("$","").replace(",",""))
            expected = {"kind":"numeric","value":str(numeric*factor),
                        "tolerance":str(Decimal("0.00005") if scale=="percent" else 0)}
        source_issues = []
        if "probe_cell" in case:
            issues = read((ROOT / path).with_name("issues.json"))["issues"]
            source_issues = [i for i in issues if i["cell_id"] == case["probe_cell"]]
        traces.append({"case_id":case["id"],"group":case["group"],"question":question,
                      "question_id":case.get("question_id"),"graph":path,"expected":expected,
                      **result,"source_issues":source_issues,"matched_reference":score(result,expected)})
    with (output / "traces.jsonl").open("w",encoding="utf-8") as stream:
        for row in traces:
            stream.write(json.dumps(row,ensure_ascii=False) + "\n")
    groups = {}
    for name in sorted({row["group"] for row in traces}):
        rows = [row for row in traces if row["group"]==name]
        groups[name] = {"cases":len(rows),"answered":sum(row["status"]=="answered" for row in rows),
                        "matched_reference":sum(row["matched_reference"] for row in rows),
                        "failures_by_code":dict(Counter(row["failure"]["code"] for row in rows if row["failure"])),
                        "mismatch_cases":[row["case_id"] for row in rows if not row["matched_reference"]]}
    report = {"groups":groups,"scope":"Manually authored structured selectors using observed graph labels; selected TAT-QA train questions, with official answers used after execution. Controls score expected rejection. This is a pilot, not official QA EM/F1."}
    save(output/"evaluation.json",report)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()

