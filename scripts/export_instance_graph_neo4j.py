"""Export custom instance graphs to self-contained Cypher (no APOC/driver).

Only writes export files. Does not connect to or alter a Neo4j database.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path


def ident(value):return '`'+value.replace('`','``')+'`'


def literal(value):
    if isinstance(value,dict):return '{'+', '.join(ident(k)+': '+literal(v) for k,v in value.items())+'}'
    if isinstance(value,list):return '['+', '.join(literal(v) for v in value)+']'
    return json.dumps(value,ensure_ascii=False,allow_nan=False)


def packed(value):return json.dumps(value,ensure_ascii=False,separators=(',',':'))


def convert(graph,graph_id):
    ids={e['id'] for e in graph['entities']}
    if len(ids)!=len(graph['entities']):raise ValueError('Duplicate entity IDs')
    facts=defaultdict(list)
    for f in graph['data_facts']:
        if f['subject'] not in ids:raise ValueError('Data fact references missing entity')
        facts[f['subject']].append(f)
    nodes=defaultdict(list);edges=defaultdict(list)
    for e in graph['entities']:
        props={'entity_id':e['id'],'class_id':e['class_id'],'label':e['label'],
               'graph_id':graph_id,'context_id':graph.get('context_id',''),
               'evidence_json':packed(e['evidence']),'data_facts_json':packed(facts[e['id']])}
        grouped=defaultdict(list)
        for f in facts[e['id']]:grouped[f['predicate']].append(f)
        for predicate,values in grouped.items():
            # Prefix keeps source predicates separate from viewer metadata.
            props['data_'+predicate]=values[0]['value'] if len(values)==1 else [v['value'] for v in values]
            units=[v.get('unit') for v in values]
            if len(values)==1 and units[0]:
                props['data_'+predicate+'__unit']=units[0]['unit']
                props['data_'+predicate+'__multiplier']=units[0]['multiplier']
        nodes[e['class_id']].append({'uid':graph_id+':entity:'+e['id'],'props':props})
    fact_ids=[]
    for f in graph['object_facts']:
        if not {f['subject'],f['object']}<=ids:raise ValueError('Relation references missing entity')
        fact_ids.append(f['id'])
        edges[f['predicate']].append({'uid':graph_id+':relation:'+f['id'],
            'source':graph_id+':entity:'+f['subject'],'target':graph_id+':entity:'+f['object'],
            'props':{'fact_id':f['id'],'graph_id':graph_id,'evidence_json':packed(f['evidence'])}})
    if len(fact_ids)!=len(set(fact_ids)):raise ValueError('Duplicate relation IDs')
    return nodes,edges


def cypher(nodes,edges):
    blocks=[];aliases=[]
    for label,rows in sorted(nodes.items()):
        alias='nodes_'+str(len(aliases));aliases.append(alias)
        blocks.append('CALL {\n  UNWIND '+literal(rows)+' AS row\n'
            '  MERGE (n:HybridEntity:'+ident(label)+' {uid: row.uid})\n'
            '  SET n += row.props\n  RETURN count(*) AS '+alias+'\n}')
    for kind,rows in sorted(edges.items()):
        alias='relations_'+str(len(aliases));aliases.append(alias)
        blocks.append('CALL {\n  UNWIND '+literal(rows)+' AS row\n'
            '  MATCH (a:HybridEntity {uid: row.source}), (b:HybridEntity {uid: row.target})\n'
            '  MERGE (a)-[r:'+ident(kind)+' {uid: row.uid}]->(b)\n'
            '  SET r += row.props\n  RETURN count(*) AS '+alias+'\n}')
    if not blocks:raise ValueError('No graph entities to export')
    return '// Copy this entire file into Neo4j Browser/Query and execute once.\n'+'\n'.join(blocks)+'\nRETURN '+', '.join(aliases)+';\n'


def export(root,output):
    output.mkdir(parents=True,exist_ok=True);all_nodes=defaultdict(list);all_edges=defaultdict(list);records=[]
    for path in sorted(root.glob('questions/*/graph.json')):
        graph=json.loads(path.read_text(encoding='utf-8'));graph_id='v4:q'+path.parent.name
        nodes,edges=convert(graph,graph_id)
        name='q'+path.parent.name+'.cypher';(output/name).write_text(cypher(nodes,edges),encoding='utf-8')
        for k,v in nodes.items():all_nodes[k].extend(v)
        for k,v in edges.items():all_edges[k].extend(v)
        records.append({'graph_id':graph_id,'source':str(path.resolve()),'file':name,
            'entities':len(graph['entities']),'relationships':len(graph['object_facts']),
            'data_facts':len(graph['data_facts'])})
    if not records:raise ValueError('No questions/*/graph.json files found')
    (output/'all_graphs.cypher').write_text(cypher(all_nodes,all_edges),encoding='utf-8')
    (output/'export_manifest.json').write_text(json.dumps({'graphs':records,
        'mapping':'entities->nodes; object_facts->relationships; data_facts->node properties',
        'writes_to_database':False},ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(records,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    export(args.input,args.output)
