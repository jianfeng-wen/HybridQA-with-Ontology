"""Locate table coordinates backed by observations or structural dimensions."""


STRUCTURAL_KINDS = {"metric", "category", "period", "scope", "subject"}


def table_dimension_evidence(graph, locations, *, candidate_ids=None):
    """On a candidate view, consider only dimensions bound to its observations."""
    allowed = None
    if candidate_ids is not None:
        allowed = {dim_id for obs in graph["observations"] if obs["id"] in candidate_ids
                   for ids in obs["bindings"].values() for dim_id in ids}
    return {
        evidence["source"]
        for d in graph["dimensions"]
        if d["kind"] in STRUCTURAL_KINDS and (allowed is None or d["id"] in allowed)
        for evidence in d.get("evidence", [])
        if evidence["source"].startswith("r") and evidence["source"] in locations
        and evidence["quote"].strip() and evidence["quote"] in locations[evidence["source"]]["text"]
    }
