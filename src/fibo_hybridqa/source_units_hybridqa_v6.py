"""Source-complete unit catalog and local-error isolation for graph extraction."""
from copy import deepcopy
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import re
from pydantic import Field
from . import sequential_schema_v4 as s
from .source_units_hybridqa_v5 import number,unit_inputs
from .physical_units_v6 import (QuantityUnit,DataFact,InstanceGraph,physical_mentions,
                               validate_physical,quarantine_graph,FORMS)
from .graph_identity_v6 import normalize_graph_ids,canonicalize_fact_ids
from .domain_graph_v6 import column_candidates
from .football_paths_v6 import extraction_plan, reconcile


class SourceUnit(QuantityUnit):
    id:str


class UnitBinding(s.Strict):
    cell_aliases:list[str]
    unit_id:str


class SourceUnits(s.Strict):
    units:list[SourceUnit]
    bindings:list[UnitBinding]
    issues:list[str]=Field(default_factory=list)


class CompactFact(DataFact):
    unit_ref:str|None=None


class CompactGraph(InstanceGraph):
    data_facts:list[CompactFact]
    issues:list[str]=Field(default_factory=list,max_length=32)


def validate_context(value,source):
    material=s.source_material(source);value=deepcopy(value);units={};audit=[]
    fake={'data_properties':[{'id':'value','datatype':'decimal','numeric_role':'unspecified'}]}
    for u in value['units']:
        u=deepcopy(u);uid=u['id']
        if uid in units:
            if units[uid]!=u:
                units[uid]={'id':uid,'kind':'unknown','unit':'unknown','multiplier':'1','evidence':[]}
            audit.append({'code':'duplicate_unit_id','unit_id':uid});continue
        try:
            if u['kind']=='physical':
                matches=[name for name,pattern in FORMS.items() if re.fullmatch(pattern,u['unit'],re.I)]
                if len(matches)==1:u['unit']=matches[0]
                validate_physical(u,material)
            else:s.validate_quantities({'data_facts':[{'id':uid,'predicate':'value','unit':{k:v for k,v in u.items() if k!='id'}}]},fake,material)
        except (ValueError,ArithmeticError) as exc:
            audit.append({'code':'invalid_unit','unit_id':uid,'reason':str(exc)})
            u.update(kind='unknown',unit='unknown',multiplier='1',evidence=[])
        units[uid]=u
    def ensure(base,kind,unit,evidence):
        for uid,u in units.items():
            if u['kind']==kind and u['unit']==unit and Decimal(u['multiplier'])==1:return uid
        uid=base
        while uid in units:uid+='_'  # stable reserved-name collision handling
        units[uid]={'id':uid,'kind':kind,'unit':unit,'multiplier':'1','evidence':evidence}
        return uid
    scalar=ensure('primitive_scalar','scalar','scalar',[])
    unknown=ensure('unverified_unit','unknown','unknown',[])
    mentions=physical_mentions(material)
    for name in sorted({m['unit'] for m in mentions}):
        evidence=[]
        for m in mentions:
            if m['unit']==name and m['evidence'] not in evidence:evidence.append(m['evidence'])
        ensure('physical_'+name,'physical',name,evidence[:3])
    cells=unit_inputs(source);aliases={c['alias'] for c in cells};by_id={c['id']:c['alias'] for c in cells};proposed=defaultdict(set)
    for binding in value['bindings']:
        for raw in binding['cell_aliases']:
            alias=raw if raw in aliases else by_id.get(raw)
            if alias is None:
                audit.append({'code':'discarded_non_numeric_alias','alias':raw});continue
            uid=binding['unit_id']
            if uid not in units:audit.append({'code':'unknown_binding_unit','alias':alias,'unit_id':uid});uid=unknown
            proposed[alias].add(uid)
    bindings=[]
    for cell in cells:
        choices=proposed[cell['alias']]
        uid=next(iter(choices)) if len(choices)==1 else unknown
        if len(choices)!=1:audit.append({'code':'missing_or_conflicting_binding','alias':cell['alias']})
        bindings.append({'cell_aliases':[cell['alias']],'unit_id':uid})
    return {'units':list(units.values()),'bindings':bindings,'issues':value['issues'],
            'catalog_repairs':audit,'physical_mentions':mentions,'scalar_unit_id':scalar,'unknown_unit_id':unknown}


