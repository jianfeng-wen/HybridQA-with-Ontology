"""Mechanical audit of chunk-local extraction and deterministic merge provenance."""
from collections import Counter


def _item_source_ids(item):
    return {
        evidence["source_id"]
        for evidence in item.get("evidence", [])
        if isinstance(evidence, dict) and evidence.get("source_id")
    }


def _graph_source_ids(graph):
    return {
        source_id
        for kind in ("entities", "object_facts", "data_facts")
        for item in graph.get(kind, [])
        for source_id in _item_source_ids(item)
    }


def _quarantined_source_ids(graph):
    return {
        source_id
        for item in graph.get("quarantined", [])
        if isinstance(item, dict)
        for source_id in _item_source_ids(item)
    }


def _row_cell_ids(source):
    headers = set(source["table"].get("header_rows", [0]))
    rows = {}
    for cell in source["table"]["cells"]:
        if cell["row"] in headers or not cell.get("raw_text", "").strip():
            continue
        rows.setdefault(cell["row"], set()).add(cell["id"])
    return rows


def _issue_mentions(issues, values):
    text = "\n".join(str(issue) for issue in issues).casefold()
    needles = {
        str(value).strip().casefold()
        for value in values
        if len(str(value).strip()) >= 2
    }
    return any(needle in text for needle in needles)


def _merge_conflict_issue(conflict):
    return (
        "Merge conflict in "
        + str(conflict.get("kind"))
        + " "
        + str(conflict.get("item_id"))
        + " from chunk "
        + str(conflict.get("chunk_id"))
    )


def _audit_row_coverage(chunks, chunk_graphs):
    records = []
    for chunk, graph in zip(chunks, chunk_graphs):
        rows = _row_cell_ids(chunk["source"])
        cell_text = {
            cell["id"]: cell.get("raw_text", "")
            for cell in chunk["source"]["table"]["cells"]
        }
        entity_ids = _graph_source_ids(graph)
        fact_ids = {
            source_id
            for kind in ("object_facts", "data_facts")
            for item in graph.get(kind, [])
            for source_id in _item_source_ids(item)
        }
        quarantined = _quarantined_source_ids(graph)
        for row, cell_ids in sorted(rows.items()):
            covered = sorted(cell_ids & entity_ids)
            fact_covered = sorted(cell_ids & fact_ids)
            quarantine_covered = sorted(cell_ids & quarantined)
            if covered:
                status = "entity"
            elif fact_covered:
                status = "fact_only"
            elif quarantine_covered:
                status = "quarantined"
            elif _issue_mentions(
                graph.get("issues", []),
                [cell_text.get(cell_id, "") for cell_id in cell_ids],
            ):
                status = "issue_only"
            else:
                status = "unmapped"
            records.append(
                {
                    "chunk_id": chunk["chunk_id"],
                    "row": row,
                    "cell_ids": sorted(cell_ids),
                    "status": status,
                    "entity_cell_ids": covered,
                    "fact_cell_ids": fact_covered,
                    "quarantined_cell_ids": quarantine_covered,
                }
            )
    return records


def _audit_passage_coverage(chunks, chunk_graphs):
    records = []
    for chunk, graph in zip(chunks, chunk_graphs):
        cited = _graph_source_ids(graph)
        quarantined = _quarantined_source_ids(graph)
        for paragraph in chunk["source"]["paragraphs"]:
            source_id = paragraph["id"]
            if source_id in cited:
                status = "cited"
            elif source_id in quarantined:
                status = "quarantined"
            elif _issue_mentions(
                graph.get("issues", []),
                [source_id, paragraph.get("text", "")[:120]],
            ):
                status = "issue_only"
            else:
                status = "unmapped"
            records.append(
                {
                    "chunk_id": chunk["chunk_id"],
                    "paragraph_id": source_id,
                    "kind": paragraph.get("kind"),
                    "window": paragraph.get("window"),
                    "status": status,
                }
            )
    return records


