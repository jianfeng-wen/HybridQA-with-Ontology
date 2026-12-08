"""Conservative, source-evidenced physical units; no inferred conversions."""
from copy import deepcopy
from decimal import Decimal
import re
from typing import Literal
from . import sequential_schema_v4 as s

# Exact lexical unit forms, not domain classes or expected answer values.
FORMS={'km2':r'km\s*[2²]|square\s+kilomet(?:er|re)s?',
       'm2':r'm\s*[2²]|square\s+met(?:er|re)s?',
       'mi2':r'sq\.?\s*mi\b|square\s+miles?',
       'km':r'km\b|kilomet(?:er|re)s?',
       'm':r'met(?:er|re)s?', 'kg':r'kg\b|kilograms?',
       'g':r'grams?', 'litre':r'lit(?:er|re)s?',
       'hour':r'hours?', 'minute':r'minutes?', 'second':r'seconds?'}
PATTERNS={name:re.compile(r'(?<!\w)(?P<number>[+-]?\d[\d,]*(?:\.\d+)?)\s*(?:'+form+r')(?!\w)',re.I)
          for name,form in FORMS.items()}


class QuantityUnit(s.QuantityUnit):
    kind:Literal['currency','count','percent','ratio','scalar','unknown','physical']


class DataFact(s.DataFact):
    unit:QuantityUnit|None=None


class InstanceGraph(s.InstanceGraph):
    data_facts:list[DataFact]


def physical_mentions(material):
    mentions=[]
    for sid,text in material.items():
        for name,pattern in PATTERNS.items():
            for m in pattern.finditer(text):
                mentions.append({'unit':name,'number':format(Decimal(m.group('number').replace(',','')),'f'),
                    'evidence':{'source_id':sid,'quote':m.group(0)}})
    return mentions


def validate_physical(unit,material):
    if unit['unit'] not in FORMS or Decimal(unit['multiplier'])!=1:
        raise ValueError('Unsupported physical unit/conversion; retain original unit with multiplier 1')
    s.check_evidence(unit['evidence'],material)
    if not unit['evidence'] or not any(PATTERNS[unit['unit']].search(e['quote']) for e in unit['evidence']):
        raise ValueError('Physical unit needs explicit number-unit source evidence')


def check_graph(value,schema,material):
    original=InstanceGraph.model_validate(value).model_dump();shadow=deepcopy(original)
    props={p['id']:p for p in schema['data_properties']}
    for f in shadow['data_facts']:
        if (f.get('unit') or {}).get('kind')=='physical':
            validate_physical(f['unit'],material)
            if props.get(f['predicate'],{}).get('numeric_role') in ('identifier','scalar'):
                raise ValueError('Physical quantity conflicts with identifier/scalar schema role')
            # The old validator checks types/endpoints/source evidence. Physical
            # metadata is checked above and restored intact, never treated as scalar.
            f['unit']['kind']='unknown'
    s.check_graph(shadow,schema,material)
    return original


def quarantine_graph(value,schema,material):
    raw=InstanceGraph.model_validate(value).model_dump()
    clean={'entities':[],'object_facts':[],'data_facts':[],'issues':list(raw['issues'])};rejected=[]
    for entity in raw['entities']:
        try:check_graph({**clean,'entities':[entity],'object_facts':[],'data_facts':[]},schema,material);clean['entities'].append(entity)
        except (ValueError,KeyError,ArithmeticError) as exc:rejected.append({'kind':'entity','item':entity,'reason':str(exc)})
    for group in ('object_facts','data_facts'):
        for fact in raw[group]:
            try:
                check_graph({'entities':clean['entities'],'object_facts':[],'data_facts':[],group:[fact]},schema,material)
                clean[group].append(fact)
            except (ValueError,KeyError,ArithmeticError) as exc:rejected.append({'kind':group,'item':fact,'reason':str(exc)})
    check_graph(clean,schema,material);clean['quarantined']=rejected
    clean['issues'].extend('Quarantined '+x['item']['id']+': '+x['reason'] for x in rejected)
    return clean
