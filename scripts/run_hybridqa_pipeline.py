"""Current HybridQA: OaK execution-only function catalog, Data Cube disabled."""
from pathlib import Path
import runpy


if __name__=='__main__':
    runpy.run_path(str(Path(__file__).with_name('run_hybridqa_function_v6.py')),run_name='__main__')
