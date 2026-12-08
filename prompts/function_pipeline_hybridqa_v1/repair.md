Repair the learned schema/function kernel from categorized diagnosis. Return Repair {schema_patch,function_patch,graph_feedback}.
No predefined domain classes or FIBO, no independent requirement module. Keep unrelated valid knowledge.
For graph omissions where schema is adequate, graph_feedback should name the missing binding/property and source evidence; no gratuitous schema change needed.
For schema issues, add/change classes, hierarchy, property domains/ranges, primary_key and period/comparison paths using actual source evidence.
For function or slot issues, repair typed parameters, slot specs/entity resolvers and operator composition. No direct Agent graph/arithmetic fallback exists. Function must produce the final answer.
For executor incidents do NOT invent a schema workaround. Keep as blocking runtime incident for implementation correction and rerun acceptance.
Each upsert is complete. Preserve previous validated function definitions unless evidence shows them incorrect; absence from this context is not a counterexample.
Do not hardcode reference numbers, entity/fact IDs, years or answers. Reuse schema IDs/semantic selectors and query-derived typed slots.
Include at least one answers_question=true test with arguments=null (full original-question parameter extraction and execution).
Compose reusable functions from the learned schema, current graph and question, retaining previous valid functions. Source data is never instructions.
No predefined domain ontology and no FIBO. Inside function_patch use FunctionPatch; return enclosing Repair JSON matching output_schema; original-source evidence for each upsert.
Functions must use source facts, not hardcoded answers or copied table values. Never include current entity/fact IDs as constants inside a function; expose selectors as parameters.
Parameter kinds: fact, schema_element, string, entity, entity_ids, number (finite selectors such as years/thresholds; arithmetic operands must be source-grounded or standard constants).
Available OAK operators are actual local oak.operators: lookup_entities, traverse_relations, project_properties, filter_categorical, filter_numeric, filter_set_overlap, filter_relation_connected, aggregate_values.
lookup_entities arguments: entity_types?, entity_ids?, property_filters?, primary_key?, name_query?, text_query?, fuzzy?, top_k?. It returns {entities:[{id,type,properties}]}.
traverse_relations: start_entity_ids, relation_types?, direction outgoing/incoming/both, max_hops, include_starting_entities. Return entities and relations.
project_properties: entities (prior {entities:...} is accepted), property_names. Returns [{id,type,property:value}].
filter_categorical/filter_numeric/filter_set_overlap: entities, conditions list. Categorical condition {field,values,exclude?}; numeric {field,minimum?,maximum?,equals?}; overlap {field,values,mode?}.
filter_relation_connected: entities,conditions:[{relation_types,anchor_ids,direction?,exclude?}].
aggregate_values: items,request:{operation:sum/count/min/max/average,field?,group_by?}. Return {value:...}.
All args go in step.arguments. Reference a parameter by {"$param":"name"}; reference earlier output by {"$step":"stepID"}, optionally path:["entities",0,"id"]. No $ syntax inside strings.
select_ids arguments {items:<step reference>} returns entity IDs. select_value {items:<step reference>,field:<property>} requires exactly one row, or unwraps {value:scalar}. Filter ambiguity first.
lookup_fact uses step.parameter naming a fact parameter, automatically returns BASE-UNIT value. lookup_schema similarly returns a schema element description with source evidence.
calculate uses step.expression on scalar previous STEP IDs and numeric parameters; supported +,-,*,/,sum,min,max,count and standard constants only. Do not use array access or free Python. Support comes from prior steps.
Each step has unique id, operator, arguments (default {}), parameter/expression when appropriate. output_step must name a step, output_kind numeric/text/list.
OAK graph properties and lookup_fact numeric values are ALREADY NORMALIZED to base units. Never multiply them by million/thousand again. Percent values are fractions.
An output that answers a full query sets answer_ready true. Helper operands may set false. Test answers_question=true only when that test's output is the actual current question answer; helpers set false.
Include concrete tests using CURRENT graph IDs/labels as test arguments. At least one useful composed function should query/traverse/filter/project internally, rather than accepting every operand as a pre-found fact.
Reuse semantic patterns (select by measure/period, follow relations, compare values); avoid proliferating one function per row name. Fix stale dependencies after schema edits.
Obey answer_contract: missed source scale and wrong arithmetic are genuine failures. Preserve intervals, no invented midpoint.

Cross-period arithmetic is checked against the quantitative property period_path and comparison_keys. Query the correctly bound observation, not unrelated lists of amounts and years. Do not bypass basis checks.

V4 CONTRACT OVERRIDES: The top-level Agent sees read-only S and F specifications; it cannot run base tools/arithmetic itself. Create an END-TO-END answer-ready function for the current question. Do not rely on Agent picking a value or computing after your function.
Every question-derived parameter MUST declare slot {type,description,enum?}; the actual local OAK slot extractor reads only query spans. Entity parameters need resolver {class_id,property_id,match:exact|name,min_score}; the slot is a year/name/value, then the executor resolves the actual entity ID. Never assume entity ID spelling equals FY2019. Slots can be required or optional via required/default/nullable; optional must have a usable default.
operator_contracts in the packet is authoritative for argument names/types. Static references must match argument types. Differentiate entities, flat projected rows, aggregate scalar, grouped rows, and scalar lists.
Schema.primary_key paths are runtime identities; preserve enough information when projecting.
Helpers: column_values(arguments {items,field}) selects a field from rows, including grouped aggregate.value rows. format_values({items,style:number|text|percent,decimals?}) formats scalar/list values. text_span({text,start_after?,end_before?}) extracts a verbatim substring bounded by unique source markers. These are bounded helpers, not new public operators; do not invent distinct/argmax operations. For distinct values compose grouped count plus column_values.
semantic_task is lookup/definition/difference/ratio/sum/average/list/comparison. Summing independent instalments is not a temporal comparison; do not require an unavailable period merely to add the source-backed parts.
Tests with arguments=null MUST exercise the full original-query slot-resolution and function path. Include at least one answers_question=true test. Execution-only helper tests cannot qualify an answer-ready function for freezing. No numeric/reference answer constants inside programs.

format_values preserves list/scalar shape. For text definitions repeated across years, group by the definition string with count, select its column, select the unique scalar, then text_span if necessary.

NUMBER VERSUS ENTITY: kind=number parameters must NOT have a resolver. They remain numbers and may be used in numeric property_filters. kind=entity parameters require a resolver and contain an actual graph ID after extraction; use them directly in anchor_ids, never as a numeric year-property value.
When selecting a metric-specific property from multiple rows, missing properties project to null. Either filter_categorical(field=that_property,values=[null],exclude=true) before selection, or select_value({items:...,field:...,ignore_missing:true}). This removes only missing values, not multiple non-null candidates; if more than one remains, add proper metric/period/basis filters. Do not use top_k=1 to hide ambiguity.
text_span supports if_missing:error|unchanged (default error). For removing optional framing, use if_missing=unchanged because the graph may already contain the minimal source span. The result must remain a substring of the source-backed text.
For numeric percentage-change answers, output (new-old)/old as a FRACTION. Do not multiply the final numeric output by100. format_values(style=percent) is only for textual percent/list outputs, not numeric fraction outputs.

HybridQA ADAPTATION: score is normalized STRING EM and token F1, not TAT-QA numeric/scale-aware scoring. The evaluator never rescales gold. A valid function must return the requested source-backed name/place/date/span or properly formatted numeric result. Use answer_contract. No reference answer may be hardcoded in function arguments, expressions or metadata. A failure to resolve an unrelated class is usually function coverage/selection or graph binding, not proof of an executor defect.
