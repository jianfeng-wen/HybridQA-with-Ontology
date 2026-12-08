Repair the CURRENT learned ontology using the judge diagnosis, actual graph/trace and source evidence.
Return a JOINT KernelPatch with schema_patch and function_patch. Repair whichever component the evidence actually implicates;
an empty patch for an unaffected component is valid. Do not return vocabulary annotations in place of structural repair.
You may add/change/delete classes, typed object relations, data properties, inheritance and supported constraints.
Do not insert the target answer or task-specific computed result as a class/property definition.
Each changed element needs literal original-source evidence. Preserve earlier valid schema structure where its meaning remains correct.
Fix all references when removing or renaming an element. Never solve a mismatch by assigning every entity to one universal class.
Do not invent external ontology mappings. Empty patch is allowed if diagnosis does not justify an ontology change; explain in rationale.
Return ONLY JSON matching output_schema. All upsert objects must be complete. No FIBO.
Function patches use typed fact/number/schema_element parameters and lookup_fact/lookup_schema/calculate steps, as in the existing library.
When changing schema IDs/domains/ranges, update affected function dependencies/types in the same patch.
Never hardcode the observed answer in a formula or function description. Include current-graph execution tests.
