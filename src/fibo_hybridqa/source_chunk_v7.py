"""Deterministic source chunks for Oak-style graph instantiation."""
from copy import deepcopy
import hashlib
import json


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _chunk(source, kind, cells, paragraphs, window=None, text_for_count=""):
    table = deepcopy(source["table"])
    selected_ids = {cell["id"] for cell in cells}
    table["cells"] = [deepcopy(cell) for cell in source["table"]["cells"] if cell["id"] in selected_ids]
    payload = {
        "context_id": source["context_id"],
        "split": source["split"],
        "table": table,
        "paragraphs": deepcopy(paragraphs),
    }
    digest = _digest({
        "context_id": source["context_id"],
        "kind": kind,
        "cell_ids": sorted(cell["id"] for cell in table["cells"]),
        "paragraph_ids": [paragraph["id"] for paragraph in payload["paragraphs"]],
        "window": window,
        "text": text_for_count,
    })
    char_count = (
        sum(len(cell["raw_text"]) for cell in table["cells"])
        + sum(len(paragraph["text"]) for paragraph in payload["paragraphs"])
    )
    source_ids = [cell["id"] for cell in table["cells"]]
    source_ids += [paragraph["id"] for paragraph in payload["paragraphs"]]
    return {
        "chunk_id": source["context_id"] + ":chunk:" + kind + ":" + digest[:20],
        "kind": kind,
        "source": payload,
        "source_ids": source_ids,
        "window": window,
        "char_count": char_count,
        "chunk_sha256": digest,
    }


def _cells_by_row(source):
    rows = {}
    for cell in source["table"]["cells"]:
        rows.setdefault(cell["row"], []).append(cell)
    return rows


def _metadata_chunks(source, max_chars):
    paragraphs = [p for p in source["paragraphs"] if p.get("kind") == "table_metadata"]
    if not paragraphs:
        return []
    if sum(len(p["text"]) for p in paragraphs) <= max_chars:
        return [_chunk(source, "metadata", [], paragraphs,
                       text_for_count="".join(p["text"] for p in paragraphs))]
    chunks = []
    for paragraph in paragraphs:
        for start, end, text in _sentence_windows(paragraph["text"], max_chars, 256):
            windowed = [_paragraph_window(paragraph, start, end, text)]
            chunks.append(_chunk(
                source, "metadata", [], windowed,
                window={"paragraph_id": paragraph["id"], "start": start, "end": end},
                text_for_count=text,
            ))
    return chunks


def _table_chunks(source, rows_per_chunk, max_chars):
    by_row = _cells_by_row(source)
    headers = sorted(source["table"].get("header_rows", [0]))
    header_cells = [cell for row in headers for cell in by_row.get(row, [])]
    data_rows = sorted(
        row for row in by_row
        if row not in set(headers)
        and any(cell["raw_text"].strip() for cell in by_row[row])
    )
    chunks = []
    current = []
    current_chars = sum(len(cell["raw_text"]) for cell in header_cells)
    for row in data_rows:
        cells = header_cells + by_row[row]
        added = sum(len(cell["raw_text"]) for cell in by_row[row])
        if current and (len(current) >= rows_per_chunk or current_chars + added > max_chars):
            chunks.append(_chunk(source, "table_rows", header_cells + [
                cell for current_row in current for cell in by_row[current_row]
            ], [], text_for_count=""))
            current = []
            current_chars = sum(len(cell["raw_text"]) for cell in header_cells)
        current.append(row)
        current_chars += added
    if current:
        chunks.append(_chunk(source, "table_rows", header_cells + [
            cell for current_row in current for cell in by_row[current_row]
        ], [], text_for_count=""))
    return chunks


