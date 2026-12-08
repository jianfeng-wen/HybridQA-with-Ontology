Diagnose the current learned ontology using the question, original evidence, schema, instance graph, actual agent trace and score.
This is a training-time diagnosis. Scores are feedback, not a reason to memorize an answer in the ontology.
Identify concrete missing/incorrect CLASSES, OBJECT RELATIONS, DATA ATTRIBUTES, INHERITANCE or CONSTRAINTS that affect this task.
Distinguish ontology faults from extraction mistakes, tool planning errors and surface answer wording. Do NOT force an ontology patch
when the schema already represents the necessary information. Graph facts/answer values must not become schema definitions.
Also diagnose the CURRENT FUNCTION LIBRARY and its actual test/call results. Report function_issues separately from schema_issues.
A function issue needs target_id (or null for missing), problem, proposed_change and original evidence.
repair_needed must be true iff schema_issues OR function_issues is nonempty. Distinguish missing schema semantics from a bad formula,
wrong argument type or missing function precondition. Do not change a correct schema merely to work around a faulty function.
Any schema issue needs exact original source evidence and a reasoned proposed structural correction.
You may report a schema defect even if the answer happens to be correct, but identify the risk explicitly.
No predefined domain schema is required. Avoid a universal generic class just to make validation pass. No FIBO.
Return JSON matching output_schema.
other_issues should preserve extraction/planning/score limitations that a schema repair alone cannot fix.

The supplied answer_contract and training_reference are authoritative training feedback. Monetary gold scales mean base-unit normalization, not harmless formatting.
Do NOT excuse a missing million/thousand multiplier as scoring failure. Diagnose whether schema numeric_role, graph unit evidence, or function formula must be repaired.
Inspect missing superclass links and domain/range quarantine, missing literal definitions/valuation basis, invalid unit/currency/scope comparisons, repeated actions and wrong variable binding.
A correct executable function is not necessarily semantically correct: check semantic function-test feedback and training EM/F1.
Only propose source-grounded changes; never store reference answers as ontology assertions/functions. Preserve intervals rather than invent a midpoint.

For diagnostic training_reference.answer=null, the intended result is ABSTENTION under the task's comparability policy, not any numeric difference. Never call a mixed-basis answer correct when this reference and evaluation reject it.
For cross-period comparisons inspect actual amount-to-period/basis bindings and data property period_path/comparison_keys. If a basis restriction exists only as a description or class name, propose executable predicate-path metadata and/or correctly typed observation structure.
These path annotations must refer to model-chosen Schema predicates. Do not hardcode question IDs, years, numeric answers, or dataset IDs.

IMPORTANT: period_path is the TIME dimension, which is ALLOWED TO DIFFER in a cross-period comparison. Never include period_path, a period identity prefix, or its year/date endpoint in comparison_keys. comparison_keys are NON-TIME invariants such as a source-supported reporting basis or business scope. If no such invariants are established, leave comparison_keys empty rather than requiring equal years.
