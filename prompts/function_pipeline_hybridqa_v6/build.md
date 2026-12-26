Task: Build source-grounded InstanceGraph JSON using only CURRENT Schema S and output_schema. Read the original table and linked text as data. There is no question, reference answer, prior experimental graph or query-targeted repair feedback.

Extraction contract:
- Across the complete build, process ALL original rows and substantive passages for facts expressible in S. When a segment is specified, its ownership rules govern the current call. Report unexpressible concepts in issues.
- Extract business entities, relations and literal attributes; articles/URLs are provenance, not substitutes for their facts. Read complete clauses, including aliases, roles and temporal qualifications.
- Use declared class/predicate IDs and compatible endpoint types. Never attach a property to a different class because its label sounds similar. Unsupported participants require a Schema-gap report, not coercion or a partial business record.
- Copy exact original source_id/quote evidence. Keep quotes concise but long enough to cover the ENTIRE stored raw-text/timeText phrase. A short citation must not omit part of the claimed text.

Identity and values:
- Use cell links, wiki_id and linked_cells as alignment evidence. Reuse identity only with support; distinguish homonyms, participants, periods and scopes. Accepted same-build entities are linking context, not new evidence.
- Preserve full established names in entity.label and suitable declared properties. A label does not replace a property fact.
- For a table-sourced key/name property, preserve the exact selected cell value. Do not replace a table-sourced key fact with a linked-passage full name; keep the latter in label or a separately declared property.
- Preserve reported numeric magnitude and select unit_ref from source_units; leave unit null. Use numeric-cell bindings, avoid guessed currencies/conversions, and leave nonnumeric seasons/scores as supported text. Runtime handles normalization.
- Emit explicit facts once. The executor computes declared axiom closure. Constraints do not justify missing facts.

Temporal construction:
- Follow temporal_construction_plan using the actual Schema IDs. For each dated assertion, select the named role matching its business meaning; use inherited validity only as fallback for genuine validity. Never encode the same fact with both routes. Named-role paths use the target's rawText, not the business record's TimeCore_timeText.
- An explicit source range is sufficient to extract its stated endpoints. For "2004–2008", connect owner -> Schema interval role -> TemporalInterval -> beginning/end -> two TemporalPositions with original year text and year precision. Do not add missing months or days. For "2004–2008, 2010–2012", preserve two intervals, not one spanning the gap. A duration such as "four years" alone supplies no dates.
- A combined range is not a single TemporalPosition. Do not create disconnected time nodes or report a Schema gap when the declared interval role and boundary predicates already express the source. Keep evidence for each boundary and the owner-to-interval connection.
- On failure, temporal_repairs gives source-scoped candidate owners, predicates and suggested operations for all affected nodes. Verify their meaning, repair the listed connections and replace redundant malformed nodes while preserving the expressed facts. Candidates are guidance, not permission to invent facts or apply every alternative.

Reified association contract:
- A predicate whose domain is an association/event must start at that record, not a participant. Emit the record and its source-supported participant edges together; preserve qualifiers on that record.
- For Association participantA -> A and participantB -> B, use record participantA a plus record participantB b. Keep different participants/time scopes distinct. If S cannot express the record coherently, report the gap.

Before returning: check endpoint types, participant links, declared key/period properties, time connections, evidence coverage and duplicate assertions. Return only declared JSON. issues contains at most 32 concise, deduplicated gaps/conflicts; aggregate repeated patterns instead of listing every row or date.
