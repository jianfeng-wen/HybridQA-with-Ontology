"""Explicit stage commands; API requests occur only in review/review-cat."""
import argparse
import json
from fibo_hybridqa.alignment_workbench import Workbench,ROOT

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--stage',choices=['check','retrieve','review','cat','review-cat'],default='check')
    parser.add_argument('--config',default=str(ROOT/'configs/alignment_workbench.json'))
    parser.add_argument('--limit',type=int,default=None)
    args=parser.parse_args()
    if args.limit is not None and args.limit<1:parser.error('--limit must be positive')
    w=Workbench(args.config)
    if args.stage=='check':result=w.preflight()
    elif args.stage=='retrieve':result={'retrieved':len(w.retrieve()),'output':str(w.paths['output'])}
    elif args.stage=='review':result=w.review_simple(args.limit)
    elif args.stage=='cat':result={'cat_candidates':len(w.detect_cat())}
    else:result=w.review_cat(args.limit)
    print(json.dumps(result,ensure_ascii=False,indent=2))
