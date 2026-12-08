"""Complete ordered 35-question training, then frozen15 and read-only audits."""
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'outputs/oak_retrain_35_15_v3'


def save(value):
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'status.json').write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':
    phases=[('train35',['scripts/run_sequential_schema_v2.py','--limit','35']),
            ('audit_train',['scripts/audit_oak_v2.py','train']),
            ('frozen15',['scripts/run_frozen_sequential_15_v2.py','--stage','run']),
            ('audit_test',['scripts/audit_oak_v2.py','test']),
            ('report',['scripts/report_oak_v2.py'])]
    completed=[]
    for name,args in phases:
        save({'status':'running','phase':name,'completed_phases':completed,
              'updated_utc':datetime.now(timezone.utc).isoformat()})
        print('PHASE '+name,flush=True)
        result=subprocess.run([sys.executable,*args],cwd=ROOT)
        if result.returncode:
            save({'status':'incomplete','phase':name,'completed_phases':completed,'exit_code':result.returncode})
            raise SystemExit(result.returncode)
        completed.append(name)
    save({'status':'completed','completed_phases':completed})
    print('ALL 35 TRAIN + 15 FROZEN + AUDITS COMPLETED',flush=True)
