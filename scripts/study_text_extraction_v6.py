"""Compare focused text extraction and the existing Build on fixed training passages."""

import argparse
from copy import deepcopy
from pathlib import Path

from experiment_data_hybridqa_v1 import PREPARED, lines, read, role_environment, sha
from run_hybridqa_function_v6 import PROMPTS, ModelClient, build_graph

from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa import text_episodes_v6 as episodes
from fibo_hybridqa import text_extraction_v6 as text
from fibo_hybridqa.text_extraction_v6 import extract


def run(out, design, baseline, guided=False, *, pages):
    if baseline and guided:
        raise ValueError("Baseline and episode guidance are separate modes")
    schema = read(design)["schema"]
    files = read(PREPARED / "selection_manifest.json")["splits"]["train"]["file_hashes"]
    for name in ("questions.jsonl", "sources.jsonl"):
        if sha(PREPARED / "train" / name) != files[name]:
            raise ValueError("Changed training data")
    sources = {x["context_id"]: x for x in lines(PREPARED / "train/sources.jsonl")}
    qs = lines(PREPARED / "train/questions.jsonl")
    pages = {int(k): v for k, v in pages.items()}
    if not pages or any(
        n < 1
        or n > len(qs)
        or not isinstance(v, list)
        or not v
        or len(v) != len(set(v))
        or not all(isinstance(x, str) for x in v)
        for n, v in pages.items()
    ):
        raise ValueError("Supply distinct nonempty page lists for valid training indices")
    out.mkdir(parents=True, exist_ok=False)
    client = ModelClient(role_environment("main"))
    summary = {}
    try:
        s.save(
            out / "manifest.json",
            {
                "schema": s.digest(schema),
                "code": sha(Path(__file__)),
                "extractor_code": sha(Path(text.__file__)),
                "model": client.env["OPENAI_MODEL"],
                "pages": pages,
                "baseline": baseline,
                "guided": guided,
                "episode_code": sha(Path(episodes.__file__)),
            },
        )
        for n, wikis in pages.items():
            src = deepcopy(sources[qs[n - 1]["context_id"]])
            src["paragraphs"] = [p for p in src["paragraphs"] if p.get("wiki_id") in wikis]
            if sorted(p["wiki_id"] for p in src["paragraphs"]) != sorted(wikis):
                raise ValueError("Expected exactly the declared pages")
            folder = out / str(n)
            if baseline:
                g, _key, units = build_graph(
                    client, (PROMPTS / "build.md").read_text(encoding="utf8"), src, schema, folder / "cache"
                )
                s.save(folder / "graph.json", g)
                s.save(folder / "units.json", units)
                summary[n] = {
                    "entities": len(g["entities"]),
                    "facts": len(g["object_facts"]) + len(g["data_facts"]),
                    "issues": g.get("issues", []),
                }
            else:
                results = []
                for i, page in enumerate(src["paragraphs"]):
                    try:
                        extractor = episodes.extract if guided else extract
                        result = extractor(client, schema, src, page["id"], folder / str(i))
                        results.append(
                            {
                                "page": page["wiki_id"],
                                "counts": result["sentence_claim_counts"],
                                "review": result["review"],
                            }
                        )
                    except s.ModelResponseValidationError as exc:
                        results.append({"page": page["wiki_id"], "rejected": str(exc)[:500]})
                summary[n] = results
            s.save(out / "summary.json", summary)
            print(n, summary[n], flush=True)
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--guided", action="store_true")
    parser.add_argument(
        "--pages", type=Path, required=True, help="JSON selection or a previous manifest containing pages"
    )
    args = parser.parse_args()
    selection = read(args.pages)
    run(args.output, args.design, args.baseline, args.guided, pages=selection.get("pages", selection))
