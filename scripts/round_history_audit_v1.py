"""Immutable round snapshots and definition lineage, independent of model calls."""
from pathlib import Path
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.schema_policy_v6 import Schema
from experiment_data_hybridqa_v1 import read,sha


def changes(before,after,origins,round_number):
    rows=[]
    for kind in sorted(set(before)|set(after)):
        old={x['id']:x for x in before.get(kind,[])};new={x['id']:x for x in after.get(kind,[])}
        for id in sorted(set(old)|set(new)):
            if old.get(id)==new.get(id):continue
            fields=sorted(k for k in set(old.get(id,{}))|set(new.get(id,{})) if old.get(id,{}).get(k)!=new.get(id,{}).get(k))
            first=origins.get(kind+':'+id,{}).get('first_round',round_number)
            rows.append({'kind':kind,'id':id,'action':'added' if id not in old else 'removed' if id not in new else 'modified',
                'changed_fields':fields,'first_introduced_round':first,'affects_earlier_definition':first<round_number,
                'definition_changed':any(k not in ('evidence','origin') for k in fields),
                'before':old.get(id),'after':new.get(id)})
    return rows


class RoundAudit:
    version='immutable-round-lineage-v1'
    def __init__(self,training):
        self.training=Path(training);self.root=self.training.parent/'round_audit'
        self.root.mkdir(parents=True,exist_ok=True)
        p=self.root/'history_guard.json';self.guards=read(p)['files'] if p.exists() else {}

    def verify(self):
        for relative,digest in self.guards.items():
            path=self.training/relative
            if not path.exists() or sha(path)!=digest:raise ValueError('Historical snapshot changed: '+relative)

    def before(self,n):self.verify()

    def after(self,n):
        self.verify();folder=self.training/'questions'/f'{n:03d}'
        origins={};prior=Schema().model_dump();prior_f=[]
        baseline=self.training.parent/'initial_state.json'
        if baseline.exists():
            state=read(baseline)
            prior=state['schema'];prior_f=state['functions'];origins=state['origins'].copy()
        for j in range(1,n):
            f=self.training/'questions'/f'{j:03d}'
            if not (f/'result.json').exists():continue
            sc=read(f/'schema_adopted.json');fs=read(f/'functions_adopted.json')
            for kind,items in {**sc,'functions':fs}.items():
                for item in items:
                    key=kind+':'+item['id'];origins.setdefault(key,{'first_round':j})
            prior,prior_f=sc,fs
        initial=read(folder/'schema_draft.json');initial_f=read(folder/'initial/functions.json') if (folder/'initial/functions.json').exists() else prior_f
        adopted=read(folder/'schema_adopted.json');adopted_f=read(folder/'functions_adopted.json')
        previous={**prior,'functions':prior_f};start={**initial,'functions':initial_f};end={**adopted,'functions':adopted_f}
        candidate=None
        if (folder/'schema_candidate.json').exists():
            cf=initial_f
            if (folder/'repair_patch.json').exists():
                patch=read(folder/'repair_patch.json')['function_patch']
                proposed={f['id']:f for f in initial_f if f['id'] not in patch['remove_ids']}
                proposed.update({f['id']:f for f in patch['upsert']});cf=list(proposed.values())
            candidate={**read(folder/'schema_candidate.json'),'functions':cf}
        stages={'draft_and_compose':changes(previous,start,origins,n),
            'repair_proposed':changes(start,candidate,origins,n) if candidate is not None else [],
            'repair_adopted':changes(start,end,origins,n),'cumulative_adopted':changes(previous,end,origins,n)}
        result=read(folder/'result.json')
        record={'sequence':n,'question_id':result['question_id'],'initial':result['initial'],'final':result['final'],
            'repair_attempted':(folder/'repair_patch.json').exists() or (folder/'repair_error.json').exists(),
            'candidate_exists':candidate is not None,'repair_gate':read(folder/'repair_gate.json') if (folder/'repair_gate.json').exists() else None,
            'stages':stages,'historical_files_unchanged':True,
            'earlier_definitions_changed_by_adopted_repair':[r for r in stages['repair_adopted'] if r['affects_earlier_definition']],
            'note':'Snapshot immutability is distinct from later cumulative definition changes; proposed changes may be rejected.'}
        p=self.root/f'{n:03d}.json'
        if p.exists() and read(p)!=record:raise ValueError('Round audit changed on resume: '+str(n))
        s.save(p,record)
        for p in folder.rglob('*.json'):
            if 'cache' in p.parts:continue
            if p.name.startswith(('schema','functions','function_candidates')) or p.name in ('result.json','graph_adopted.json'):
                self.guards[str(p.relative_to(self.training))]=sha(p)
        s.save(self.root/'history_guard.json',{'status':'passed','files':self.guards,'guarded_files':len(self.guards),'last_round':n})
        rows=[read(p) for p in sorted(self.root.glob('[0-9][0-9][0-9].json'))]
        s.save(self.root/'summary.json',{'rounds':len(rows),'historical_files_unchanged':True,
            'rounds_repair_changed_earlier_definitions':[r['sequence'] for r in rows if r['earlier_definitions_changed_by_adopted_repair']],
            'rounds_any_adopted_change_to_earlier_definitions':[r['sequence'] for r in rows if any(x['affects_earlier_definition'] for x in r['stages']['cumulative_adopted'])]})
