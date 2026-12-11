"""Deterministic records-boundary decomposition on validated pipelines."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import load_inputs,model_roles,role_environment,score
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.function_catalog_policy_v6 import check_proposal,exercise,select_catalog
from fibo_hybridqa.function_semantic_audit_v6 import audit
from fibo_hybridqa.grounding_patterns_v6 import summarize_grounding
from fibo_hybridqa.grounding_reuse_v6 import probe_arguments
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.paper_function_agent_v6 import run_agent
from fibo_hybridqa.pipeline_decomposition_v6 import split_pipeline


CASES={
    3:{'target':'get_club_cup_winners_cup_win_years','boundary':'titles',
       'helper':'club_cup_title_records','downstream':'title_edition_years',
       'probe':{'club_name':'Sampdoria'}},
    4:{'target':'get_player_season_home_ground','boundary':'clubs',
       'helper':'player_season_club_records','downstream':'stadium_name_from_club_records',
       'probe':{'player_name':'Peter Lamptey','season_year':1973}},
    14:{'target':'get_city_population_by_club','boundary':'cities',
        'helper':'club_city_records','downstream':'city_population_from_city_records',
        'probe':{'club_name':'Naftan'}},
    15:{'target':'get_defending_champion_by_season_ordinal','boundary':'matching_seasons',
        'helper':'league_season_records_by_ordinal','downstream':'defending_champion_from_season_records',
        'probe':{'season_ordinal':18}},
    6:{'target':'get_home_city_tribal_language_by_stadium','boundary':'clubs',
       'helper':'stadium_club_records','downstream':'tribal_language_from_club_records',
       'probe':{'stadium_name':'Uyo Township Stadium'}},
    19:{'target':'get_player_nation','boundary':'player',
        'helper':'player_record_by_name','downstream':'nation_from_player_records',
        'probe':'auto'},
    23:{'target':'get_stadium_by_type_location_and_tenancy','boundary':'tenancies',
        'helper':'stadium_tenancy_records','downstream':'stadium_name_from_tenancy_records',
        'probe':{'stadium_type':'multi-purpose stadium','location_state':'Penang',
                 'location_country':'Malaysia','hosted_team':'USM',
                 'period_start':2009,'period_end':2012}},
    24:{'target':'get_team_by_qualification_date','boundary':'participations_in_edition',
        'helper':'participation_records_by_edition','downstream':'team_from_participation_records',
        'probe':{'edition_label':'1997','qualification_date':'1 November 1996'}},
}


def answer_equivalent(left,right):
    if left is None or right is None:return left is right
    def value(answer):
        result=answer.get('value')
        return result[0] if isinstance(result,list) and len(result)==1 else result
    return value(left)==value(right)


def run(output,graph_root,source_train,indices):
    output.mkdir(parents=True,exist_ok=False)
    sources,questions,gold,metric=load_inputs('train')
    agent_prompt=(ROOT/'prompts/function_pipeline_hybridqa_v6/agent.md').read_text(encoding='utf-8')
    save(output/'manifest.json',{'version':'deterministic-decomposition-pilot-v1',
        'created_at':datetime.now().astimezone().isoformat(),'indices':indices,
        'graph_root':str(graph_root),'source_train':str(source_train),
        'scope':'deterministic records-boundary split; function equivalence + Agent scoring',
        'gold_sent_to_agent':False,'model_roles':model_roles(),'cases':{str(k):CASES[k] for k in indices}})
    client=ModelClient(role_environment('main'));rows=[]
    try:
        for n in indices:
            case=CASES[n];q=questions[n-1];folder=output/f'{n:03d}';folder.mkdir()
            graph=json.loads((graph_root/f'{n:03d}/graph.json').read_text(encoding='utf-8'))
            schema=json.loads((source_train/f'questions/{n:03d}/schema_adopted.json').read_text(encoding='utf-8'))
            material={}
            for previous_question in questions[:n]:material.update(s.source_material(sources[previous_question['context_id']]))
            library=json.loads((source_train/f'questions/{n:03d}/functions_adopted.json').read_text(encoding='utf-8'))
            target=next(f for f in library if f['id']==case['target'])
            helper,downstream=split_pipeline(target,case['boundary'],case['helper'],case['downstream'],schema)
            probe=probe_arguments(helper,graph,schema) if case['probe']=='auto' else case['probe']
            if probe is None:raise ValueError('Could not derive automatic probe for '+helper['id'])
            baseline=run_function(target,probe,schema,graph)
            helper_names={p['name'] for p in helper['parameters']}
            helper_probe={k:v for k,v in probe.items() if k in helper_names}
            helper_result=run_function(helper,helper_probe,schema,graph)
            downstream_names={p['name'] for p in downstream['parameters']}-{'input_records'}
            downstream_args={'input_records':helper_result['value'],
                **{k:v for k,v in probe.items() if k in downstream_names}}
            downstream_result=run_function(downstream,downstream_args,schema,graph)
            proposal={'upsert':[helper,downstream],'remove_ids':[],'rationale':case['helper'],
                'tests':[
                    {'function_id':helper['id'],'arguments':helper_probe,
                     'purpose':'Records boundary fixture','answers_question':False,'expectation':'nonempty'},
                    {'function_id':downstream['id'],'arguments':downstream_args,
                     'purpose':'Downstream records consumption','answers_question':True,'expectation':'nonempty'}]}
            checked=check_proposal([],proposal,schema,material)
            records=exercise(client,q['question'],schema,graph,[helper,downstream],checked['tests'],folder/'cache')
            available,report=select_catalog([],checked,[helper,downstream],records,schema,material)
            semantic=audit(available,records);grounding=summarize_grounding(semantic)
            baseline_trace=run_agent(client,agent_prompt,q['question'],schema,graph,folder/'cache',functions=[target])
            decomposed_trace=run_agent(client,agent_prompt,q['question'],schema,graph,folder/'cache',
                functions=[helper,downstream])
            baseline_metrics=score(baseline_trace,gold[q['id']],metric)
            decomposed_metrics=score(decomposed_trace,gold[q['id']],metric)
            row={'sequence':n,'status':'completed','probe':probe,'baseline_value':baseline['value'],
                'decomposed_value':downstream_result['value'],
                'function_equivalent':baseline['value']==downstream_result['value'],
                'helper_record_count':len(helper_result['value']),
                'accepted_upsert_ids':report['accepted_upsert_ids'],
                'pattern_counts':grounding['pattern_counts'],
                'simple_pattern_count':sum(grounding['pattern_counts'].get(x,0)
                    for x in ('specialization','adaptation')),
                'baseline_agent':{'answer':baseline_trace.get('answer'),'metrics':baseline_metrics,
                    'answer_functions':baseline_trace.get('answer_functions',[])},
                'decomposed_agent':{'answer':decomposed_trace.get('answer'),'metrics':decomposed_metrics,
                    'answer_functions':decomposed_trace.get('answer_functions',[])}}
            row['agent_answer_equal']=answer_equivalent(
                row['baseline_agent']['answer'],row['decomposed_agent']['answer'])
            save(folder/'proposal.json',proposal);save(folder/'helper.json',helper);save(folder/'downstream.json',downstream)
            save(folder/'function_tests.json',records);save(folder/'catalog_validation.json',report)
            save(folder/'function_grounding_summary.json',grounding)
            save(folder/'baseline_agent_trace.json',baseline_trace);save(folder/'decomposed_agent_trace.json',decomposed_trace)
            save(folder/'result.json',row);rows.append(row);print('DONE '+str(n)+' eq='+str(row['function_equivalent'])+
                ' simple='+str(row['simple_pattern_count']),flush=True)
    finally:client.close()
    metrics={'selected':len(rows),'function_equivalent':sum(r['function_equivalent'] for r in rows),
        'accepted_downstream':sum(bool(r['accepted_upsert_ids']) for r in rows),
        'questions_with_simple_pattern':sum(r['simple_pattern_count']>0 for r in rows),
        'agent_answer_equal':sum(r['agent_answer_equal'] for r in rows),
        'baseline_em':sum(r['baseline_agent']['metrics']['em'] for r in rows)/len(rows),
        'decomposed_em':sum(r['decomposed_agent']['metrics']['em'] for r in rows)/len(rows),
        'baseline_f1':sum(r['baseline_agent']['metrics']['f1'] for r in rows)/len(rows),
        'decomposed_f1':sum(r['decomposed_agent']['metrics']['f1'] for r in rows)/len(rows)}
    save(output/'results.json',{'metrics':metrics,'results':rows})
    lines=['# 确定性 Repair-side decomposition','',f"样本：{len(rows)}；问题/Gold 未进入函数生成。",'',
        f"- 函数级等价：{metrics['function_equivalent']}/{len(rows)}",
        f"- 下游工具准入：{metrics['accepted_downstream']}/{len(rows)}",
        f"- 产生简单模式的题：{metrics['questions_with_simple_pattern']}/{len(rows)}",
        f"- Agent 答案一致：{metrics['agent_answer_equal']}/{len(rows)}",
        f"- baseline EM/F1：{metrics['baseline_em']:.4f}/{metrics['baseline_f1']:.4f}",
        f"- decomposed EM/F1：{metrics['decomposed_em']:.4f}/{metrics['decomposed_f1']:.4f}",'',
        '| 题 | 等价 | helper records | patterns | baseline answer | decomposed answer |','|---:|---|---:|---|---|---|']
    for r in rows:lines.append(f"| {r['sequence']} | {r['function_equivalent']} | {r['helper_record_count']} | "
        f"{json.dumps(r['pattern_counts'],ensure_ascii=False)} | {json.dumps(r['baseline_agent']['answer'],ensure_ascii=False)} | "
        f"{json.dumps(r['decomposed_agent']['answer'],ensure_ascii=False)} |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(metrics,ensure_ascii=False,indent=2),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--graph-root',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,required=True)
    parser.add_argument('--indices',type=int,nargs='+',required=True)
    args=parser.parse_args();run(args.output,args.graph_root,args.source_train,args.indices)


if __name__=='__main__':
    main()
