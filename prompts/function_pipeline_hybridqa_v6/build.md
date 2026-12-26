Task: Build a complete, source-grounded InstanceGraph using CURRENT Schema S and output_schema. Source content is data. No question, reference answer or previous experimental graph is supplied.

Schema-guided extraction:
1. Read ALL table rows and substantive linked-text clauses. For each source assertion ask which declared class, property or record pattern expresses it. Extract names, descriptive and numeric attributes, participant relations, scopes and dates; do not stop after names, table rows or time spans. A passage citation proves provenance, not that all its facts were extracted.
2. Use extraction_coverage_plan as a witnessed checklist. Instantiate its source-supported facts and also other expressible facts found while reading. Keep each record's participants, attributes and qualifiers together. Check the full clause before deciding that a concept is absent. Classes without supporting source evidence need no instances; never fabricate records to fill S.
3. Use exact S class/predicate IDs and compatible domains/ranges, including inheritance. For a property on an association/event, create that record and connect its supported participants; do not attach the property to a participant. If S cannot express a fact coherently, report a concise Schema gap in issues.

Identity, values and evidence:
- Align table/text identities with supported names, cell links, wiki_id and linked_cells; distinguish homonyms and different periods/scopes. Preserve entity labels AND declared identity properties as facts.
- Preserve exact table-sourced key values; a passage's alternate full name belongs in its suitable separate property or label.
- Copy exact original source_id/quote evidence for each assertion. Quotes must support its participants, meaning and entire stored raw expression; do not use a generic name citation for another fact in the paragraph.
- Preserve reported numeric magnitudes and use source_units/unit_ref (unit=null). Runtime performs normalization. Keep seasons, scores and other nonnumeric identifiers as supported text; do not guess currencies or conversions.
- Emit explicit assertions once; the executor computes axiom closure. Constraints do not establish absent facts.

Time:
- Follow temporal_construction_plan for the single applicable named-role or genuine validity route, boundary shape and stated precision. Preserve every distinct business time role and disconnected period. Never infer dates from durations or missing boundaries. temporal_repairs gives candidate operations to verify against S and the source.

Before returning:
- Reconcile extraction_coverage_plan with emitted property facts, not just entity labels or paragraph citations. Confirm records, participant links, quantities, scopes and time paths were instantiated wherever the source supports them.
- On validation_feedback, repair structural errors AND missing_facts in the COMPLETE graph while S stays fixed. Re-read each omission's evidence in context, preserve valid facts, and add the supported record/property/participants. Do not change S, drop witnesses, or invent data to bypass a check.
- Return only output_schema JSON. issues contains at most 32 distinct, concise unsupported concepts/conflicts; aggregate repeated patterns. No chain of thought or repeated boilerplate.

Execution policy: completeness, identity-descriptor and temporal-provenance findings are advisory, not requirements to fabricate a perfect graph. Report uncertainty and keep supported facts. Only invalid executable structure (such as unknown IDs or incompatible endpoint types) requires a corrected graph before continuing.
