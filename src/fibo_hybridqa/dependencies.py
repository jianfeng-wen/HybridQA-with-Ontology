"""Fetch official dependency documents into a project-owned overlay catalog."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET
from rdflib import Graph, URIRef, RDF, OWL
from .ontology import local_closure


def document_url(iri):
    prefix = "https://www.omg.org/spec/"
    if not iri.startswith(prefix): raise ValueError("Unsupported external import: " + iri)
    suffix = iri[len(prefix):].rstrip("/")
    if suffix.startswith("Commons/"):
        return prefix + "Commons/20250801/" + suffix[len("Commons/"):] + ".rdf"
    if suffix.startswith("LCC/"):
        return prefix + "LCC/20211101/" + suffix[len("LCC/"):] + ".rdf"
    raise ValueError("No pinned document version configured: " + iri)


def sync(root, entry, output):
    out = Path(output).resolve(); out.mkdir(parents=True, exist_ok=True)
    catalog = out / "catalog-v001.xml"
    records = {}; failures = {}
    manifest = out / "manifest.json"
    if manifest.exists():
        records = json.loads(manifest.read_text(encoding="utf-8")).get("documents", {})
    def fetch(iri):
        try:
            url = document_url(iri)
            path = out / "documents" / (hashlib.sha256(iri.encode()).hexdigest()[:24] + ".rdf")
            path.parent.mkdir(exist_ok=True)
            if not path.exists():
                temp = path.with_suffix(".part")
                result = subprocess.run(["curl.exe", "--silent", "--show-error", "--fail", "-L", "--max-time", "25", url, "-o", str(temp)], capture_output=True, text=True)
                if result.returncode: raise RuntimeError(result.stderr.strip())
                graph = Graph().parse(temp, format="xml")
                if (URIRef(iri), RDF.type, OWL.Ontology) not in graph: raise ValueError("Ontology identity mismatch")
                temp.replace(path)
            graph = Graph().parse(path, format="xml")
            if (URIRef(iri), RDF.type, OWL.Ontology) not in graph: raise ValueError("Cached ontology identity mismatch")
            return iri, {"url":url,"file":str(path.relative_to(out)),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}, None
        except Exception as exc: return iri, None, str(exc)
    def persist():
        ns = "urn:oasis:names:tc:entity:xmlns:xml:catalog"; ET.register_namespace("", ns)
        tree = ET.Element("{"+ns+"}catalog", {"prefer":"public"})
        for iri, record in sorted(records.items()): ET.SubElement(tree,"{"+ns+"}uri", {"name":iri,"uri":record["file"].replace("\\","/")})
        ET.ElementTree(tree).write(catalog,encoding="utf-8",xml_declaration=True)
    persist()
    for _ in range(10):
        loaded, missing = local_closure(root,entry,catalog)
        pending = [iri for iri in missing if iri not in failures]
        if not pending: break
        with ThreadPoolExecutor(max_workers=4) as pool:
            for iri, record, error in pool.map(fetch,pending):
                if error: failures[iri]=error
                else: records[iri]=record
        persist()
    loaded, missing = local_closure(root,entry,catalog)
    report={"entry":entry,"documents":records,"failures":failures,"unresolved_imports":missing,"closure_complete":not missing,"closure_files":len(loaded),"catalog":str(catalog),"note":"Official pinned dependency documents; import completeness is not logical consistency."}
    manifest.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    return {k:v for k,v in report.items() if k != "documents"}
