"""Predefined source-grounded regression checks, not a full annotation benchmark."""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
CTX='train:98c16699-d385-4631-91de-1bc3c87f9f99'
# Expectations fixed from source inspection before v2 model execution. Never sent to extractor.
CHECKS=[
 ("development",CTX,"cell:7:0","metric","Opening net book amount","opening balance metric retained"),
 ("development",CTX,"cell:7:0","period","1 July 2017","embedded date separated"),
 ("development",CTX,"cell:9:0","metric","Additions","movement metric retained"),
 ("development",CTX,"cell:9:0","scope","internally developed","development qualifier separated"),
 ("development",CTX,"paragraph:1ef0dbdd-15d0-4577-b068-dca80af4f851","@section_header",None,"note heading structure retained"),
 ("development",CTX,"paragraph:1ef948be-979b-4ac2-9593-67114ccef125","@section_header",None,"asset section structure retained"),
 ("development",CTX,"paragraph:1ef948be-979b-4ac2-9593-67114ccef125","asset_category",None,"asset heading business meaning retained"),
 ("development",CTX,"paragraph:5874de4f-3b36-4659-ad37-059679ef445d","accounting_policy|measurement_basis",None,"policy/basis recognized"),
 ("development",CTX,"paragraph:5874de4f-3b36-4659-ad37-059679ef445d","!footnote",None,"policy prose is not footnote"),
 ("fresh_smoke","train:806ac467-ab50-428b-8584-baef6d6c4cee","cell:3:0","metric",None,"operating revenue metric"),
 ("fresh_smoke","train:806ac467-ab50-428b-8584-baef6d6c4cee","cell:1:1","period",None,"year header period"),
 ("fresh_smoke","train:806ac467-ab50-428b-8584-baef6d6c4cee","cell:2:1","unit",None,"percent column unit"),
 ("fresh_smoke","train:67111519-017b-4638-9a74-41eb792c2f0f","cell:3:0","subject|scope",None,"business segment not metric"),
 ("fresh_smoke","train:67111519-017b-4638-9a74-41eb792c2f0f","cell:0:2","period",None,"three-month interval heading"),
 ("fresh_smoke","train:67111519-017b-4638-9a74-41eb792c2f0f","cell:2:3","unit",None,"millions magnitude separated")
]


def load(directory):
    summary=json.loads((directory/'summary.json').read_text(encoding='utf-8'))
    return {x['context_id']:json.loads((directory/x['file']).read_text(encoding='utf-8')) for x in summary['results'] if 'file' in x},summary


def check(records,case):
    group,context,suffix,expected,substring,description=case
    if context not in records:return 'missing_context'
    matches=[m for m in records[context]['result']['mentions'] if any(e['source_id'].endswith(':'+suffix) for e in m['evidence'])]
    def valid(m):
        role=m.get('semantic_role',m.get('role'))
        structural=m.get('structural_role',{'section':'section_header','footnote':'footnote'}.get(m.get('role'),'unknown'))
        if expected=='!footnote':return structural!='footnote'
        if expected.startswith('@'):return structural==expected[1:]
        if expected=="period" and substring and any("opening net book amount" in e["quote"].casefold() for e in m["evidence"]): return False
        return role in expected.split('|') and (substring is None or any(substring.casefold() in e['quote'].casefold() for e in m['evidence']))
    if expected=='!footnote':passed=bool(matches) and all(valid(m) for m in matches)
    else:passed=any(valid(m) for m in matches)
    return 'pass' if passed else 'fail'


def main():
    v1,s1=load(ROOT/'outputs/role_eval/v1');v2,s2=load(ROOT/'outputs/role_eval/v2')
    rows=[{'group':c[0],'context_id':c[1],'source_suffix':c[2],'expectation':c[3],'description':c[5],'v1':check(v1,c),'v2':check(v2,c)} for c in CHECKS]
    report={'method':'15 source-grounded targeted checks; development cases informed prompt, fresh cases not prompt examples. Author judgment, no independent annotator; not overall extraction accuracy. v1/v2 contracts differ.','checks':rows,'runs':{'v1':s1,'v2':s2}}
    for group in ['development','fresh_smoke']:
        subset=[x for x in rows if x['group']==group]
        report[group]={v:{'pass':sum(x[v]=='pass' for x in subset),'total':len(subset),'missing_context':sum(x[v]=='missing_context' for x in subset)} for v in ['v1','v2']}
    path=ROOT/'outputs/role_eval/comparison.json';path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({g:report[g] for g in ['development','fresh_smoke']},indent=2))
    lines=['Targeted semantic-role regression comparison','NOT overall extraction accuracy; v1/v2 have different contracts.','']
    for x in rows:lines.append(f"{x['group']} | {x['description']} | v1={x['v1']} v2={x['v2']}")
    (path.parent/'comparison.txt').write_text('\n'.join(lines),encoding='utf-8')

if __name__=='__main__':main()
