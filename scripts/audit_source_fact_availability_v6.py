"""Audit whether a question-required fact is present in one original source."""
import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

from experiment_data_hybridqa_v1 import load_inputs
from run_prompt_cleanup_pilot_v1 import save
from fibo_hybridqa.source_fact_audit_v6 import audit_source_availability


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--question-id',required=True)
    parser.add_argument('--required-term',action='append',required=True)
    parser.add_argument('--related-term',action='append',default=[])
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    sources,questions,_,_=load_inputs()
    question=next((row for row in questions if row['id']==args.question_id),None)
    if question is None:raise ValueError('Unknown question ID')
    result=audit_source_availability(sources[question['context_id']],
        args.required_term,args.related_term)
    save(args.output,{'question_id':question['id'],'context_id':question['context_id'],
        'question':question['question'],**result})
    print(result['status'])


if __name__=='__main__':
    main()
