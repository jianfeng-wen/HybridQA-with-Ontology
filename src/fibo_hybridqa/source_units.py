"""Question-independent source unit attribution, reused by typed graph builds.

The model assigns caption/header scope. Code validates references and applies only
those assignments, never selecting a multiplier from a reference answer.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from pydantic import Field
from . import sequential_schema_v2 as s


class SourceUnit(s.QuantityUnit):
    id: str


class UnitBinding(s.Strict):
    cell_aliases: list[str]
    unit_id: str


class SourceUnits(s.Strict):
    units: list[SourceUnit]
    bindings: list[UnitBinding]
    issues: list[str] = Field(default_factory=list)


class CompactFact(s.DataFact):
    unit_ref: str | None = None


class CompactGraph(s.InstanceGraph):
    data_facts: list[CompactFact]


def number(text):
    text = text.strip().replace(',', '').replace('\u2212','-')
    text = re.sub(r'^[\$£€¥]\s*', '', text)
    text = re.sub(r'\s*%$', '', text)
    if text.startswith('(') and text.endswith(')'):text='-'+text[1:-1]
    try:
        value=Decimal(text)
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def unit_inputs(source):
    cells=[]
    for cell in source['table']['cells']:
        if number(cell['raw_text']) is not None:
            cells.append({'alias':'c'+str(len(cells)),**cell})
    return cells


def validate_context(value, source):
    units={u['id']:u for u in value['units']}
    if len(units)!=len(value['units']):raise ValueError('Duplicate unit ID')
    cells=unit_inputs(source)
    aliases={c['alias'] for c in cells}
    assigned=[]
    for binding in value['bindings']:
        if binding['unit_id'] not in units:raise ValueError('Unknown unit catalog ID')
        assigned+=binding['cell_aliases']
    if len(assigned)!=len(set(assigned)) or set(assigned)!=aliases:
        raise ValueError('Assign every numeric cell alias exactly once; use unknown instead of omitting')
    # Reuse unit validation on temporary generic numeric records, without domain classes.
    fake_schema={'data_properties':[{'id':'value','datatype':'decimal','numeric_role':'unspecified'}]}
    for uid,u in units.items():
        unit={k:v for k,v in u.items() if k!='id'}
        s.validate_quantities({'data_facts':[{'id':uid,'predicate':'value','unit':unit}]},fake_schema,s.source_material(source))
    return value


def expand_graph(value, source, schema, context):
    graph=deepcopy(value)
    units={u['id']:{k:v for k,v in u.items() if k!='id'} for u in context['units']}
    cells={c['alias']:c for c in unit_inputs(source)}
    by_source={cells[a]['id']:b['unit_id'] for b in context['bindings'] for a in b['cell_aliases']}
    numeric_cells={c['id']:number(c['raw_text']) for c in cells.values()}
    props={p['id']:p for p in schema['data_properties']}
    for fact in graph['data_facts']:
        ref=fact.pop('unit_ref',None)
        p=props.get(fact['predicate'])
        if not p or p['datatype'] not in ('integer','decimal'):
            fact['unit']=None
            continue
        if ref not in units:raise ValueError('Numeric fact '+fact['id']+' must name a supplied unit_ref')
        cited_numeric={numeric_cells[e['source_id']] for e in fact['evidence'] if e['source_id'] in numeric_cells}
        if cited_numeric and number(fact['value']) not in cited_numeric:
            raise ValueError('Numeric fact '+fact['id']+' must preserve its cited cell REPORTED value; no pre-scaling/calculated answers')
        matched={by_source[e['source_id']] for e in fact['evidence'] if e['source_id'] in numeric_cells
                 and numeric_cells[e['source_id']]==number(fact['value'])}
        if matched and (len(matched)!=1 or ref not in matched):
            raise ValueError('Fact '+fact['id']+' conflicts with source-cell unit binding; use '+str(sorted(matched)))
        fact['unit']=units[ref]
    return s.quarantine_graph(s.validate_quantities(graph,schema,s.source_material(source)),schema,s.source_material(source))


def build_graph(client, prompt, source, schema, cache):
    root=Path(__file__).resolve().parents[2]
    units_prompt=(root/'prompts/sequential_schema_v2/units.md').read_text(encoding='utf-8')
    context,unit_key=s.invoke(client,units_prompt,{'source':source,'numeric_cells':unit_inputs(source)},
                              SourceUnits,lambda x:validate_context(x,source),cache)
    # A primitive scalar is always available, just as xsd:integer is available.
    # It is not a domain concept or an inferred source amount unit. Without it
    # a table containing only scaled amounts can force a year into currency.
    context=deepcopy(context)
    if not any(u['kind']=='scalar' and Decimal(u['multiplier'])==1 for u in context['units']):
        if any(u['id']=='primitive_scalar' for u in context['units']):raise ValueError('Reserved scalar unit ID collision')
        context['units'].append({'id':'primitive_scalar','kind':'scalar','unit':'scalar','multiplier':'1','evidence':[]})
    cells={c['alias']:c for c in unit_inputs(source)}
    bindings={cells[a]['id']:b['unit_id'] for b in context['bindings'] for a in b['cell_aliases']}
    graph,key=s.invoke(client,prompt,{'source':source,'schema':schema,'source_units':context['units'],
                        'source_cell_unit_bindings':bindings},CompactGraph,
                        lambda x:expand_graph(x,source,schema,context),cache)
    return graph,key,{'request_key':unit_key,**context}
