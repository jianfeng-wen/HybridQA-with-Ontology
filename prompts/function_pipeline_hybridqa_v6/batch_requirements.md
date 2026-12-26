Task: Analyze task_description T and the complete batch Dt into ONE reusable ontology requirements specification R. Return output_schema JSON; do not answer the questions.

Evidence and scope:
- Distinguish stable entities, association/event records and aggregates. Preserve identity, participants, roles, time, geography, equality and aggregation scope.
- Require explicit, source-grounded identity descriptors (names, codes, identifiers, scope/issuer where present). Node labels and internal IDs do not replace Schema attributes. Separate a descriptor used to find candidates from a key justified to merge entities across sources; do not infer identifier scope or uniqueness from one observed row.
- Identify table row grain and attribute ownership, using text to supplement or correct headers. Distinguish intrinsic properties from versioned facts; request history only when changes or historical queries warrant it. Name each time's business role: the value being dated, when a decision/event occurred, when it applies, and when the system learned it are different. Do not assume two dates are interval boundaries or every dated attribute needs a log class.
- Use basis=task for needs derived from T/questions, corpus for observed structure, and modeling_hypothesis for domain knowledge needing validation. A hypothesis is not a proven fact, primary key or cardinality.
- Select displayed source_refs; do not write quotes or invent/concatenate addresses. The controller restores original text. Corpus needs require source_refs; task/hypothesis needs may omit them.
- Every displayed table cell is addressable, including cells tagged reference_kind=empty_cell. Such a source_ref supports a structural observation that this source cell is blank; the controller restores its row/column/header in structural_evidence, never an invented quotation. A blank cell does not establish zero, false, not-applicable or the absence of a real-world fact. Preserve missing-value handling as a task capability; a statement about an entire corpus needs evidence beyond one blank cell.
- Task applicability and evidence ownership differ: a need can apply to several tasks while citing one source.

Deliverable:
- Unify recurring needs across the batch, with unique IDs. Describe capabilities rather than enumerate instance facts or create classes for particular names/numbers.
- Include one competency per original task in order. Every need referenced by that competency must list the task in its tasks field.
- Keep modeling capabilities separate from query restrictions. State when a selector is explicit, implied, ambiguous or merely an observed corpus feature; do not turn a paraphrase into an unsupported category restriction.
- Explain unsupported scope. Observed uniqueness and query selectors do not establish identity or universal constraints.
