"""CLI for structured diagnosis of a function or helper/downstream chain."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from fibo_hybridqa.function_failure_diagnosis_v6 import (diagnose_failure,
    run_decomposed_chain)
from fibo_hybridqa.oak_runtime_v6 import run_function


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--schema',type=Path,required=True)
    parser.add_argument('--graph',type=Path,required=True)
    parser.add_argument('--functions',type=Path,required=True)
    parser.add_argument('--entry-id',required=True)
    parser.add_argument('--arguments',default='{}')
    parser.add_argument('--helper-id')
    parser.add_argument('--downstream-id')
    args=parser.parse_args()
    schema=read(args.schema);graph=read(args.graph)
    library={fn['id']:fn for fn in read(args.functions)}
    arguments=json.loads(args.arguments)
    if bool(args.helper_id)!=bool(args.downstream_id):
        raise ValueError('helper-id and downstream-id must be provided together')
    if args.helper_id:
        result=run_decomposed_chain(library[args.helper_id],library[args.downstream_id],
            arguments,schema,graph)
    else:
        function=library[args.entry_id]
        try:
            value=run_function(function,arguments,schema,graph)
            result={'status':'passed','result':value,'diagnosis':None}
        except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as error:
            result={'status':'failed','result':None,'diagnosis':diagnose_failure(function,error)}
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
