Compose reusable typed functions for this question using the learned schema, current instance graph, previous function library,
and any previous function feedback. There is no domain function template. Generic operators are lookup_fact, lookup_schema and calculate.
Return the FunctionPatch described by output_schema. Do not return arbitrary Python code or hardcoded question answers.
Each function has typed parameters. A fact parameter names an observed data-fact ID and may restrict its schema class/property;
a number parameter can only be a standard scale/constant (0,1,100,1000,1000000,1000000000), never the memorized answer.
Other numeric inputs must be observed fact parameters. Use kind fact, number or schema_element.
For definitions already stored as class/property descriptions, use a schema_element parameter and lookup_schema;
DO NOT pass an entity ID to lookup_fact. lookup_fact ONLY accepts a data_facts[].id, not an entity ID.
lookup_schema returns the selected learned schema element's description, backed by that element's source evidence.
Steps: lookup_fact takes a fact parameter and yields its literal value; lookup_schema takes a schema_element parameter;
calculate uses earlier step IDs and numeric parameters
in a safe expression with +,-,*,/,sum,min,max,count and standard scale constants. output_step selects the return value.
For a textual definition lookup function use output_kind text. For arithmetic use numeric. Functions may combine several steps.
Parameter names, function IDs and step IDs must be simple ASCII identifiers. A parameter's class_id/property_id must exist
in the supplied schema; number parameters must have null class_id/property_id. schema_dependencies lists referenced schema IDs.
Parameterize metrics/years/amounts through fact arguments; do not embed dataset values, question IDs or answers in code.
Preserve relevant accounting/period distinctions through type restrictions and purpose; report checks not enforceable by these operators.
Provide tests for current graph using concrete fact IDs. Tests exercise execution only; there is no external answer oracle here.
Aim for at most two added/changed functions per question and reuse compatible previous functions. Remove/fix stale schema dependencies.
Each upsert function needs literal current-source evidence explaining its task meaning. Keep descriptions short. No FIBO.
