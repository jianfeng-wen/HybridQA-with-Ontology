"""Offline catalog-resolved import closure and lexical concept retrieval."""
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from rdflib import Graph, URIRef, RDF, RDFS, OWL, SKOS
from rapidfuzz.fuzz import WRatio

KINDS = {OWL.Class: "class", RDFS.Class: "class", OWL.ObjectProperty: "object_property", OWL.DatatypeProperty: "data_property", OWL.AnnotationProperty: "annotation_property"}
DEFINITION = URIRef("https://www.omg.org/spec/Commons/AnnotationVocabulary/definition")


def local_closure(root, entry, extra_catalog=None):
    root = Path(root).resolve()
    catalog = root / "catalog-v001.xml"
    mappings = {}
    if catalog.exists():
        for e in ET.parse(catalog).getroot():
            if e.tag.endswith("}uri") and e.get("name") and e.get("uri"):
                mappings[e.get("name")] = (root / e.get("uri")).resolve()
    if extra_catalog:
        extra_catalog = Path(extra_catalog).resolve()
        for e in ET.parse(extra_catalog).getroot():
            if e.get("name") and e.get("uri"):
                mappings[e.get("name")] = (extra_catalog.parent / e.get("uri")).resolve()
    pending, seen, loaded, missing = [root / entry], set(), [], set()
    while pending:
        p = pending.pop().resolve()
        if p in seen: continue
        seen.add(p)
        if not p.is_file():
            missing.add(str(p)); continue
        # Explicit local parse: RDFLib does not follow owl:imports here.
        g = Graph().parse(p, format="xml")
        loaded.append((p, g))
        for iri in g.objects(None, OWL.imports):
            target = mappings.get(str(iri))
            if target is None or not target.is_file(): missing.add(str(iri))
            else: pending.append(target)
    return loaded, sorted(missing)


def build_index(root, entry, output, extra_catalog=None):
    loaded, missing = local_closure(root, entry, extra_catalog)
    records = {}
    for path, g in loaded:
        for subject, _, kind in g.triples((None, RDF.type, None)):
            if kind not in KINDS or not isinstance(subject, URIRef): continue
            iri = str(subject)
            item = records.setdefault(iri, {"iri": iri, "kinds": [], "labels": [], "definitions": [], "parents": [], "domains": [], "ranges": [], "source_files": []})
            item["kinds"].append(KINDS[kind]); item["source_files"].append(str(path))
            for field, predicates in {"labels": [RDFS.label, SKOS.prefLabel], "definitions": [SKOS.definition, DEFINITION, RDFS.comment], "parents": [RDFS.subClassOf, RDFS.subPropertyOf], "domains": [RDFS.domain], "ranges": [RDFS.range]}.items():
                for pred in predicates:
                    for value in g.objects(subject, pred):
                        # Anonymous restrictions are not flattened into misleading labels.
                        if field in {"parents", "domains", "ranges"} and not isinstance(value, URIRef): continue
                        item[field].append(str(value))
    for item in records.values():
        for field in item:
            if isinstance(item[field], list): item[field] = sorted(set(item[field]))
    result = {"format_version": 1, "entry": entry, "closure_complete": not missing, "unresolved_imports": missing, "files": [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p, _ in loaded], "terms": sorted(records.values(), key=lambda x: x["iri"]), "limitations": "Declared named terms only; lexical retrieval, not reasoning, formal module extraction or automatic alignment."}
    output = Path(output); output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"terms": len(records), "files": len(loaded), "closure_complete": not missing, "unresolved_imports": missing, "output": str(output)}


def search(index, query, limit=10):
    if not query.strip() or limit < 1: raise ValueError("Nonempty query and positive limit required")
    data = json.loads(Path(index).read_text(encoding="utf-8"))
    ranked = []
    query = query.casefold().strip()
    for item in data["terms"]:
        local = item["iri"].rstrip('/').rsplit('/', 1)[-1].rsplit('#', 1)[-1]
        texts = item["labels"] + [re.sub(r'([a-z])([A-Z])', r'\1 \2', local)]
        score = max(WRatio(query, text.casefold()) for text in texts)
        if score >= 55: ranked.append({"score": round(score, 2), **item})
    return sorted(ranked, key=lambda x: (-x["score"], x["iri"]))[:limit]
