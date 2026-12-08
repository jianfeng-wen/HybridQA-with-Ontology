"""Conservative maximal category coverage for requests to enumerate observations."""
import re
from collections import defaultdict

from .observation_retrieval import rank, candidate_graph, tokens


LIST_REQUEST = re.compile(r"\b(?:list|enumerate|respectively)\b|\b(?:each|every)\b.{0,35}\b(?:category|component|line item)\b", re.I)
AGGREGATE = re.compile(r"\b(?:subtotals?|totals?)\b", re.I)
EXCLUSION = re.compile(r"\b(?:excluding|exclude|except|omit)\s+([^.!?;]+)",re.I)


def listing_requested(question):
    return bool(LIST_REQUEST.search(question))


def enumerate_candidates(graph, question, references, limit):
    ranked = rank(graph,question,references,len(graph["observations"]),include_evidence=True)
    standard = (ranked[:limit], None)
    if not listing_requested(question):
        return standard
    query = tokens(EXCLUSION.sub("",question))
    dimensions = {d["id"]:d for d in graph["dimensions"]}
    observations = {o["id"]:o for o in graph["observations"]}
    groups = defaultdict(list)
    years = set(re.findall(r"\b(?:19|20)\d{2}\b",question))
    excludes = tokens(" ".join(EXCLUSION.findall(question)))
    for item in ranked:
        obs = observations[item["observation_id"]]
        category = obs["bindings"].get("category",[])
        if len(category) != 1:
            continue
        label = dimensions[category[0]]["label"]
        # Lists of categories/components use detail rows. Honor explicit Other exclusions.
        if AGGREGATE.search(label) or ("other" in excludes and label.strip().casefold() == "other"):
            continue
        bindings = obs["bindings"]
        key = tuple(tuple(sorted(bindings.get(kind,[]))) for kind in ("metric","period","unit","subject","scope"))
        if len(key[0]) != 1 or len(key[1]) != 1 or len(key[2]) != 1:
            continue
        if len(years) == 1 and not years <= tokens(dimensions[key[1][0]]["label"]):
            continue
        groups[key].append((item,category[0]))
    if not groups:
        return standard
    explicit = set()
    canonical_question = " ".join(re.findall(r"\w+",question.casefold()))
    for values in groups.values():
        for _, category in values:
            name = " ".join(re.findall(r"\w+",dimensions[category]["label"].casefold()))
            if name and name != "other" and (" " + name + " ") in (" " + canonical_question + " "):
                explicit.add(category)
    options = []
    for axes, pairs in groups.items():
        if len(explicit) >= 2:
            pairs = [p for p in pairs if p[1] in explicit]
        cats = [cat for _,cat in pairs]
        if not pairs or len(cats) != len(set(cats)) or (len(explicit)>=2 and not explicit <= set(cats)):
            continue
        metric_tokens = tokens(dimensions[axes[0][0]]["label"])
        metric_score = len(metric_tokens & query)
        options.append((metric_score,pairs))
    if not options:
        return standard
    best = max(score for score,_ in options)
    winners = [pairs for score,pairs in options if score == best]
    if len(winners) != 1:
        return standard
    selected = [item for item,_ in winners[0]]
    listing = {"eligible_observation_ids":[it["observation_id"] for it in selected],
               "eligible_count":len(selected),"complete":len(selected) <= limit}
    return selected[:limit], listing


def listing_graph(graph, candidates, listing):
    view = candidate_graph(graph,candidates)
    if listing is not None:
        view["listing"] = listing
    return view

