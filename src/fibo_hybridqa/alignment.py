"""Generate reviewable alignment candidates without accepting mappings."""
import hashlib
import json
from pathlib import Path
import re
from rapidfuzz.fuzz import WRatio
from .semantics import profile


def tokens(text):
    return set(re.findall(r"[a-z]+", text.casefold())) - {"the", "of", "and", "in", "for", "at", "to", "a", "an", "as", "on", "by"}


class CandidateRetriever:
    def __init__(self, index):
        raw = Path(index).read_bytes()
        self.index_sha256 = hashlib.sha256(raw).hexdigest()
        self.data = json.loads(raw)
        self.terms = []
        for term in self.data["terms"]:
            local = term["iri"].rstrip("/").rsplit("/",1)[-1].rsplit("#",1)[-1]
            names = term["labels"] + [re.sub(r"([a-z])([A-Z])", r"\1 \2", local)]
            self.terms.append((term, names))
        self.cache = {}

    def retrieve(self, text, limit=5):
        if text in self.cache: return self.cache[text][:limit]
        query = tokens(text)
        ranked = []
        for term, names in self.terms:
            best = 0
            for name in names:
                target = tokens(name)
                # Avoid fuzzy string matches with no meaningful lexical overlap.
                if not query & target: continue
                exact = text.strip().casefold() == name.strip().casefold()
                score = 100 if exact else min(99, .6*WRatio(text.casefold(),name.casefold()) + 40*len(query & target)/len(query | target))
                best = max(best, score)
            if best >= 55:
                ranked.append({"lexical_score": round(best,2), **term, "mapping_relation": None, "review_status": "pending", "reason": "Lexical overlap only; review definitions, context and modeling role"})
        self.cache[text] = sorted(ranked,key=lambda x:(-x["lexical_score"],x["iri"]))[:5]
        return self.cache[text][:limit]


def analyze(sources, index, output, limit=50):
    if limit is not None and limit < 1: raise ValueError("limit must be positive")
    sources, output = Path(sources), Path(output)
    if output.exists(): raise FileExistsError("Use a fresh analysis output directory")
    retriever = CandidateRetriever(index)
    output.mkdir(parents=True)
    counts = {"contexts":0,"mentions":0,"mentions_with_candidates":0,"accepted_mappings":0}
    with sources.open(encoding="utf-8") as stream, (output/"profiles.jsonl").open("w",encoding="utf-8") as pf, (output/"alignment_review.jsonl").open("w",encoding="utf-8") as af:
        for number,line in enumerate(stream):
            if limit is not None and number >= limit: break
            item = profile(json.loads(line))
            pf.write(json.dumps(item,ensure_ascii=False)+"\n")
            counts["contexts"] += 1
            for mention in item["alignment_mentions"]:
                candidates = retriever.retrieve(mention["text"])
                review = {"context_id":item["context_id"],"mention":mention,"candidates":candidates,"decision":"pending" if candidates else "no_lexical_candidate", "selected_iri":None,"mapping_relation":None,"index_closure_complete":retriever.data["closure_complete"]}
                af.write(json.dumps(review,ensure_ascii=False)+"\n")
                counts["mentions"] += 1
                counts["mentions_with_candidates"] += bool(candidates)
    manifest = {"counts":counts,"limit":limit,"sources_sha256":hashlib.sha256(sources.read_bytes()).hexdigest(),"index_sha256":retriever.index_sha256,"index_closure_complete":retriever.data["closure_complete"],"unresolved_imports":retriever.data["unresolved_imports"],"algorithm_version":"structural-lexical-v1","limitations":["No LLM or semantic embeddings; no automatic equivalence/subclass decisions", "Row-label mentions only; text semantic extraction remains pending", "Source paragraphs retained for reviewer context; not used to fabricate unit assignments", "Incomplete index cannot support declaring a concept absent from FIBO"]}
    (output/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    return manifest
