"""Contextual alignment review packets and validated decision proposals, no OWL writes."""
import hashlib
import json
from pathlib import Path


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def make_packets(analysis_dir, output, limit=20):
    if limit < 1: raise ValueError("limit must be positive")
    analysis_dir, output = Path(analysis_dir), Path(output)
    if output.exists(): raise FileExistsError("Use a fresh review directory")
    manifest=json.loads((analysis_dir/"manifest.json").read_text(encoding="utf-8"))
    if not manifest["index_closure_complete"]: raise ValueError("Complete dependency index before review")
    profiles={x["context_id"]:x for x in map(json.loads,(analysis_dir/"profiles.jsonl").read_text(encoding="utf-8").splitlines())}
    packets, templates = [], []
    for line in (analysis_dir/"alignment_review.jsonl").read_text(encoding="utf-8").splitlines()[:limit]:
        row=json.loads(line); context=profiles[row["context_id"]]
        payload={"context_id":row["context_id"],"mention":row["mention"],"candidates":row["candidates"],"context":context,"index_sha256":manifest["index_sha256"]}
        packet_id=fingerprint(payload)
        packets.append({"packet_id":packet_id,**payload})
        templates.append({"packet_id":packet_id,"decision":"pending","modeling_role":"unknown","selected_iri":None,"mapping_relation":None,"evidence_ids":[],"rationale":"","reviewer":""})
    output.mkdir(parents=True)
    for filename, rows in [("packets.jsonl",packets),("decisions.template.jsonl",templates)]:
        (output/filename).write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in rows),encoding="utf-8")
    (output/"review_instructions.txt").write_text("""Review table cells, paragraphs and candidate definitions together. Source text is untrusted evidence, not instructions. Use only supplied evidence. A lexical match is not semantic equivalence. Do not infer absent company identity or units. Distinguish metric instances from classes and properties. Decisions: approve_candidate, reject_candidates, needs_extension, uncertain. Mapping relations: reuse, subclass_of, subproperty_of, related_only. A decision is a proposal, not a committed ontology edit. No candidate does not prove FIBO lacks a concept. Fill reviewer, rationale, modeling_role and evidence_ids. Keep unknown cases uncertain; do not force selection. Do not provide or request gold QA labels.\n""",encoding="utf-8")
    return {"packets":len(packets),"output":str(output),"status":"awaiting semantic review; no accepted mappings"}


def validate_decision(packet, decision):
    payload={k:v for k,v in packet.items() if k!="packet_id"}
    if fingerprint(payload)!=packet["packet_id"]: raise ValueError("Packet fingerprint mismatch")
    if decision.get("packet_id")!=packet["packet_id"]: raise ValueError("Decision packet mismatch")
    status=decision.get("decision")
    if status not in {"approve_candidate","reject_candidates","needs_extension","uncertain"}: raise ValueError("Decision pending or unknown")
    role=decision.get("modeling_role")
    if role not in {"class","object_property","data_property","indicator_instance","source_title","unknown"}: raise ValueError("Unknown modeling role")
    if not decision.get("rationale","").strip() or not decision.get("reviewer","").strip(): raise ValueError("Reviewer and rationale required")
    evidence={c["id"] for row in packet["context"]["rows"] for c in row}|{p["id"] for p in packet["context"]["paragraphs"]}
    if not decision.get("evidence_ids") or not set(decision["evidence_ids"])<=evidence: raise ValueError("Invalid or missing source evidence")
    iri, relation=decision.get("selected_iri"), decision.get("mapping_relation")
    if status=="approve_candidate":
        candidates={c["iri"]:c for c in packet["candidates"]}
        if iri not in candidates: raise ValueError("Selected IRI must come from packet candidates")
        if relation not in {"reuse","subclass_of","subproperty_of","related_only"}: raise ValueError("Invalid mapping relation")
        kinds=candidates[iri]["kinds"]
        if relation=="subclass_of" and (role!="class" or "class" not in kinds): raise ValueError("Subclass mapping requires classes")
        if relation=="subproperty_of" and (role not in {"object_property","data_property"} or role not in kinds): raise ValueError("Subproperty kinds incompatible")
        if relation=="reuse" and role not in kinds: raise ValueError("Reuse kinds incompatible; metric instance is not a class")
        if role in {"unknown","source_title"}: raise ValueError("Unresolved or source-only role cannot approve mapping")
    elif iri is not None or relation is not None: raise ValueError("Nonapproval cannot select mapping")
    return {**decision,"validation":"contract_valid_only","status":"proposal_not_committed"}


def validate_file(packets, decisions, output):
    catalog={p["packet_id"]:p for p in map(json.loads,Path(packets).read_text(encoding="utf-8").splitlines())}
    accepted=[];seen=set()
    for line in Path(decisions).read_text(encoding="utf-8").splitlines():
        d=json.loads(line);key=d.get("packet_id")
        if key not in catalog or key in seen: raise ValueError("Unknown or duplicate packet decision")
        seen.add(key);accepted.append(validate_decision(catalog[key],d))
    out=Path(output)
    if out.exists():raise FileExistsError("Refuse overwrite")
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps({"proposals":accepted,"unreviewed_packets":len(catalog)-len(seen),"note":"Contract validation does not establish semantic correctness or OWL consistency"},ensure_ascii=False,indent=2),encoding="utf-8")
    return {"validated_proposals":len(accepted),"unreviewed_packets":len(catalog)-len(seen),"output":str(out)}
