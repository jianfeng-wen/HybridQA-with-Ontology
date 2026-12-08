"""Rank observation candidates using local labels and optional reviewed references."""
import math
import re
from collections import Counter


STOP = set("a an the of at on in to is was were are what which how and or for from by as be "
           "it its their that this did does please with much company report reported reporting "
           "locally what value amount shown give figure".split())


def tokens(value):
    normalized = value.casefold().replace("%"," percentage ").replace("$"," dollar ")
    return {word.removesuffix("s") if len(word) > 4 and word.endswith("s") else word
            for word in re.findall(r"\b[a-z0-9]+\b",normalized) if word not in STOP}


def rank(graph, question, references=None, limit=8, *, include_evidence=False):
    query = tokens(question)
    dimensions = {d["id"]:d for d in graph["dimensions"]}
    documents = []
    for row in graph["observations"]:
        ids = [i for ids in row["bindings"].values() for i in ids]
        local = set().union(*(tokens(dimensions[i]["label"]) for i in ids))
        evidence = set()
        if include_evidence:
            snippets = [e["quote"] for i in ids for e in dimensions[i].get("evidence", [])]
            snippets += [link["evidence"]["quote"] for link in row.get("text_links", [])
                         if link["applicability"] == "direct"]
            evidence = set().union(*(tokens(q) for q in snippets)) - local
        documents.append((row,ids,local,evidence))
    frequencies = Counter(word for _,_,local,_ in documents for word in local)
    evidence_frequencies = Counter(word for _,_,_,evidence in documents for word in evidence)
    hits = []
    for row, ids, local, evidence in documents:
        overlap = query & local
        label_score = sum(math.log(1+(len(documents)-frequencies[word]+0.5)/(frequencies[word]+0.5))
                          for word in sorted(overlap))
        evidence_matches = query & evidence
        evidence_score = 0.35 * sum(
            math.log(1+(len(documents)-evidence_frequencies[word]+0.5)/(evidence_frequencies[word]+0.5))
            for word in sorted(evidence_matches))
        bonuses = []
        for dim_id in ids:
            for ref in (references or {}).get(dim_id,[]):
                labels = tokens(" ".join(ref["labels"]))
                definition = tokens(" ".join(ref["definitions"]))
                # A single generic definition word contributes no boost.
                label_words = query & labels
                definition_words = query & definition - local - labels - evidence
                score = (0.9 if label_words - local - evidence else 0) + (
                    min(1.5, 0.5*len(definition_words)) if len(definition_words) >= 2 else 0
                )
                if score:
                    bonuses.append({"dimension_id":dim_id,"iri":ref["iri"],"purpose":ref["purpose"],
                                    "matched_terms":sorted((label_words-local-evidence) | definition_words),"boost":score})
        boost = max((b["boost"] for b in bonuses),default=0)
        hits.append({"cell_id":row["cell_id"],"observation_id":row["id"],"label_score":label_score,
                     "fibo_boost":boost,"matches":sorted(overlap),"reference_matches":bonuses,
                     **({"evidence_score":evidence_score,"evidence_matches":sorted(evidence_matches)}
                        if include_evidence else {}),"score":label_score+evidence_score+boost})
    return sorted(hits,key=lambda hit:-hit["score"])[:limit]


def candidate_graph(graph, candidates):
    ids = {c["observation_id"] for c in candidates}
    return {**graph,"observations":[r for r in graph["observations"] if r["id"] in ids],
            "decompositions":[r for r in graph.get("decompositions",[])
                              if {r["whole"],r["component"]} <= ids],
            "partitions":[r for r in graph.get("partitions",[])
                          if {r["whole"],*r["members"]} <= ids]}

