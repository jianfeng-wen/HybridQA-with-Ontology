"""Compare long-pipeline and layered implementations on frozen shared graph."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import statistics
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
sys.path.insert(0,str(ROOT/'scripts'))

from fibo_hybridqa.auto_decomposition_catalog_v6 import candidate_for_record
from fibo_hybridqa.grounding_patterns_v6 import classify_grounding
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.oak_runtime_v6 import run_function
from run_shared_domain_reuse_v1 import function_signature,tests_for


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def timed(function,arguments,schema,graph,repeats):
    values=[]
    for _ in range(repeats):
        start=time.perf_counter()
        run_function(function,arguments,schema,graph,prepared=True)
        values.append(time.perf_counter()-start)
    return statistics.median(values)


def run(output,shared_results,shared_graph_path,schema_path,source_train,sequences,repeats):
    output.mkdir(parents=True,exist_ok=False)
    shared_results=read(shared_results);applications=shared_results['applications']
    schema=read(schema_path);graph=enrich(schema,read(shared_graph_path))
    groups=defaultdict(list)
    for app in applications:groups[app['helper_signature']].append(app)
    rows=[]
    for sequence in sequences:
        app=next(row for row in applications if row['sequence']==sequence)
        folder=Path(source_train)/f'questions/{sequence:03d}'
        library=read(folder/'functions_adopted.json')
        function=next(fn for fn in library if fn['id']==app['function_id'])
        tests=tests_for(folder,function['id'])
        chosen=None
        for test in tests:
            candidate=candidate_for_record(function,test,schema,graph,
                {fn['id'] for fn in library},prepared=True)
            if candidate:
                chosen=(test,candidate);break
        if chosen is None:continue
        test,candidate=chosen
        long_time=timed(function,test['arguments'],schema,graph,repeats)
        helper_time=timed(candidate['helper'],candidate['helper_args'],schema,graph,repeats)
        downstream_time=timed(candidate['downstream'],candidate['downstream_args'],
            schema,graph,repeats)
        helper_group=groups[app['helper_signature']]
        long_ground=classify_grounding(function)
        helper_ground=classify_grounding(candidate['helper'])
        downstream_ground=classify_grounding(candidate['downstream'])
        rows.append({'sequence':sequence,'function_id':function['id'],
            'long':{'definitions':1,'tests':1,'steps':len(function['steps']),
                'substantive':long_ground['substantive_count'],'run_seconds':long_time},
            'layered':{'definitions':2,'tests':2,
                'max_steps':candidate['max_decomposed_steps'],
                'total_steps':len(candidate['helper']['steps'])+len(candidate['downstream']['steps']),
                'max_substantive':max(helper_ground['substantive_count'],
                    downstream_ground['substantive_count']),
                'run_seconds':helper_time+downstream_time,
                'existing_helper_reuse':len({row['question_id'] for row in helper_group})>1,
                'helper_questions':len({row['question_id'] for row in helper_group})}})
    averages={}
    if rows:
        averages={'long_seconds':statistics.mean(row['long']['run_seconds'] for row in rows),
            'layered_seconds':statistics.mean(row['layered']['run_seconds'] for row in rows),
            'runtime_ratio':statistics.mean(row['layered']['run_seconds']/
                row['long']['run_seconds'] for row in rows),
            'definition_ratio':2.0,
            'average_long_steps':statistics.mean(row['long']['steps'] for row in rows),
            'average_layer_max_steps':statistics.mean(row['layered']['max_steps'] for row in rows),
            'existing_helper_reuse':sum(row['layered']['existing_helper_reuse'] for row in rows)}
    result={'version':'development-mode-cost-v1','uses_model_calls':False,
        'note':'Authoring time is not measured; definitions/tests are deterministic authoring proxies.',
        'sequences':sequences,'repeats':repeats,'metrics':averages,'rows':rows}
    (output/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    lines=['# 长管道与分层开发模式成本代理','',
        '未测人工编写分钟数；实现定义数、测试数和运行耗时是可复现代理。','',
        f"- 样本：{len(rows)}",
        f"- 平均运行耗时：long {averages['long_seconds']:.4f}s → layered "
        f"{averages['layered_seconds']:.4f}s",
        f"- 平均耗时倍率：{averages['runtime_ratio']:.2f}x",
        f"- 平均最大函数步数：{averages['average_long_steps']:.2f} → "
        f"{averages['average_layer_max_steps']:.2f}",
        f"- 已存在 helper 可复用题数：{averages['existing_helper_reuse']}",'',
        '| 题 | 函数 | long秒 | layered秒 | steps max | definitions | existing reuse |',
        '|---:|---|---:|---:|---:|---:|---|']
    for row in rows:
        lines.append(f"| {row['sequence']} | {row['function_id']} | "
            f"{row['long']['run_seconds']:.4f} | {row['layered']['run_seconds']:.4f} | "
            f"{row['long']['steps']}→{row['layered']['max_steps']} | 1→2 | "
            f"{row['layered']['existing_helper_reuse']} |")
    (output/'report_zh.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(averages,ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--shared-results',type=Path,required=True)
    parser.add_argument('--shared-graph',type=Path,required=True)
    parser.add_argument('--schema',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,required=True)
    parser.add_argument('--sequences',type=int,nargs='+',default=[14,16,17,24,29])
    parser.add_argument('--repeats',type=int,default=5)
    args=parser.parse_args()
    run(args.output,args.shared_results,args.shared_graph,args.schema,
        args.source_train,args.sequences,args.repeats)


if __name__=='__main__':main()