def expand_graph(value,source,schema,context):
    graph,identity=normalize_graph_ids(value,schema,source['context_id'])
    material=s.source_material(source)
    evidence_audit=[]
    for group in ('entities','object_facts','data_facts'):
        evidence_audit.extend(s.repair_evidence_spacing(graph[group],material))
    units={u['id']:{k:v for k,v in u.items() if k!='id'} for u in context['units']}
    cells={c['alias']:c for c in unit_inputs(source)}
    by_source={cells[a]['id']:b['unit_id'] for b in context['bindings'] for a in b['cell_aliases']}
    numeric={c['id']:number(c['raw_text']) for c in cells.values()}
    props={p['id']:p for p in schema['data_properties']};audit=[];rejected=[];facts=[]
    for fact in graph['data_facts']:
        f=deepcopy(fact);ref=f.pop('unit_ref',None);p=props.get(f['predicate'])
        if not p or p['datatype'] not in ('integer','decimal'):
            f['unit']=None;facts.append(f);continue
        parsed=number(f['value'])
        if parsed is None:rejected.append({'kind':'data_facts','item':f,'reason':'Invalid reported numeric literal'});continue
        cited={numeric[e['source_id']] for e in f['evidence'] if e['source_id'] in numeric}
        if cited and parsed not in cited:
            rejected.append({'kind':'data_facts','item':f,'reason':'Numeric value differs from cited reported cell magnitude'});continue
        matched={by_source[e['source_id']] for e in f['evidence'] if e['source_id'] in numeric and numeric[e['source_id']]==parsed}
        physical=[m for m in physical_mentions({e['source_id']:e['quote'] for e in f['evidence']}) if Decimal(m['number'])==parsed]
        physical_names={m['unit'] for m in physical}
        chosen=ref if ref in units else None
        if len(matched)==1:chosen=next(iter(matched))
        if len(physical_names)==1:
            name=next(iter(physical_names));chosen=next((uid for uid,u in units.items() if u['kind']=='physical' and u['unit']==name),None)
        if chosen is None and ref:
            aliases=[uid for uid,u in units.items() if u['unit'].casefold()==str(ref).casefold()]
            if len(aliases)==1:chosen=aliases[0]
        if p.get('numeric_role') in ('identifier','scalar') and not physical_names:
            chosen=context['scalar_unit_id']
        if chosen is None:chosen=context['unknown_unit_id']
        if units[chosen]['kind']=='physical' and physical_names!={units[chosen]['unit']}:
            chosen=context['unknown_unit_id']
        if p.get('numeric_role')=='quantity' and units[chosen]['kind']=='scalar':chosen=context['unknown_unit_id']
        if chosen!=ref or units[chosen]['kind']=='unknown':
            audit.append({'code':'unit_reference_repaired' if units[chosen]['kind']!='unknown' else 'unit_unverified',
                'fact_id':f['id'],'model_unit_ref':ref,'resolved_unit_ref':chosen,'unit':units[chosen]['unit']})
        f['value']=format(parsed,'f');f['unit']=deepcopy(units[chosen])
        if f['unit']['kind']=='unknown' and p.get('numeric_role') not in ('identifier','scalar'):
            from .grounding_v6 import evidenced_unit
            derived=evidenced_unit(f,p)
            if derived is not None:
                f['unit']=derived
                audit[:]=[row for row in audit if not (row.get('fact_id')==f['id'] and row['code']=='unit_unverified')]
                audit.append({'code':'source_quantity_parsed','fact_id':f['id'],
                              'parser':'quantulum3','unit':derived})
        facts.append(f)
    graph['data_facts']=facts
    date_audit=[]
    date_props={p['id']:p for p in schema['data_properties'] if p.get('datatype')=='date'}
    for fact in graph['data_facts']:
        if fact['predicate'] not in date_props:continue
        from .grounding_v6 import canonical_date
        canonical=canonical_date(fact['value'])
        if canonical is not None and canonical!=fact['value']:
            date_audit.append({'fact_id':fact['id'],'original_value':fact['value'],
                'effective_value':canonical,'parser':'dateutil'})
            fact['value']=canonical
    graph, role_review = reconcile(schema, source, graph)
    clean=quarantine_graph(graph,schema,material)
    clean['quarantined'].extend(role_review.pop('quarantined'))
    clean['football_review'] = role_review
    final_ids=canonicalize_fact_ids(clean,source['context_id'])
    for row in identity['id_map']:
        if row['kind']!='entity':row['generated_id']=final_ids.get(row['generated_id'],row['generated_id'])
    for row in audit:row['fact_id']=final_ids.get(row['fact_id'],row['fact_id'])
    binding_report=deepcopy(identity['binding_report'])
    extra_issues=[]
    for issue in rejected:
        severity='critical' if issue['kind']=='object_facts' else 'warning'
        extra_issues.append({'code':'graph_schema_validation','severity':severity,
            'kind':issue['kind'],'item_id':issue['item'].get('id'),
            'message':issue['reason']})
    binding_report['post_validation_quarantine_count']=len(rejected)
    binding_report['evidence_repair_count']=len(evidence_audit)
    binding_report['date_normalization_count']=len(date_audit)
    binding_report['issues'].extend(extra_issues)
    binding_report['critical_count']+=sum(row['severity']=='critical' for row in extra_issues)
    binding_report['passed']=binding_report['critical_count']==0
    clean['quarantined'].extend(identity['quarantined_references']+rejected)
    clean['schema_boundary_omissions']=deepcopy(identity.get('schema_boundary_omissions',[]))
    clean['identity_normalization']={'strategy':identity['strategy'],
        'binding_trace_count':len(identity.get('bindings',[])),
        'id_map_count':len(identity.get('id_map',[])),
        'quarantined_reference_count':len(identity.get('quarantined_references',[]))}
    clean['unit_resolution_issues']=audit
    clean['evidence_normalizations']=evidence_audit
    clean['date_resolution_issues']=date_audit
    clean['binding_report']=binding_report
    return clean


