"""Write a sidecar snapshot binding without changing historical Build files."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from fibo_hybridqa.build_snapshot_v6 import verify_snapshot


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--build-root',type=Path,required=True)
    parser.add_argument('--expected-id')
    args=parser.parse_args()
    result=verify_snapshot(args.build_root,args.expected_id,write_binding=True)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