def _sentence_windows(text, max_chars, overlap):
    if len(text) <= max_chars:
        return [(0, len(text), text)]
    windows = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            boundary = max(
                text.rfind(". ", start + max_chars // 2, end),
                text.rfind("? ", start + max_chars // 2, end),
                text.rfind("! ", start + max_chars // 2, end),
                text.rfind("\n", start + max_chars // 2, end),
            )
            if boundary > start:
                end = boundary + 1
        windows.append((start, end, text[start:end]))
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return windows


def _paragraph_window(paragraph, start, end, text):
    result = deepcopy(paragraph)
    result["text"] = text
    result["window"] = {"start": start, "end": end, "source_length": len(paragraph["text"])}
    return result


def _anchor_cells(source, paragraphs):
    linked = {
        source_id
        for paragraph in paragraphs
        for source_id in paragraph.get("linked_cells", [])
    }
    cells = [cell for cell in source["table"]["cells"] if cell["id"] in linked]
    columns = {cell["column"] for cell in cells}
    header_rows = set(source["table"].get("header_rows", [0]))
    cells += [
        cell for cell in source["table"]["cells"]
        if cell["row"] in header_rows and cell["column"] in columns
    ]
    unique = {cell["id"]: cell for cell in cells}
    return list(unique.values())


def _passage_chunks(source, max_chars, passage_max_chars, overlap):
    paragraphs = [p for p in source["paragraphs"] if p.get("kind") == "linked_passage"]
    chunks = []
    pending = []
    pending_chars = 0

    def flush():
        nonlocal pending, pending_chars
        if pending:
            chunks.append(_chunk(
                source, "passage", _anchor_cells(source, pending), pending,
                text_for_count="".join(p["text"] for p in pending),
            ))
            pending = []
            pending_chars = 0

    for paragraph in paragraphs:
        if len(paragraph["text"]) > passage_max_chars:
            flush()
            for start, end, text in _sentence_windows(
                paragraph["text"], passage_max_chars, overlap
            ):
                windowed = [_paragraph_window(paragraph, start, end, text)]
                chunks.append(_chunk(
                    source, "passage", _anchor_cells(source, windowed), windowed,
                    window={"paragraph_id": paragraph["id"], "start": start, "end": end},
                    text_for_count=text,
                ))
            continue
        incoming = len(paragraph["text"])
        if pending and pending_chars + incoming > max_chars:
            flush()
        pending.append(deepcopy(paragraph))
        pending_chars += incoming
    flush()
    return chunks


def plan_source_chunks(source, rows_per_chunk=3, max_chars=8000,
                       passage_max_chars=6000, overlap=256):
    if rows_per_chunk < 1 or max_chars < 500 or passage_max_chars < 500:
        raise ValueError("Invalid chunk size")
    chunks = _metadata_chunks(source, max_chars)
    chunks += _table_chunks(source, rows_per_chunk, max_chars)
    chunks += _passage_chunks(source, max_chars, passage_max_chars, overlap)
    return chunks


def chunk_coverage(source, chunks):
    expected_cells = {cell["id"] for cell in source["table"]["cells"]}
    expected_paragraphs = {paragraph["id"] for paragraph in source["paragraphs"]}
    covered_cells = set()
    covered_paragraphs = set()
    for chunk in chunks:
        covered_cells.update(cell["id"] for cell in chunk["source"]["table"]["cells"])
        covered_paragraphs.update(p["id"] for p in chunk["source"]["paragraphs"])
        if len(chunk["source_ids"]) != len(set(chunk["source_ids"])):
            raise ValueError("Duplicate source id inside " + chunk["chunk_id"])
        actual_chars = (
            sum(len(cell["raw_text"]) for cell in chunk["source"]["table"]["cells"])
            + sum(len(p["text"]) for p in chunk["source"]["paragraphs"])
        )
        if actual_chars != chunk["char_count"]:
            raise ValueError("Chunk char count mismatch: " + chunk["chunk_id"])
    return {
        "cells_total": len(expected_cells),
        "cells_covered": len(expected_cells & covered_cells),
        "passages_total": len(expected_paragraphs),
        "passages_covered": len(expected_paragraphs & covered_paragraphs),
        "missing_cell_ids": sorted(expected_cells - covered_cells),
        "missing_paragraph_ids": sorted(expected_paragraphs - covered_paragraphs),
        "complete": expected_cells <= covered_cells and expected_paragraphs <= covered_paragraphs,
    }