def build_graph(client,prompt,source,schema,cache,*,recheck=None):
    root=Path(__file__).resolve().parents[2]
    unit_prompt=(root/'prompts/function_pipeline_hybridqa_v6/units.md').read_text(encoding='utf-8')
    context,unit_key=s.invoke(client,unit_prompt,{'source':source,'numeric_cells':unit_inputs(source)},
        SourceUnits,lambda v:validate_context(v,source),cache)
    cells={c['alias']:c for c in unit_inputs(source)}
    bindings={cells[a]['id']:b['unit_id'] for b in context['bindings'] for a in b['cell_aliases']}
    from .graph_bindings_v4 import binding_issues
    payload={'source':source,'schema':schema,'source_units':context['units'],
             'source_cell_unit_bindings':bindings}
    plans = extraction_plan(schema, source)
    if plans:
        payload['row_and_passage_plans'] = plans
        prompt += ('\nReview every applicable data row for these schema paths. Use one shared association '
                   'per observation, cite each participant cell and bind the correct year on that record. '
                   'Keep club lists scoped to their record. Never transfer a kit manufacturer into an '
                   'empty sponsor cell. Verify home grounds against linked team pages and keep dated tenancy '
                   'distinct from current home ground. For playing history inspect the linked biography '
                   'of that person, not a teammate. Distinguish playing from managing a club. A country '
                   'of play alone does not establish club nationality. Plans are optional checks, not evidence.')
    candidates = column_candidates(schema, source)
    if candidates:
        payload['column_role_candidates'] = candidates
        prompt += ('\nColumn hints use exact header labels only. Check domain, range, row and '
                   'time scope before using a role. Keep adjacent columns with different meanings '
                   'separate, even when their values have the same type. Hints are neither mandatory '
                   'nor exhaustive. Continue extracting evidence from all linked passages.')
    if recheck:
        payload['source_recheck'] = recheck
        prompt += ('\nReview the listed source addresses against the current Schema in addition to all '
                   'other rows and passages. Diagnostics from a prior extraction are not evidence. '
                   'A missing citation may be appropriate. Preserve supported facts and their scope. '
                   'Never fill a cardinality gap by guessing. Report unresolved gaps as issues.')
    from .segmented_graph_v6 import build as segmented_build
    graph,key=segmented_build(client,prompt,payload,schema,source,context,cache,CompactGraph,expand_graph)
    graph['binding_issues']=binding_issues(schema,graph)
    graph['build_request_keys']=[key]
    cited={e['source_id'] for kind in ('entities','object_facts','data_facts') for f in graph[kind] for e in f.get('evidence',[])}
    graph['construction_quality']={'schema_expressivity_observations':graph.get('issues',[]),
        'build_fidelity':{'entity_count':len(graph['entities']),'object_fact_count':len(graph['object_facts']),
            'data_fact_count':len(graph['data_facts']),'cited_source_count':len(cited),
            'quarantined_count':len(graph.get('quarantined',[])),'binding_issues':graph['binding_issues'],
            'binding_report':graph.get('binding_report',{})},
        'interpretation':'Source citation counts are not completeness or semantic accuracy measurements; inspect missing concepts, qualifiers, identity and conflicts.'}
    return graph,key,{'request_key':unit_key,**context}
