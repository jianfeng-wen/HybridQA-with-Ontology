"""Source-evidenced FIBO typing for the explicitly defined base EBITDA metric."""
import re

from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef, XSD

from .schema_workflow import digest
from .table_interpretation import compact

DEFINITION = re.compile(r"(?:^|(?<=[.!?])\s+)EBITDA\s+is defined as\s+(?:net )?earnings before interest(?: expense)?,\s*"
                        r"(?:income )?tax(?:es)?,\s*and depreciation and amorti[sz]ation(?=[.;])", re.I)
CELL = re.compile(r"r(\d+)c(\d+)$")
YEAR = re.compile(r"(?:19|20)\d{2}$")
NS = Namespace("https://example.org/fibo-hybridqa/metric-query#")

MATCHES = """SELECT ?observation ?metric ?label ?cell ?amount
WHERE {
    ?observation :hasMetric ?metric ; :cell ?cell ; :year ?year ; :normalizedValue ?amount .
    ?metric rdfs:label ?label .
    %s
}
ORDER BY ?cell ?observation
"""
BASE_QUERY = f"PREFIX : <{NS}>\nPREFIX rdfs: <{RDFS}>\n"
CLASS_QUERY = BASE_QUERY + (MATCHES % "?metric a ?class .")
LABEL_QUERY = BASE_QUERY + (MATCHES % "FILTER(?label = ?selectedLabel)")


def proof_for(source, mapping):
    locations, _ = compact(source)
    headings = [k for k, item in locations.items()
                if CELL.fullmatch(k) and CELL.fullmatch(k)[2] == "0"
                and item["text"].strip().casefold() == mapping["source_label"].casefold()]
    paragraphs = [k for k, item in locations.items() if k.startswith("p") and DEFINITION.search(item["text"])]
    if len(headings) != 1 or len(paragraphs) != 1:
        return None
    heading, paragraph = headings[0], paragraphs[0]
    return {"table_label": heading, "definition_paragraph": paragraph,
            "evidence": [{"location": k, "quote": locations[k]["text"]} for k in (heading, paragraph)]}


def annual_header(locations, cell):
    match = CELL.fullmatch(cell)
    if not match:
        return None
    row, column = map(int, match.groups())
    options = [(f"r{i}c{column}", locations[f"r{i}c{column}"]["text"].strip())
               for i in range(min(row, 2)) if f"r{i}c{column}" in locations]
    found = [(key, int(text)) for key, text in options if YEAR.fullmatch(text)]
    return found[0] if len(found) == 1 else None


def project(graph, source, mapping, *, enabled):
    """Project existing observations to RDF and type only their metric expression."""
    if (mapping["relation"], mapping["applies_to"], mapping["required_definition"]) != (
            "rdf:type", "report_metric_expression", "plain_ebitda_exclusion_components"):
        raise ValueError("Unsupported metric mapping")
    locations, _ = compact(source)
    evidence = proof_for(source, mapping) if enabled else None
    rdf = Graph()
    rdf.bind("task", NS)
    metrics = {d["id"]: d for d in graph["dimensions"] if d["kind"] == "metric"}
    units = {d["id"]: d for d in graph["dimensions"] if d["kind"] == "unit"}
    records, typed, all_types = {}, set(), []
    for obs in graph["observations"]:
        if len(obs["bindings"].get("metric", [])) != 1 or obs.get("normalized_value") is None:
            continue
        cid = obs["cell_id"]
        header = annual_header(locations, cid)
        if not header or cid not in locations:
            continue
        heading = f"r{CELL.fullmatch(cid)[1]}c0"
        if heading not in locations:
            continue
        source_label = locations[heading]["text"].strip()
        if not source_label:
            continue
        dimension = metrics.get(obs["bindings"]["metric"][0])
        if dimension is None:
            continue
        coordinate, year = header
        # Metrics sharing one extracted dimension may still refer to distinct source rows.
        metric = URIRef(str(NS) + "expression/" + digest([graph["context_id"], dimension["id"], heading])[:24])
        node = URIRef(obs["id"])
        rdf.add((node, RDF.type, NS.Observation))
        rdf.add((node, NS.hasMetric, metric))
        rdf.add((node, NS.cell, Literal(cid)))
        rdf.add((node, NS.year, Literal(year)))
        rdf.add((node, NS.normalizedValue, Literal(obs["normalized_value"], datatype=XSD.decimal)))
        rdf.add((metric, RDF.type, NS.MetricExpression))
        rdf.add((metric, RDFS.label, Literal(source_label)))
        rdf.add((metric, NS.extractedLabel, Literal(dimension["label"])))
        hits = evidence and evidence["table_label"] == heading and source_label not in mapping["excluded_labels"]
        if hits:
            term = URIRef(mapping["target_class"])
            rdf.add((metric, RDF.type, term))
            if metric not in typed:
                typed.add(metric)
                all_types.append({"metric_iri": str(metric), "target_class": str(term),
                                  "local_label": source_label, "mapping_id": mapping["id"], **evidence})
                for proof in evidence["evidence"]:
                    marker = URIRef(str(metric) + "/evidence/" + proof["location"])
                    rdf.add((metric, NS.mappingEvidence, marker))
                    rdf.add((marker, NS.sourceLocation, Literal(proof["location"])))
                    rdf.add((marker, NS.sourceQuote, Literal(proof["quote"])))
        unit_keys = [ev["source"] for uid in obs["bindings"].get("unit", []) for ev in units.get(uid, {}).get("evidence", [])
                     if ev["source"] in locations and ev["quote"] in locations[ev["source"]]["text"]]
        keys = dict.fromkeys([cid, coordinate, heading, *unit_keys,
                              *([evidence["definition_paragraph"]] if hits else [])])
        records[str(node)] = {"value": obs["normalized_value"], "currency": obs.get("currency"),
                              "raw_value": obs["raw_value"], "evidence": [
                                  {"location": k, "quote": locations[k]["text"]} for k in keys]}
    return rdf, records, all_types


def query(graph, records, year, *, class_iri=None, label=None):
    if (class_iri is None) == (label is None):
        raise ValueError("Select one query predicate")
    bindings = {"year": Literal(year)}
    if class_iri is not None:
        text = CLASS_QUERY
        bindings["class"] = URIRef(class_iri)
    else:
        text = LABEL_QUERY
        bindings["selectedLabel"] = Literal(label)
    return [{"observation_iri": str(row.observation), "metric_iri": str(row.metric),
             "label": str(row.label), "cell": str(row.cell), **records[str(row.observation)]}
            for row in graph.query(text, initBindings=bindings)]
