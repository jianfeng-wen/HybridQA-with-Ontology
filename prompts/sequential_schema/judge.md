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
