"""Zero-model preflight for the v7 source chunk planner and coverage audit."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiment_data_hybridqa_v1 import ROOT, load_inputs
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.source_chunk_v7 import chunk_coverage, plan_source_chunks


def _strings(source):
    return [
        cell.get("raw_text", "")
        for cell in source["table"]["cells"]
    ] + [paragraph.get("text", "") for paragraph in source["paragraphs"]]


def _chunk_stats(source, settings):
    chunks = plan_source_chunks(source, **settings)
    coverage = chunk_coverage(source, chunks)
    kinds = Counter(chunk["kind"] for chunk in chunks)
    return {
        "chunks": chunks,
        "coverage": coverage,
        "chunk_count": len(chunks),
        "kind_counts": dict(sorted(kinds.items())),
        "max_chunk_chars": max((chunk["char_count"] for chunk in chunks), default=0),
        "source_chars": sum(len(value) for value in _strings(source)),
    }


def _term_hits(chunks, terms):
    result = {}
    for term in terms:
        needle = term.casefold()
        chunk_ids = []
        for chunk in chunks:
            text = "\n".join(_strings(chunk["source"])).casefold()
            if needle in text:
                chunk_ids.append(chunk["chunk_id"])
        result[term] = {"found": bool(chunk_ids), "chunk_ids": chunk_ids}
    return result


def probe(split, settings, focus, terms):
    sources, questions, _, _ = load_inputs(split)
    by_source = {}
    question_rows = []
    for index, question in enumerate(questions, 1):
        source = sources[question["context_id"]]
        if source["context_id"] not in by_source:
            by_source[source["context_id"]] = _chunk_stats(source, settings)
        row = {
            "index": index,
            "question_id": question["id"],
            "context_id": question["context_id"],
            "question": question["question"],
            **{
                key: by_source[source["context_id"]][key]
                for key in (
                    "chunk_count",
                    "kind_counts",
                    "max_chunk_chars",
                    "source_chars",
                    "coverage",
                )
            },
        }
        if index in focus:
            stats = by_source[source["context_id"]]
            row["chunks"] = stats["chunks"]
            row["term_hits"] = _term_hits(stats["chunks"], terms)
        question_rows.append(row)
    incomplete = [
        row for row in question_rows if not row["coverage"]["complete"]
    ]
    return {
        "version": "chunked-build-probe-v7",
        "split": split,
        "settings": settings,
        "sources": len(by_source),
        "questions": len(question_rows),
        "chunk_count": sum(row["chunk_count"] for row in by_source.values()),
        "coverage_complete": not incomplete,
        "incomplete": incomplete,
        "questions_detail": question_rows,
        "interpretation": (
            "This verifies deterministic source planning and cell/passage coverage only; "
            "it does not invoke a model or assert extracted fact quality."
        ),
    }


def main():
    parser = ArgumentParser()
    parser.add_argument("--split", choices=["train", "test", "both"], default="both")
    parser.add_argument("--rows", type=int, default=3)
    parser.add_argument("--max-chars", type=int, default=8000)
    parser.add_argument("--passage-max-chars", type=int, default=6000)
    parser.add_argument("--overlap", type=int, default=256)
    parser.add_argument("--focus", type=int, nargs="+", default=[7, 33, 35])
    parser.add_argument("--term", action="append", default=[])
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "outputs/v7_chunked_build_probe_35_15.json",
    )
    args = parser.parse_args()
    settings = {
        "rows_per_chunk": args.rows,
        "max_chars": args.max_chars,
        "passage_max_chars": args.passage_max_chars,
        "overlap": args.overlap,
    }
    splits = ["train", "test"] if args.split == "both" else [args.split]
    result = {
        "version": "chunked-build-probe-v7",
        "splits": {},
        "settings": settings,
        "focus": args.focus,
        "terms": args.term,
    }
    for split in splits:
        result["splits"][split] = probe(
            split, settings, set(args.focus), args.term
        )
    result["coverage_complete"] = all(
        value["coverage_complete"] for value in result["splits"].values()
    )
    s.save(args.output, result)
    print(
        json.dumps(
            {
                "output": str(args.output),
                "coverage_complete": result["coverage_complete"],
                "splits": {
                    name: {
                        "sources": value["sources"],
                        "questions": value["questions"],
                        "chunks": value["chunk_count"],
                    }
                    for name, value in result["splits"].items()
                },
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
