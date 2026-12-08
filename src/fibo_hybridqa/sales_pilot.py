"""Reproducible, source-pinned product sales pilot with audited layout decisions."""
import copy
import hashlib
import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

from rdflib import Graph, Literal, Namespace, RDF, RDFS, OWL, URIRef, XSD
from .schema_workflow import digest, export_owl


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_number(raw):
    text = raw.strip().replace("$", "").replace("%", "").strip()
    if not re.fullmatch(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", text):
        raise ValueError(f"Unsupported numeric cell: {raw!r}")
    return Decimal(text.replace(",", ""))


def finalize(review, patches):
    result = copy.deepcopy(review)
    lookup = {item["concept_id"]: item for item in result["items"]}
    for patch in patches:
        item = lookup[patch["concept_id"]]
        if {k: item[k] for k in patch["before"]} != patch["before"]:
            raise ValueError("Review changed since engineering patch was prepared")
        item.update(patch["after"])
        item["engineering_note"] = patch["reason"]
    for item in result["items"]:
        item["reference_usable"] = item["status"] == "reference"
        item.setdefault("engineering_note", "")
    result["summary"] = {"concepts": len(lookup), "by_status": dict(Counter(i["status"] for i in lookup.values())),
                         "patches": len(patches), "review_level": "engineering_pilot"}
    return result


def run(profile_path, pilot, review_path, output):
    profile = read(profile_path)
    pilot, output = Path(pilot), Path(output)
    if output.exists():
        raise FileExistsError("Choose a fresh output directory for this build")
    if hashlib.sha256(Path(review_path).read_bytes()).hexdigest() != profile["review_sha256"]:
        raise ValueError("Review input hash differs from audited profile")
    records = [json.loads(line) for line in (pilot / "reviewed_contexts.jsonl").read_text(encoding="utf-8").splitlines()]
    source = next(r["source"] for r in records if r["context_id"] == profile["context_id"])
    if digest(source) != profile["source_sha256"]:
        raise ValueError("Source differs from audited layout")
    reviewed = finalize(read(review_path), profile["engineering_patches"])
    cells = {(c["row"], c["column"]): c for c in source["table"]["cells"]}
    locations = {c["id"]: c["raw_text"] for c in source["table"]["cells"]}
    locations.update({p["id"]: p["text"] for p in source["paragraphs"]})
    context = source["context_id"]
    ns = Namespace(profile["namespace"])
    root = ns["pilot/" + context.split(":")[-1] + "/"]
    def node(suffix):
        return URIRef(str(root) + suffix)
    schema = read(pilot / "schema.json")
    schema["vocabulary"] = []
    # Reuse the task schema, adding a product-category relation with its own range.
    graph = export_owl(schema, None)
    graph.bind("task", ns)
    for cls in ("ProductCategory", "DescriptionLink"):
        graph.add((ns[cls], RDF.type, OWL.Class))
    graph.add((ns.ProductCategory, RDFS.subClassOf, ns.CategoryDefinition))
    for name, domain, range_ in [("hasCategory", "Observation", "ProductCategory"),
                                 ("hasDescriptionLink", "ProductCategory", "DescriptionLink")]:
        graph.add((ns[name], RDF.type, OWL.ObjectProperty))
        graph.add((ns[name], RDFS.domain, ns[domain]))
        graph.add((ns[name], RDFS.range, ns[range_]))
    for name in ("externalReference", "referencePurpose"):
        graph.add((ns[name], RDF.type, OWL.AnnotationProperty))
    graph.add((ns.hasSource, RDF.type, OWL.ObjectProperty))
    graph.add((ns.hasSource, RDFS.range, ns.SourceEvidence))
    for name, datatype in {"quote": XSD.string, "year": XSD.integer, "periodLabel": XSD.string,
                           "aggregation": XSD.string, "applicability": XSD.string,
                           "reviewMethod": XSD.string, "reportedNumber": XSD.decimal,
                           "normalizationFactor": XSD.decimal}.items():
        graph.add((ns[name], RDF.type, OWL.DatatypeProperty))
        graph.add((ns[name], RDFS.range, datatype))
    def literal(subject, name, value, datatype=None):
        if datatype == XSD.decimal:
            value = format(value, "f")
            if "." not in value:
                value += ".0"
        graph.add((subject, ns[name], Literal(value, datatype=datatype)))
    def evidence(source_id):
        if source_id not in locations:
            raise ValueError("Missing evidence")
        target = node("evidence/" + digest(source_id)[:20])
        graph.add((target, RDF.type, ns.SourceEvidence))
        literal(target, "sourceLocator", source_id)
        literal(target, "quote", locations[source_id])
        return target
    ctx = node("context")
    graph.add((ctx, RDF.type, ns.ReportingContext))
    subject = node("subject")
    graph.add((subject, RDF.type, ns.ReportingEntity))
    graph.add((subject, RDFS.label, Literal("Lifeway")))
    graph.add((subject, ns.hasSource, evidence(profile["subject_evidence_id"])))
    for kind, metric, unit in (("money", "Net sales", "$"), ("percent", "Share of net sales", "%")):
        graph.add((node("metric/" + kind), RDF.type, ns.MetricDefinition))
        graph.add((node("metric/" + kind), RDFS.label, Literal(metric)))
        graph.add((node("unit/" + kind), RDF.type, ns.UnitDefinition))
        graph.add((node("unit/" + kind), RDFS.label, Literal(unit)))
    current_refs = [i for i in reviewed["items"] if i["context_id"] == context and i["reference_usable"]]
    money_ref = next(i for i in current_refs if i["label"] == "$")
    if money_ref["multiplier"] != 1000 or cells[1, 0]["raw_text"] != "In thousands":
        raise ValueError("Audited monetary scale is not supported")
    def attach_reference(target, label):
        matches = [i for i in current_refs if i["label"] == label]
        for item in matches:
            graph.add((target, ns.externalReference, URIRef(item["iri"])))
            literal(target, "referencePurpose", item["purpose"])
    attach_reference(node("unit/money"), "$")
    attach_reference(node("unit/percent"), "%")
    for year in (2018, 2019):
        period = node("period/" + str(year))
        graph.add((period, RDF.type, ns.ReportingPeriod))
        literal(period, "periodKind", "time_interval")
        literal(period, "year", year, XSD.integer)
        literal(period, "periodLabel", f"year ended December 31, {year}")
        graph.add((period, ns.hasSource, evidence(profile["metric_evidence_id"])))
    row_profiles = {r["row"]: r for r in profile["rows"]}
    total_row = profile["total_row"]
    observations = []
    for row in sorted([*row_profiles, total_row]):
        category = node(f"category/{row}")
        label = cells[row, 0]["raw_text"]
        if row in row_profiles and row_profiles[row]["label"] != label:
            raise ValueError("Row label differs from reviewed profile")
        graph.add((category, RDF.type, ns.ProductCategory))
        graph.add((category, RDFS.label, Literal(label)))
        literal(category, "aggregation", "total" if row == total_row else "category")
        attach_reference(category, label)
        scope_text = row_profiles[row]["scope"] if row in row_profiles else "all categories in this table"
        text_ids = []
        if row in row_profiles:
            rp = row_profiles[row]
            text_ids.append(rp["description_id"])
            link = node(f"description/{row}")
            graph.add((category, ns.hasDescriptionLink, link))
            graph.add((link, RDF.type, ns.DescriptionLink))
            graph.add((link, ns.hasSource, evidence(rp["description_id"])))
            literal(link, "applicability", rp["applicability"])
            literal(link, "reviewMethod", "engineering_profile")
            if row == 7:
                text_ids.append(profile["footnote_id"])
        for col in profile["columns"]:
            column, year, kind = col["column"], col["year"], col["kind"]
            if cells[0, col["year_column"]]["raw_text"] != str(year):
                raise ValueError("Unexpected year header")
            cell = cells[row, column]
            number = parse_number(cell["raw_text"])
            multiplier = Decimal(1000) if kind == "money" else Decimal("0.01")
            value = number * multiplier
            identifier = f"observation/{row}/{column}"
            obs = node(identifier)
            source_ids = list(dict.fromkeys([cell["id"], cells[row, 0]["id"], cells[0, col["year_column"]]["id"],
                          cells[1, column]["id"], profile["metric_evidence_id"], *text_ids]))
            if kind == "money":
                source_ids.append(cells[1, 0]["id"])
            item = {"id": str(obs), "context_id": context, "row": row, "column": column,
                    "category": label, "aggregation": "total" if row == total_row else "category",
                    "metric": "net_sales" if kind == "money" else "net_sales_share", "year": year,
                    "period": f"year ended December 31, {year}", "subject": "Lifeway",
                    "raw_value": cell["raw_text"], "reported_number": str(number),
                    "normalization_factor": str(multiplier), "normalized_value": str(value),
                    "normalized_unit": "currency_unit_unspecified" if kind == "money" else "ratio",
                    "currency": None, "scope": scope_text,
                    "description_applicability": row_profiles[row]["applicability"] if row in row_profiles else None,
                    "evidence": [{"source_id": s, "quote": locations[s]} for s in source_ids]}
            observations.append(item)
            graph.add((obs, RDF.type, ns.Observation))
            for prop, target in (("inContext", ctx), ("hasSubject", subject), ("hasCategory", category),
                                 ("hasMetric", node("metric/" + kind)), ("hasPeriod", node("period/" + str(year))),
                                 ("hasUnit", node("unit/" + kind))):
                graph.add((obs, ns[prop], target))
            literal(obs, "rawValue", cell["raw_text"])
            literal(obs, "numericValue", value, XSD.decimal)
            literal(obs, "reportedNumber", number, XSD.decimal)
            literal(obs, "normalizationFactor", multiplier, XSD.decimal)
            if scope_text:
                scope = node(f"scope/{row}")
                graph.add((scope, RDF.type, ns.ScopeDefinition))
                graph.add((scope, RDFS.label, Literal(scope_text)))
                graph.add((obs, ns.hasScope, scope))
            for sid in source_ids:
                graph.add((obs, ns.supportedBy, evidence(sid)))
    queries = verify_queries(graph, ns)
    output.mkdir(parents=True)
    save(output / "final_review.json", reviewed)
    save(output / "observations.json", observations)
    graph.serialize(output / "graph.ttl", format="turtle")
    graph.serialize(output / "graph.owl", format="xml")
    save(output / "query_checks.json", queries)
    if not all(q["passed"] for q in queries):
        raise ValueError("Pilot query checks failed; inspect query_checks.json")
    return {"observations": len(observations), "triples": len(graph), "query_checks": len(queries), "output": str(output)}


def verify_queries(graph, ns):
    prefix = f"PREFIX t: <{ns}> PREFIX rdfs: <{RDFS}> "
    base = """?o a t:Observation; t:hasCategory ?cat; t:hasMetric ?metric;
        t:hasPeriod ?period; t:numericValue ?value.
        ?cat rdfs:label ?label; t:aggregation ?aggregation.
        ?period t:year ?year. ?metric rdfs:label ?metricLabel."""
    cases = [
        ("奶酪2019年销售额", "SELECT ?value WHERE {" + base +
         ' FILTER(?label="Cheese" && ?year=2019 && ?metricLabel="Net sales")}', ["11459000"]),
        ("奶酪2019较2018销售额差额", "SELECT ((?new-?old) AS ?difference) WHERE {" +
         base.replace("?value", "?new") + ' FILTER(?label="Cheese" && ?year=2019 && ?metricLabel="Net sales") '
         '?prior t:hasCategory ?cat; t:hasMetric ?metric; t:hasPeriod ?p; t:numericValue ?old. ?p t:year 2018.}', ["-27000"]),
        ("2019年产品金额合计", "SELECT (SUM(?value) AS ?sum) WHERE {" + base +
         ' FILTER(?aggregation="category" && ?year=2019 && ?metricLabel="Net sales")}', ["93662000"]),
        ("2018年产品金额合计", "SELECT (SUM(?value) AS ?sum) WHERE {" + base +
         ' FILTER(?aggregation="category" && ?year=2018 && ?metricLabel="Net sales")}', ["103350000"]),
        ("2019年奶酪报告占比", "SELECT ?value WHERE {" + base +
         ' FILTER(?label="Cheese" && ?year=2019 && ?metricLabel="Share of net sales")}', ["0.12"]),
        ("奶酪表格与文字关联", "SELECT ?text WHERE {?cat rdfs:label \"Cheese\"; t:hasDescriptionLink ?link."
         " ?link t:hasSource ?e. ?e t:quote ?text.}", ["European-style soft cheeses, including farmer cheese in resealable cups."]),
        ("饮用开菲尔排除范围", "SELECT DISTINCT ?scope WHERE {" + base +
         ' ?o t:hasScope/rdfs:label ?scope. FILTER(?label="Drinkable Kefir other than ProBugs")}', ["excluding ProBugs"]),
        ("Frozen Kefir脚注证据", "SELECT DISTINCT ?text WHERE {" + base +
         ' ?o t:supportedBy/t:quote ?text. FILTER(?label="Frozen Kefir (a)" && CONTAINS(?text,"Includes Lifeway Kefir Shop"))}',
         ["(a) Includes Lifeway Kefir Shop sales"])
    ]
    results = []
    for name, query, expected in cases:
        actual = [str(row[0]) for row in graph.query(prefix + query)]
        def comparable(values):
            try:
                return sorted(Decimal(v) for v in values)
            except ArithmeticError:
                return sorted(values)
        results.append({"check": name, "sparql": prefix + query, "expected": expected,
                        "actual": actual, "passed": comparable(actual) == comparable(expected)})
    return results

