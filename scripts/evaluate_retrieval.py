"""Evaluate retrieval separately from semantic decision; reference labels never reach retriever."""
import hashlib
import json
from pathlib import Path
from fibo_hybridqa.hybrid_retrieval import HybridRetriever
from fibo_hybridqa.alignment import CandidateRetriever

ROOT=Path(__file__).resolve().parents[1]


def evaluate():
    index=ROOT/'outputs/fibo_index_complete.json'
    refs=json.loads((ROOT/'data/references/retrieval_reference_v1.json').read_text(encoding='utf-8'))
    if refs['index_sha256']!=hashlib.sha256(index.read_bytes()).hexdigest():raise ValueError('Reference ontology index changed; re-review reference IRIs')
    hybrid=HybridRetriever(index,ROOT/'outputs/hybrid_vectors',ROOT/'data/models')
    baseline=CandidateRetriever(index)
    details=[]
    for item in refs['items']:
        # Exclude expected IRIs, reference descriptions and adjudication rationale from inference input.
        query={k:item[k] for k in ['label','semantic_role','target_kind','evidence','review_flags'] if k in item}
        candidates=hybrid.retrieve(query,20)
        old=baseline.retrieve(item['label'],5)
        expected=set(item['expected_iris'])
        def rank(values):return next((i+1 for i,x in enumerate(values) if x['iri'] in expected),None)
        details.append({'id':item['id'],'group':item['group'],'label':item['label'],'reference_status':item['reference_status'],'expected_iris':item['expected_iris'],'scored':bool(expected),'baseline_rank':rank(old) if expected else None,'hybrid_rank':rank(candidates['candidates']) if expected else None,'baseline_candidates':old,'hybrid':candidates})
    groups={}
    for group in sorted({x['group'] for x in details}|{'all_known_targets'}):
        items=[x for x in details if x['scored'] and (group=='all_known_targets' or x['group']==group)]
        if not items:continue
        groups[group]={'known_target_cases':len(items)}
        for method in ['baseline','hybrid']:
            ranks=[x[method+'_rank'] for x in items]
            groups[group][method]={'recall_at_5':sum(v is not None and v<=5 for v in ranks)/len(items),'recall_at_20':sum(v is not None and v<=20 for v in ranks)/len(items),'mrr_at_20':sum(1/v if v is not None and v<=20 else 0 for v in ranks)/len(items)}
    report={'reference_records':len(details),'known_target_cases':sum(x['scored'] for x in details),'uncertain_cases_excluded':sum(not x['scored'] for x in details),'groups':groups,'limitations':['Assistant-adjudicated engineering development set, not independent human gold','30 constructed ontology queries plus 10 actual-source cases; most scores are sanity checks','Expected targets mean related concept/type candidate, not confirmed equivalence','Legacy retriever returns at most 5; compare Recall@5 for equal output budgets','Uncertain cases have no negative ground truth; no precision/no-match accuracy claim','No downstream model matching or ontology edits in this evaluation'],'details':details}
    out=ROOT/'outputs/hybrid_retrieval';out.mkdir(parents=True,exist_ok=True)
    (out/'evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['Hybrid retrieval development evaluation; NOT a held-out benchmark.','30 constructed ontology queries + 10 real-source cases; 5 uncertain cases not scored.','']
    for group,scores in groups.items():
        lines.append(group+' n='+str(scores['known_target_cases']))
        for method in ['baseline','hybrid']:lines.append('  '+method+': '+json.dumps(scores[method]))
    lines+=['','Uncertain cases remain pending; recall does not establish a semantic mapping.']
    (out/'evaluation.txt').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps({'groups':groups,'uncertain_cases_excluded':report['uncertain_cases_excluded']},indent=2))

if __name__=='__main__':evaluate()
