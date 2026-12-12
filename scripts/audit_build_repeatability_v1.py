"""Compare two protocol-locked Build batches and classify output variance."""
import argparse
import hashlib
import json
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def digest(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    return hashlib.sha256(raw).hexdigest()


def manifest_compatibility(left,right):
    fields=('source_train','indices','scope','question_or_gold_sent_to_build',
            'compose_agent_repair_judge_executed','model_roles','implementation_sha256',
            'archived_question_ids','rows')
    return {field:left.get(field)==right.get(field) for field in fields}


def classify(request_key_equal,graph_equal,compatible):
    if not compatible:return 'protocol_or_input_mismatch'
    if not request_key_equal:return 'request_identity_mismatch'
    return 'identical' if graph_equal else 'sampling_variance'


def compare_question(left,right,left_graph,right_graph):
    compatible=(left.get('schema_sha256')==right.get('schema_sha256')
        and left.get('question_id')==right.get('question_id'))
    request_key_equal=left.get('build_request_key')==right.get('build_request_key')
    left_hash=digest(left_graph);right_hash=digest(right_graph)
    graph_equal=left_hash==right_hash
    return {'sequence':left['sequence'],'question_id':left.get('question_id'),
        'compatible_inputs':compatible,'request_key_equal':request_key_equal,
        'left_graph_sha256':left_hash,'right_graph_sha256':right_hash,
        'graph_equal':graph_equal,'cause':classify(request_key_equal,graph_equal,compatible),
        'left_critical_count':left.get('critical_count',0),
        'right_critical_count':right.get('critical_count',0),
        'critical_equal':bool(left.get('critical_count',0)>0)==bool(right.get('critical_count',0)>0),
        'left_retained':left.get('retained_item_count'),'right_retained':right.get('retained_item_count'),
        'left_quarantine':left.get('quarantine_item_count'),'right_quarantine':right.get('quarantine_item_count'),
        'left_probe':[left.get('passed_probe_count',0),left.get('probe_count',0)],
        'right_probe':[right.get('passed_probe_count',0),right.get('probe_count',0)]}


def compare_batches(left_root,right_root,reference=None):
    left_root=Path(left_root);right_root=Path(right_root)
    left_manifest=read(left_root/'batch_manifest.json')
    right_manifest=read(right_root/'batch_manifest.json')
    compatibility=manifest_compatibility(left_manifest,right_manifest)
    left_results={row['sequence']:row for row in read(left_root/'results.json')['results']}
    right_results={row['sequence']:row for row in read(right_root/'results.json')['results']}
    if set(left_results)!=set(right_results):raise ValueError('Batch result sequences differ')
    rows=[]
    for sequence in sorted(left_results):
        folder=f'{sequence:03d}'
        rows.append(compare_question(left_results[sequence],right_results[sequence],
            read(left_root/folder/'graph.json'),read(right_root/folder/'graph.json')))
    metrics={'questions':len(rows),'identical_graphs':sum(row['graph_equal'] for row in rows),
        'sampling_variance_questions':sum(row['cause']=='sampling_variance' for row in rows),
        'request_identity_mismatches':sum(row['cause']=='request_identity_mismatch' for row in rows),
        'protocol_or_input_mismatches':sum(row['cause']=='protocol_or_input_mismatch' for row in rows),
        'critical_state_flips':sum(not row['critical_equal'] for row in rows),
        'manifest_fields_differ':sorted(field for field,equal in compatibility.items() if not equal)}
    reference_summary=None
    if reference:
        reference=Path(reference);reference_results={row['sequence']:row
            for row in read(reference/'results.json')['results']}
        common=sorted(set(reference_results)&set(left_results))
        reference_summary={'manifest_present':(reference/'batch_manifest.json').exists(),
            'common_questions':len(common),
            'same_request_key':sum(reference_results[n].get('build_request_key')==
                left_results[n].get('build_request_key') for n in common),
            'same_graph':sum(digest(read(reference/f'{n:03d}/graph.json'))==
                digest(read(left_root/f'{n:03d}/graph.json')) for n in common)}
    return {'version':'build-repeatability-audit-v1','left':str(left_root),'right':str(right_root),
        'reference':str(reference) if reference else None,'manifest_compatibility':compatibility,
        'metrics':metrics,'questions':rows,'reference_summary':reference_summary}


def report(result):
    metrics=result['metrics'];lines=['# Build 重复性与方差审计','',
        f"- 同协议题数：{metrics['questions']}",
        f"- 图完全一致：{metrics['identical_graphs']}/{metrics['questions']}",
        f"- 请求键一致但图不同：{metrics['sampling_variance_questions']}",
        f"- 请求身份不一致：{metrics['request_identity_mismatches']}",
        f"- 协议或输入清单不一致：{metrics['protocol_or_input_mismatches']}",
        f"- critical 状态翻转：{metrics['critical_state_flips']}",
        f"- manifest 差异字段：{metrics['manifest_fields_differ']}",
        '','## 逐题','',
        '| 题 | 原因 | 图一致 | 请求键一致 | critical A/B | 保留 A/B | 隔离 A/B | 探针 A/B |',
        '|---:|---|---|---|---:|---:|---:|---|']
    for row in result['questions']:
        lines.append(f"| {row['sequence']} | {row['cause']} | {row['graph_equal']} | "
            f"{row['request_key_equal']} | {row['left_critical_count']}/{row['right_critical_count']} | "
            f"{row['left_retained']}/{row['right_retained']} | "
            f"{row['left_quarantine']}/{row['right_quarantine']} | "
            f"{row['left_probe'][0]}/{row['left_probe'][1]} vs "
            f"{row['right_probe'][0]}/{row['right_probe'][1]} |")
    ref=result.get('reference_summary')
    if ref:
        lines+=['','## 历史参考批次','',
            f"- 有 batch_manifest：{ref['manifest_present']}",
            f"- 同请求键：{ref['same_request_key']}/{ref['common_questions']}",
            f"- 同图：{ref['same_graph']}/{ref['common_questions']}"]
    return '\n'.join(lines)+'\n'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--left',type=Path,required=True)
    parser.add_argument('--right',type=Path,required=True)
    parser.add_argument('--reference',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    result=compare_batches(args.left,args.right,args.reference)
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (args.output/'report_zh.md').write_text(report(result),encoding='utf-8')
    print(json.dumps(result['metrics'],ensure_ascii=False,indent=2))


if __name__=='__main__':main()