def _audit_evidence_boundaries(chunks, chunk_graphs):
    violations = []
    for chunk, graph in zip(chunks, chunk_graphs):
        allowed = set(chunk["source_ids"])
        for kind in ("entities", "object_facts", "data_facts"):
            for item in graph.get(kind, []):
                invalid = sorted(_item_source_ids(item) - allowed)
                if invalid:
                    violations.append(
                        {
                            "chunk_id": chunk["chunk_id"],
                            "kind": kind,
                            "item_id": item.get("id"),
                            "source_ids": invalid,
                        }
                    )
    return violations


def _audit_merge(merged_graph, ledger):
    conflicts = ledger.get("conflicts", [])
    issue_set = set(merged_graph.get("issues", []))
    unexplained = [
        conflict
        for conflict in conflicts
        if _merge_conflict_issue(conflict) not in issue_set
    ]
    provenance_mismatches = []
    for kind, ledger_key in (
        ("entities", "entity_chunks"),
        ("object_facts", "object_fact_chunks"),
        ("data_facts", "data_fact_chunks"),
    ):
        for item in merged_graph.get(kind, []):
            expected = sorted(ledger.get(ledger_key, {}).get(item.get("id"), []))
            observed = sorted(item.get("chunk_ids", []))
            if expected != observed:
                provenance_mismatches.append(
                    {
                        "kind": kind,
                        "item_id": item.get("id"),
                        "expected_chunk_ids": expected,
                        "observed_chunk_ids": observed,
                    }
                )
    return {
        "status": "passed" if not unexplained and not provenance_mismatches else "failed",
        "conflict_count": len(conflicts),
        "unexplained_conflicts": unexplained,
        "provenance_mismatches": provenance_mismatches,
    }


def audit_chunked_graph(
    source, chunks, chunk_graphs, merged_graph, ledger, request_keys
):
    """Return coverage observations and hard provenance failures for a chunked build."""
    if not (len(chunks) == len(chunk_graphs) == len(request_keys)):
        raise ValueError("Chunk, graph and request-key counts must match")
    chunk_ids = [chunk["chunk_id"] for chunk in chunks]
    if len(chunk_ids) != len(set(chunk_ids)):
        raise ValueError("Duplicate chunk IDs")
    if list(ledger.get("chunk_ids", [])) != chunk_ids:
        raise ValueError("Merge ledger chunk order differs from the build plan")
    if any(not isinstance(key, str) or not key.strip() for key in request_keys):
        raise ValueError("Every chunk build needs a nonempty request key")

    rows = _audit_row_coverage(chunks, chunk_graphs)
    passages = _audit_passage_coverage(chunks, chunk_graphs)
    boundaries = _audit_evidence_boundaries(chunks, chunk_graphs)
    merge = _audit_merge(merged_graph, ledger)

    row_counts = Counter(record["status"] for record in rows)
    passage_counts = Counter(record["status"] for record in passages)
    hard_failures = []
    if boundaries:
        hard_failures.append("chunk_evidence_outside_source_boundary")
    if merge["status"] != "passed":
        hard_failures.append("merge_provenance_or_conflict")
    coverage_complete = (
        not row_counts.get("unmapped")
        and not passage_counts.get("unmapped")
    )
    return {
        "version": "chunk-audit-v7",
        "context_id": source.get("context_id"),
        "chunk_count": len(chunks),
        "coverage_complete": coverage_complete,
        "hard_failures": hard_failures,
        "status": (
            "passed"
            if coverage_complete and not hard_failures
            else "needs_review"
        ),
        "rows": rows,
        "row_counts": dict(sorted(row_counts.items())),
        "passages": passages,
        "passage_counts": dict(sorted(passage_counts.items())),
        "unmapped_rows": [
            record for record in rows if record["status"] == "unmapped"
        ],
        "unmapped_passages": [
            record for record in passages if record["status"] == "unmapped"
        ],
        "evidence_boundary_violations": boundaries,
        "merge": merge,
        "interpretation": (
            "Coverage checks source mention preservation, not fact correctness. "
            "Issue-only coverage records an explicit extraction limitation."
        ),
    }
