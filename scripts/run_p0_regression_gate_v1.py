"""Validate the frozen P0 v3 contract and, when present, local artifacts."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from fibo_hybridqa.build_snapshot_v6 import verify_snapshot
from fibo_hybridqa.metric_scope_v6 import load_policy
from fibo_hybridqa.question_archive_v6 import archive_index


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def close(left,right,tolerance=1e-12):
    return left is not None and right is not None and abs(float(left)-float(right))<=tolerance


def validate_contract(contract):
    if contract.get('version')!='p0-v3-regression-baseline-v1':
        raise ValueError('Unsupported P0 regression contract')
    load_policy();index=archive_index()
    if index['hybridqa:train:3328b65cda1b542f']['status']!='question_source_conflict':
        raise ValueError('Q3 source-conflict archive entry is missing')
    if index['hybridqa:train:027bdff563ffda91']['optimization_target'] is not False:
        raise ValueError('Q13 unsupported archive entry changed')
    return {'status':'passed','mode':'contract','snapshot_id':contract['snapshot_id']}


def artifact_checks(contract,baseline,source_a,source_b,replay_a,replay_b,agent_analysis,
                    fault_results,ambiguity_results):
    issues=[]
    if baseline.get('version')!='build-p0-frozen-v3':issues.append('P0 baseline version mismatch')
    if baseline.get('build_snapshot_ids',{}).get('a')!=contract['snapshot_id']:
        issues.append('A snapshot ID mismatch')
    if baseline.get('build_snapshot_ids',{}).get('b')!=contract['snapshot_id']:
        issues.append('B snapshot ID mismatch')
    for name,root in (('a',source_a),('b',source_b)):
        binding=verify_snapshot(root,contract['snapshot_id'])
        expected=baseline['build_snapshot_ids'][name]
        if binding['snapshot_id']!=expected:issues.append(name.upper()+' binding mismatch')
    build=contract['build']
    for name,root,max_quarantine in (
            ('a',replay_a,build['max_quarantine_a']),
            ('b',replay_b,build['max_quarantine_b'])):
        metrics=read(root/'results.json')['metrics']
        if metrics['selected']!=build['selected']:issues.append(name+': selected mismatch')
        if metrics['critical_question_count']!=build['critical_question_count']:
            issues.append(name+': critical regression')
        if metrics['probe_count']!=build['path_probe_count']:
            issues.append(name+': probe count mismatch')
        if metrics['passed_probe_count']!=build['passed_probe_count']:
            issues.append(name+': path probe regression')
        if metrics['quarantine_item_count']>max_quarantine:
            issues.append(name+': quarantine increased')
    controlled=read(agent_analysis/'analysis.json')['controlled']
    for key in ('questions','function_equivalent','agent_answer_equal'):
        expected=contract['agent']['controlled_questions'] if key=='questions' else contract['agent'][key]
        if controlled[key]!=expected:issues.append('agent '+key+' mismatch')
    for key in ('baseline_em','decomposed_em','baseline_f1','decomposed_f1'):
        if not close(controlled[key],contract['agent'][key]):issues.append('agent '+key+' mismatch')
    faults=read(fault_results/'faults.json')['metrics']
    fault_contract=contract['fault_injection']
    if faults['effective_comparisons']!=fault_contract['effective_comparisons']:
        issues.append('fault comparison count mismatch')
    if faults['avg_search_space_reduction']<fault_contract['min_search_space_reduction']:
        issues.append('fault search-space gain regressed')
    if faults['avg_localization_step_reduction']<fault_contract['min_localization_step_reduction']:
        issues.append('fault localization gain regressed')
    smoke=read(ambiguity_results/'results.json')
    row=next((item for item in smoke['results']
        if item['sequence']==contract['ambiguity_smoke']['question_sequence']),None)
    if row is None or row.get('status')!='completed':
        issues.append('ambiguity smoke did not complete')
    else:
        if row.get('agent_answer_equal')!=bool(contract['ambiguity_smoke']['agent_answer_equal']):
            issues.append('ambiguity smoke answer equality mismatch')
        if contract['ambiguity_smoke']['requires_both_abstained']:
            if row['baseline_agent']['answer'] is not None or row['decomposed_agent']['answer'] is not None:
                issues.append('ambiguity smoke no longer abstains')
    if issues:raise ValueError('; '.join(issues))
    return {'status':'passed','mode':'full','snapshot_id':contract['snapshot_id'],
        'critical_a':0,'critical_b':0,'agent_controlled':controlled}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--contract',type=Path,
        default=ROOT/'configs/p0_v3_regression_baseline_v1.json')
    parser.add_argument('--baseline',type=Path,
        default=ROOT/'outputs/build_p0_frozen_v3_20261212_final/baseline_manifest.json')
    parser.add_argument('--source-a',type=Path,
        default=ROOT/'outputs/build_repeatability_18_20261212_a_v1')
    parser.add_argument('--source-b',type=Path,
        default=ROOT/'outputs/build_repeatability_18_20261212_b_v1')
    parser.add_argument('--replay-a',type=Path,
        default=ROOT/'outputs/build_hardening_replay_18_20261212_a_v1')
    parser.add_argument('--replay-b',type=Path,
        default=ROOT/'outputs/build_hardening_replay_18_20261212_b_v1')
    parser.add_argument('--agent-analysis',type=Path,
        default=ROOT/'outputs/auto_decomposition_agent_12_analysis_20261212_v1')
    parser.add_argument('--fault-results',type=Path,
        default=ROOT/'outputs/decomposition_fault_injection_12_20261212_v1')
    parser.add_argument('--ambiguity-results',type=Path,
        default=ROOT/'outputs/agent_ambiguity_policy_smoke_q3_20261212_v1')
    parser.add_argument('--contract-only',action='store_true')
    args=parser.parse_args()
    contract=read(args.contract);result=validate_contract(contract)
    if not args.contract_only:
        result=artifact_checks(contract,read(args.baseline),args.source_a,args.source_b,
            args.replay_a,args.replay_b,args.agent_analysis,args.fault_results,
            args.ambiguity_results)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
