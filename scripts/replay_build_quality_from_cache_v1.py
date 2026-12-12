"""Re-run current graph hardening and quality gates on saved Build responses."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import load_inputs,model_roles
from run_build_generalization_batch_v1 import report,summarize_graph
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.graph_quality_v6 import assess_graph_quality
from fibo_hybridqa.source_units_hybridqa_v6 import expand_graph


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(build_root,source_train,output):
    build_root=Path(build_root);source_train=Path(source_train)
    output.mkdir(parents=True,exist_ok=False)
    sources,questions,_,_=load_inputs('train');rows=[]
    for folder in sorted(path for path in build_root.iterdir() if path.is_dir() and path.name.isdigit()):
        sequence=int(folder.name);question=questions[sequence-1]
        source_folder=source_train/'questions'/folder.name
        schema=read(source_folder/'schema_adopted.json')
        coverage=read(source_folder/'requirement_coverage.json')
        context=read(source_folder/'initial/source_units.json')
        previous=read(folder/'summary.json')
        key=previous['build_request_key']
        record=read(folder/'cache'/(key+'.json'))
        graph=expand_graph(record['response'],sources[question['context_id']],schema,context)
        graph=enrich(schema,graph)
        quality=assess_graph_quality(schema,graph,coverage)
        graph['graph_quality']=quality
        target=output/folder.name;target.mkdir(parents=True,exist_ok=True)
        save(target/'graph.json',graph)
        save(target/'graph_quality.json',quality)
        row=summarize_graph(sequence,question,previous['group'],key,graph,quality)
        save(target/'summary.json',row)
        rows.append(row)
        print(f"REPLAY {sequence} critical={row['critical_count']} "
              f"quarantine={row['quarantine_item_count']} omissions={row['schema_boundary_omission_count']}",
              flush=True)
    manifest={'version':'build-quality-cache-replay-v1','source_build':str(build_root),
        'source_train':str(source_train),'uses_model_calls':False,'uses_gold':False,
        'model_roles':model_roles(),'implementation_sha256':{
            'src/fibo_hybridqa/graph_identity_v6.py':digest(
                ROOT/'src/fibo_hybridqa/graph_identity_v6.py'),
            'src/fibo_hybridqa/graph_quality_v6.py':digest(
                ROOT/'src/fibo_hybridqa/graph_quality_v6.py'),
            'src/fibo_hybridqa/source_units_hybridqa_v6.py':digest(
                ROOT/'src/fibo_hybridqa/source_units_hybridqa_v6.py'),
            'prompts/function_pipeline_hybridqa_v6/build.md':digest(
                ROOT/'prompts/function_pipeline_hybridqa_v6/build.md')}}
    save(output/'manifest.json',manifest)
    metrics=report(output,manifest,rows)
    print(json.dumps(metrics,ensure_ascii=False,indent=2))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--build-root',type=Path,required=True)
    parser.add_argument('--source-train',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();run(args.build_root,args.source_train,args.output)


if __name__=='__main__':main()
