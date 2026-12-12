"""Run a stratified Build-only batch with binding and concept-path quality gates."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import load_inputs,model_roles,role_environment
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.graph_policy_v6 import build_graph
from fibo_hybridqa.graph_quality_v6 import assess_graph_quality,concept_path_probes
from fibo_hybridqa.build_snapshot_v6 import bind_manifest
from fibo_hybridqa.model_client_v4 import ModelClient
from fibo_hybridqa.question_archive_v6 import archived_question_ids


DEFAULT_SOURCE_TRAIN=ROOT/'outputs/schema_generalization_full35_test15_seed20261210_v1/train'
PROMPTS=ROOT/'prompts/function_pipeline_hybridqa_v6'


def implementation_hashes():
    paths=[ROOT/'scripts/run_build_generalization_batch_v1.py',
        ROOT/'src/fibo_hybridqa/graph_identity_v6.py',
        ROOT/'src/fibo_hybridqa/graph_quality_v6.py',
        ROOT/'src/fibo_hybridqa/source_units_hybridqa_v6.py',
        PROMPTS/'build.md',PROMPTS/'units.md']
    def digest(path):
        import hashlib
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return {str(path.relative_to(ROOT)):digest(path) for path in paths}


def prepare(output,source_train,indices):
    output.mkdir(parents=True,exist_ok=True)
    sources,questions,_,_=load_inputs('train')
    selection=json.loads((ROOT/'outputs/hybridqa_football_35_15_v1/prepared/selection_manifest.json').read_text(
        encoding='utf-8'))['splits']['train']['selection']
    group_by_sequence={row['sequence']:row['group'] for row in selection}
    archived=archived_question_ids()
    selected_ids={questions[n-1]['id'] for n in indices}
    conflict=selected_ids & archived
    if conflict:raise ValueError('Archived unsupported questions cannot enter optimization batch: '+repr(conflict))
    rows=[]
    for n in indices:
        folder=source_train/'questions'/f'{n:03d}'
        schema=json.loads((folder/'schema_adopted.json').read_text(encoding='utf-8'))
        coverage=json.loads((folder/'requirement_coverage.json').read_text(encoding='utf-8'))
        context=json.loads((folder/'initial/source_units.json').read_text(encoding='utf-8'))
        unit_key=context['request_key']
        cache_source=source_train/'cache'/(unit_key+'.json')
        if not cache_source.exists():raise ValueError('Missing cached Source Units: '+str(cache_source))
        target=output/f'{n:03d}'/'cache'/(unit_key+'.json')
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists():shutil.copy2(cache_source,target)
        question=questions[n-1]
        rows.append({'sequence':n,'question_id':question['id'],'context_id':question['context_id'],
            'group':group_by_sequence[n],'schema_sha256':s.digest(schema),
            'requirement_coverage_sha256':s.digest(coverage),'source_units_request_key':unit_key,
            'source_units_sha256':s.digest(context),
            'association_probe_count':len(concept_path_probes(schema,coverage)),
            'question_text_sent_to_build':False,'gold_sent_to_build':False})
    manifest=bind_manifest({'version':'build-generalization-batch-v1','created_at':datetime.now().astimezone().isoformat(),
        'source_train':str(source_train),'indices':indices,'scope':'Units -> Build -> binding/path quality only',
        'question_or_gold_sent_to_build':False,'compose_agent_repair_judge_executed':False,
        'model_roles':model_roles(),'implementation_sha256':implementation_hashes(),
        'archived_question_ids':sorted(archived),'rows':rows})
    path=output/'batch_manifest.json'
    if path.exists() and json.loads(path.read_text(encoding='utf-8'))!=manifest:
        raise ValueError('Batch protocol changed; choose a new output directory')
    save(path,manifest)
    return manifest


def finish_metrics(results):
    completed=[row for row in results if row['status']=='completed']
    retained=sum(row.get('retained_item_count',0) for row in completed)
    quarantined=sum(row.get('quarantine_item_count',0) for row in completed)
    denom=retained+quarantined
    probe_count=sum(row.get('probe_count',0) for row in completed)
    passed_probe_count=sum(row.get('passed_probe_count',0) for row in completed)
    association_instances=sum(row.get('association_instance_count',0) for row in completed)
    complete_instances=sum(row.get('complete_instance_count',0) for row in completed)
    critical_questions=sum(row.get('critical_count',0)>0 for row in completed)
    omission_count=sum(row.get('schema_boundary_omission_count',0) for row in completed)
    coverage_unverified=sum(row.get('requirements_coverage_unverified',False) for row in completed)
    return {
        'selected':len(results),'completed':len(completed),
        'build_success_rate':len(completed)/len(results) if results else None,
        'retained_item_count':retained,'quarantine_item_count':quarantined,
        'isolation_rate':quarantined/denom if denom else 0.0,
        'critical_question_count':critical_questions,
        'critical_question_rate':critical_questions/len(completed) if completed else None,
        'reified_repair_count':sum(row.get('reified_repair_count',0) for row in completed),
        'probe_count':probe_count,'passed_probe_count':passed_probe_count,
        'path_probe_pass_rate':passed_probe_count/probe_count if probe_count else None,
        'association_instance_count':association_instances,
        'complete_association_instance_count':complete_instances,
        'association_completion_rate':complete_instances/association_instances if association_instances else None,
        'schema_boundary_omission_count':omission_count,
        'requirements_coverage_unverified_question_count':coverage_unverified,
    }


def report(output,manifest,results):
    metrics=finish_metrics(results)
    save(output/'results.json',{'snapshot_id':manifest.get('snapshot_id'),
        'metrics':metrics,'results':results})
    lines=['# 小批量建图普适性验证','',f"样本：{len(results)} 题；只执行 Units、Build、binding/path quality。",
        '问题和 Gold 均未进入 Build。','','## 汇总','',
        f"- Build 成功：{metrics['completed']}/{metrics['selected']}",
        f"- 隔离事实率：{metrics['isolation_rate']:.2%}",
        f"- critical 题数：{metrics['critical_question_count']}/{metrics['completed']}",
        f"- 路径探针通过率：{metrics['passed_probe_count']}/{metrics['probe_count']}",
        f"- 关联实例完整率：{metrics['complete_association_instance_count']}/{metrics['association_instance_count']}",
        f"- Schema 边界省略：{metrics['schema_boundary_omission_count']}",
        f"- Requirements coverage 未验证题数：{metrics['requirements_coverage_unverified_question_count']}",
        '','## 逐题','',
        '| 序号 | 类型 | 状态 | 实体 | 对象事实 | 数据事实 | 隔离 | 边界省略 | critical | 探针 |',
        '|---:|---|---|---:|---:|---:|---:|---:|---:|---:|']
    for row in results:
        lines.append(f"| {row['sequence']} | {row['group']} | {row['status']} | {row.get('entities','-')} | "
            f"{row.get('object_facts','-')} | {row.get('data_facts','-')} | {row.get('quarantine_item_count','-')} | "
            f"{row.get('schema_boundary_omission_count','-')} | {row.get('critical_count','-')} | "
            f"{row.get('passed_probe_count','-')}/{row.get('probe_count','-')} |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return metrics


def summarize_graph(n,question,group,key,graph,quality):
    quarantine_counts={}
    for issue in graph.get('quarantined',[]):
        kind=issue.get('kind','unknown');quarantine_counts[kind]=quarantine_counts.get(kind,0)+1
    probe_rows=quality.get('probes',[])
    coverage_unverified=any(issue.get('code')=='requirements_coverage_unverified'
        for issue in quality.get('issues',[]))
    return {'sequence':n,'question_id':question['id'],'group':group,
        'status':'completed','build_request_key':key,
        'entities':len(graph['entities']),'object_facts':len(graph['object_facts']),
        'data_facts':len(graph['data_facts']),'quarantine_item_count':len(graph.get('quarantined',[])),
        'quarantine_counts':quarantine_counts,'retained_item_count':
        len(graph['entities'])+len(graph['object_facts'])+len(graph['data_facts']),
        'critical_count':quality.get('critical_count',0),
        'schema_boundary_omission_count':len(graph.get('schema_boundary_omissions',[])),
        'requirements_coverage_unverified':coverage_unverified,
        'probe_count':quality.get('probe_count',0),
        'passed_probe_count':quality.get('passed_probe_count',0),
        'association_instance_count':sum(p.get('association_instance_count',0) for p in probe_rows),
        'complete_instance_count':sum(p.get('complete_instance_count',0) for p in probe_rows),
        'reified_repair_count':(graph.get('binding_report') or {}).get('repaired_reification_count',0),
        'probe_results':probe_rows}


def run(output,source_train,indices):
    manifest=prepare(output,source_train,indices)
    prompt=(PROMPTS/'build.md').read_text(encoding='utf-8')
    sources,questions,_,_=load_inputs('train')
    client=ModelClient(role_environment('main'));results=[]
    try:
        for n in indices:
            folder=output/f'{n:03d}';result_path=folder/'summary.json'
            question=questions[n-1];source_folder=source_train/'questions'/f'{n:03d}'
            schema=json.loads((source_folder/'schema_adopted.json').read_text(encoding='utf-8'))
            coverage=json.loads((source_folder/'requirement_coverage.json').read_text(encoding='utf-8'))
            group=next(x['group'] for x in manifest['rows'] if x['sequence']==n)
            if result_path.exists():
                previous=json.loads(result_path.read_text(encoding='utf-8'))
                graph_path=folder/'graph.json'
                if previous.get('status')=='completed' and graph_path.exists():
                    graph=json.loads(graph_path.read_text(encoding='utf-8'))
                    quality=assess_graph_quality(schema,graph,coverage);graph['graph_quality']=quality
                    save(graph_path,graph);save(folder/'graph_quality.json',quality)
                    row=summarize_graph(n,question,group,previous.get('build_request_key',''),graph,quality)
                    row['build_snapshot_id']=manifest['snapshot_id']
                    save(result_path,row);results.append(row)
                    print('RECOMPUTE '+str(n),flush=True);continue
            print('BUILD '+str(n),flush=True)
            try:
                graph,key,context=build_graph(client,prompt,sources[question['context_id']],
                    schema,folder/'cache')
                quality=assess_graph_quality(schema,graph,coverage);graph['graph_quality']=quality
                save(folder/'source_units.json',context);save(folder/'graph.json',graph)
                save(folder/'binding_report.json',graph.get('binding_report',{}))
                save(folder/'graph_quality.json',quality)
                row=summarize_graph(n,question,group,key,graph,quality)
                row['build_snapshot_id']=manifest['snapshot_id']
                save(result_path,row);results.append(row)
                print('DONE '+str(n)+' objects='+str(row['object_facts'])+' probes='+
                    str(row['passed_probe_count'])+'/'+str(row['probe_count']),flush=True)
            except Exception as exc:
                row={'sequence':n,'question_id':question['id'],'group':group,
                    'status':'failed','error_type':type(exc).__name__,'error':str(exc)[:2400]}
                save(result_path,row);results.append(row)
                print('FAILED '+str(n)+' '+type(exc).__name__,flush=True)
    finally:client.close()
    metrics=report(output,manifest,results)
    print(json.dumps(metrics,ensure_ascii=False,indent=2),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,default=DEFAULT_SOURCE_TRAIN)
    parser.add_argument('--indices',type=int,nargs='+',required=True)
    args=parser.parse_args()
    run(args.output,args.source_train,args.indices)


if __name__=='__main__':
    main()
