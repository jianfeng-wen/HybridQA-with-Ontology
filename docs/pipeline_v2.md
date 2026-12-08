# Pipeline v2 implementation outline

Status: the end-to-end smoke workflow is available through `scripts/run_pipeline.py`. See [the run guide](pipeline_run.md) for its implemented scope and outputs. The table below describes the target design.

| Stage | Responsibility |
| --- | --- |
| prepare | Split isolation; preserve table coordinates and paragraph IDs; exclude gold annotations from extraction |
| analyze | Requirements and structural profiling |
| schema | Retrieve FIBO concepts; draft task schema and source mappings |
| verify_schema | Check structure, imported axioms, consistency and competency questions |
| extract | Separate table and text channels with fact-level provenance |
| align | Entity resolution, observation alignment, units and conflict preservation |
| validate_graph | Shapes, provenance and business constraints |
| compose | Typed reusable functions over controlled operators |
| evaluate | Agent trajectories and official TAT-QA scoring |
| diagnose | Route repairs to schema, extraction, alignment or functions; replay regressions |
| infer | Freeze schema, mappings, strategies and functions; build graphs from unseen contexts |

FIBO is read-only. Do not merge entities solely by type or exact property equality. Financial observations retain subject, metric, period, scope, unit, raw value and source. Missing information remains unknown. The smoke workflow uses the configured model for source interpretation and ReAct inference.
