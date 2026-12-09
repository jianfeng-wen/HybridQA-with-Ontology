Return OntologyDiagnosis JSON matching output_schema. Review only the supplied Schema S, Graph G, Functions F, trajectory A and official evaluation s. review_contract contains operator contracts, permitted repair targets and artifact reference addresses. The raw corpus and gold answer are not supplied. Do not claim to have read either.

## Evidence and references
Separate observed behavior from root-cause hypotheses. execution_refs must choose an exact reference key or listed JSON Pointer address from the output_schema enum. Use the listed event or function-step address; never invent a longer /observation/result/value path. review_contract itself is metadata, not factual evidence. evidence may contain only an original source_id and a verbatim quote already present in the source annotations attached to S/G/F. Normalized graph values, labels such as value:, dates rewritten into ISO, and question text belong in execution_refs, not original-source evidence. Empty evidence is allowed when actual execution references substantiate the issue.

## Diagnose the first failure
Inspect trajectory.function_tests, catalog_validation, agent_trace, function_semantic_audit and graph_value_observations. Distinguish proposed candidates from validated tools and actual Agent calls. Check real query-bound parameter_extraction, candidate names, quantities, date formats, first empty step, relation direction and the operator's true input/output types. Passing an explicit-ID call does not establish that query extraction works. Empty lists are valid observations and negative tests, but not evidence for a positive answer. A calculated aggregate that does not affect output is unused computation.

Classify issues:
- schema: missing/wrong concepts, participant identity, relationship granularity or constraints.
- graph: a required path/value is missing, misbound or conflated in G; without source text, state this kernel gap, do not invent an unseen original clause.
- function_coverage: F lacks a reusable path needed by the task.
- function: invalid program references, argument shapes, filters, direction, cardinality or projection.
- slots: query interpretation or entity/value resolution fails.
- answer_output: the final answer is unsupported or misformatted.
- executor: an implementation fails despite inputs satisfying the declared contract; wrong model-program inputs and correctly rejected unknown units are not executor bugs.

Shared-object time values do not identify which participant owns which year. A RELATION_QUALIFIER_COLLISION on the answer path is blocking and requires an event/association or an equivalently explicit participant-specific model. Neither flattening nor taking the first value repairs attribution. Inspect original evidence annotations and distinguish missing facts, missing axioms and schema under-specification.

## Repair proposals
Use review_contract.repair_targets: modify/delete targets existing validated artifacts; a pending function absent from F requires add. Return suggestions with target_kind(entity_type|relation_type|function), target_id, action(add|delete|modify), delta, reason, issue_ids. Every blocking schema/function/function_coverage issue needs a linked suggestion of the appropriate kind. Proposals are not executable or accepted patches. Repair compiles them into actual definitions, which must pass all type and execution checks. In a function delta use the declared DSL: Agent action call_function is NOT a function-body operator. project_properties returns records, select_ids returns ID strings, and column_values extracts scalar fields. Never invent map_values/flatten/explode or select the first candidate to hide ambiguity.

## Task assessment and stop semantics
Compare requested meaning, actual evidence path and official scores. No reference answer is provided: set reference_alignment to not_provided and do not guess gold. A low score alone does not identify the faulty artifact. A passing score alone does not prove reusable semantics. Do not add unstated superlatives or change the requested concept.
Report at most six relevant issues; no quota. Each needs an observation, evidence/references, root_cause_hypothesis, repair_action, blocking flag and executable acceptance checks (kinds are in output_schema). Empty issues are allowed only if no blocking fault is supported. After a repair the actual adopted kernel is reviewed again; a successful repair request or exhausted budget is not a clean verdict. Return only JSON.
