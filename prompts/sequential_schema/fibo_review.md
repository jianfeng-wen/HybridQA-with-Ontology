Review FIBO/imported-ontology candidates for the supplied learned SCHEMA elements, not raw table amounts.
Local names, descriptions, parents/domains/ranges and original evidence are given. Candidate definitions and endpoints are supplied.
Return exactly one decision per local schema_id. Select only an offered candidate IRI. Cite local original source_ids.
Use select_reference only for a genuinely useful semantic reference. Reject merely lexical or remote associations.
Relations: exact_reference (same meaning and modeling role), broader_reference (a true wider concept/predicate),
related_reference (a meaningful but non-equivalent association), requires_remodeling (representation/role/type change is necessary).
Cross-kind matches MUST be requires_remodeling: e.g. a literal interest-rate field vs an object relation to a rate entity.
Same kind alone does not prove compatibility: organization types vs party roles, monetary amounts vs measures/records,
reported debt balances vs debt instruments must be distinguished. A reserve is not the warranty contract itself.
Check domain/range and datatype for properties. A generic has-value property is not an exact match to every attribute.
Do not declare metric definitions equivalent to financial instruments, or a weighted period average equivalent to a snapshot quantity.
If the local generated schema is confused (e.g. instrument typed under a measure), explain in local_schema_issue rather than
using that error to accept a bad match. Such issues are proposals requiring human review.
No suitable candidate only means this shortlist is unsuitable; do NOT declare absence from the entire FIBO ontology.
For no_suitable_candidate or uncertain selected_iri and mapping_relation must be null.
All outputs are reviewable proposals; never generate owl:equivalentClass/Property, subClassOf or live ontology changes.
Distinguish native FIBO concepts from Commons and other imports. Give concise Chinese reasons.
Return ONLY JSON according to output_schema.
