"""Run real HermiT directly: avoid Owlready2's Data Cube metaclass loader conflict."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import owlready2


def reason(path,timeout=60):
    started=time.monotonic()
    local_java=Path(sys.executable).parent/'Library/bin/java.exe'
    java=str(local_java) if local_java.is_file() else shutil.which('java')
    jar=Path(owlready2.__file__).parent/'hermit/HermiT.jar'
    meta={'backend':'local HermiT CLI','class_satisfiability_checked':True,'ignore_unsupported_datatypes':False}
    try:
        if not java:raise FileNotFoundError('Java runtime not found')
        result=subprocess.run([java,'-Xmx1600M','-cp',str(jar),'org.semanticweb.HermiT.cli.CommandLine',
            '-k','-c',Path(path).resolve().as_uri()],capture_output=True,timeout=timeout)
        stdout=result.stdout.decode('utf-8',errors='replace');stderr=result.stderr.decode('utf-8',errors='replace')
        detail={'stdout':stdout,'stderr':stderr,'seconds':round(time.monotonic()-started,2)}
        if 'http://www.w3.org/2002/07/owl#Thing is not satisfiable.' in stdout:
            return {**meta,**detail,'status':'inconsistent','consistent':False,'unsatisfiable_classes':[]}
        if result.returncode or 'http://www.w3.org/2002/07/owl#Thing is satisfiable.' not in stdout:
            return {**meta,**detail,'status':'execution_error','consistent':None,'returncode':result.returncode}
        unsat=set()
        for axiom in re.findall(r'EquivalentClasses\s*\(([^)]*)\)',stdout):
            iris=re.findall(r'<([^>]+)>',axiom)
            if 'http://www.w3.org/2002/07/owl#Nothing' in iris:
                unsat.update(i for i in iris if i!='http://www.w3.org/2002/07/owl#Nothing')
        return {**meta,**detail,'status':'unsatisfiable_classes' if unsat else 'passed',
                'consistent':True,'unsatisfiable_classes':sorted(unsat)}
    except subprocess.TimeoutExpired:
        return {**meta,'status':'timeout','consistent':None,'seconds':round(time.monotonic()-started,2)}
    except (OSError,ValueError) as exc:
        return {**meta,'status':'execution_error','consistent':None,'error_type':type(exc).__name__,
                'detail':str(exc),'seconds':round(time.monotonic()-started,2)}
