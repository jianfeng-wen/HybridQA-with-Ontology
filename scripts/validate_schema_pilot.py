"""Real HermiT checks; separately report task draft and full local FIBO union."""
import json
from pathlib import Path
import shutil
import time
import sys
import hashlib
import subprocess
from fibo_hybridqa.reasoner_compat import compile_plain_text_union
import owlready2 as owl
from rdflib import Graph,OWL as RDFOWL
from fibo_hybridqa.ontology import local_closure

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'outputs/schema_pilot'


def reason(path):
    world=owl.World();started=time.monotonic()
    try:
        with path.open('rb') as stream:
            ontology=world.get_ontology('https://example.org/local-schema-check/').load(fileobj=stream)
        local_java=Path(sys.executable).parent/'Library/bin/java.exe'
        owl.JAVA_EXE=str(local_java) if local_java.is_file() else (shutil.which('java') or '')
        owl.JAVA_MEMORY=1600
        owl.sync_reasoner(world,debug=0)
        unsat=sorted(str(x.iri) for x in world.inconsistent_classes() if x != owl.Nothing)
        return {'status':'passed' if not unsat else 'unsatisfiable_classes','consistent':True,'unsatisfiable_classes':unsat,'seconds':round(time.monotonic()-started,2)}
    except owl.OwlReadyInconsistentOntologyError:
        return {'status':'inconsistent','consistent':False,'seconds':round(time.monotonic()-started,2)}
    except Exception as exc:
        # No credentials are involved in local reasoner execution.
        return {'status':'execution_error','consistent':None,'error_type':type(exc).__name__,'detail':str(exc)[-2500:],'seconds':round(time.monotonic()-started,2)}
    finally:world.close()


def reason_consistency(path, timeout=120):
    """Check global consistency with a finite budget; do not classify all properties."""
    started=time.monotonic()
    prefix=Path(sys.executable).parent
    java=prefix/'Library/bin/java.exe'
    jar=Path(owl.__file__).parent/'hermit/HermiT.jar'
    command=[str(java),'-Xmx1600M','-cp',str(jar),'org.semanticweb.HermiT.cli.CommandLine','-k',path.resolve().as_uri()]
    meta={'operation':'global consistency only','unsatisfiable_classes':None,'class_satisfiability_checked':False,'timeout_seconds':timeout,'ignore_unsupported_datatypes':False}
    try:
        proc=subprocess.run(command,capture_output=True,timeout=timeout)
        stdout=proc.stdout.decode('utf-8',errors='replace').strip()
        stderr=proc.stderr.decode('utf-8',errors='replace').strip()
        # Require the CLI's explicit conclusion; exit code alone is not proof.
        if proc.returncode==0 and 'is satisfiable' in stdout:
            return {**meta,'status':'passed','consistent':True,'stdout':stdout,'seconds':round(time.monotonic()-started,2)}
        if proc.returncode==0 and 'is not satisfiable' in stdout:
            return {**meta,'status':'inconsistent','consistent':False,'stdout':stdout,'seconds':round(time.monotonic()-started,2)}
        return {**meta,'status':'execution_error','consistent':None,'returncode':proc.returncode,'stdout':stdout,'detail':stderr[-2500:],'seconds':round(time.monotonic()-started,2)}
    except subprocess.TimeoutExpired:
        return {**meta,'status':'timeout','consistent':None,'detail':'No consistency conclusion within the configured time budget; subprocess terminated. Not a proof of inconsistency.','seconds':round(time.monotonic()-started,2)}


def main():
    schema=json.loads((OUT/'schema.json').read_text(encoding='utf-8'))
    names={c['name'] for c in schema['classes']}
    structural_errors=[]
    for p in schema['object_properties']:
        if p['domain'] not in names or p['range'] not in names:structural_errors.append(p['name'])
    report={'schema_status':'draft_not_frozen','structural_errors':structural_errors,'task_only':reason(OUT/'task.owl')}
    loaded,missing=local_closure(Path(r'D:\研究生\知识图谱\数据集\FIBO'),'AboutFIBOProd-TBoxOnly.rdf',ROOT/'outputs/dependencies/catalog-v001.xml')
    report['fibo_import_closure']={'files':len(loaded),'unresolved':missing}
    if not missing:
        combined=Graph().parse(OUT/'task.owl',format='xml')
        for _,g in loaded:combined+=g
        # All imports resolved into this local union, no remote imports during reasoning.
        combined.remove((None,RDFOWL.imports,None))
        union=OUT/'task_with_fibo_local.owl';combined.serialize(union,format='xml')
        report['combined_fibo_and_task_original']=reason_consistency(union,timeout=15)
        compatible,audit=compile_plain_text_union(combined)
        compiled=OUT/'task_with_fibo_owl2_compatible.owl'
        compatible.serialize(compiled,format='xml')
        audit['original_sha256']=hashlib.sha256(union.read_bytes()).hexdigest()
        audit['compiled_sha256']=hashlib.sha256(compiled.read_bytes()).hexdigest()
        audit['compiled_file']=str(compiled)
        (OUT/'datatype_compatibility_report.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
        report['datatype_compatibility']=audit
        report['combined_fibo_and_task']=reason_consistency(compiled)
        report['combined_fibo_and_task']['reasoning_view']='OWL2 plain-text-union compiled copy; raw original result preserved separately' 
    else:report['combined_fibo_and_task']={'status':'not_run_missing_imports'}
    report['limitations']=['Task classes are a controlled initial design, not a discovered gold ontology','FIBO references are annotation properties; reasoning does not validate their semantic match','Consistency does not prove requirements completeness or extraction accuracy','No financial observations or downstream QA evaluated yet']
    (OUT/'validation_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))

if __name__=='__main__':main()
