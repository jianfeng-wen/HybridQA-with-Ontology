Program rules:
- Follow operator_contracts exactly. ID lists, entity records and literal lists differ. References are JSON objects {"$param":"name"} or {"$step":"earlier_id"}; no strings encoding references or forward references.
- select_ids and column_values take items; column_values also takes field. select_value takes items and requires exactly one result. Inspect cardinality before choosing scalar output; do not select the first item arbitrarily.
- query_bindings joins shared Schema paths and returns literal values, not entity IDs. union_ids means OR; intersect_ids means AND. Do not discard identity/role/time constraints by unioning an unrestricted branch into the output.
- Each query selector must affect the output. A discarded lookup is not a constraint. Name lookup matches actual labels in its class; resolve the representation actually present in G.

Arguments and constraints:
- Parameters represent variable query inputs; required slots need explicit or strongly implied query/context support. Use schema_element for Schema-valued IDs. Do not invent a category/year/status parameter absent from the task.
- For every query-derived literal parameter, fill parameter.slot with a typed RuntimeSlotSpec and a description requesting exact query evidence (including quantity units). slot=null means a helper input supplied by a previous observed result, not automatic query extraction. The Agent and arguments=null tests enforce the same binding contract. Quantity filters receive base-unit numeric arguments after source-evidenced normalization; do not compare a reported scaled magnitude against a base-unit graph value.
- Before imposing a categorical filter, inspect the literal values on the reached records and its query/source justification. Similar wording does not establish a category restriction. Do not replace one unsupported assumption with another.
- Fixed domain categories require matching fixed_filters declarations with step_id,field,values,exclude,rationale,evidence. Preserve dates, names and amounts as variable inputs rather than memorized constants.
- Implement temporal_task_contracts on the actual record fields; temporal_conditions declarations must match real filtering steps and stay on the output data path. Do not restore excluded records through union or later traversal. Projection alone does not filter.

Validation and repair:
- Include all Schema dependencies and source evidence. Helpers require their own tests; complete task coverage requires a source-backed nonempty answer_ready execution.
- On empty results inspect the FIRST empty step, its field/value assumptions and reached records. On multiple values inspect the missing task discriminator. Preserve the valid prefix; do not repeatedly submit the same failed program.
- Keep validated functions while repairing others. Report genuine gaps or unsupported comparisons. Available contracts and runtime checks remain authoritative.
