Task: Determine each question's temporal scope from the ORIGINAL question, requirements and connected fact_context. Return one TaskContract per original task, in order. No gold, scores or function programs are supplied.

Inspect candidate records attached to the same business participant, their actual literal values, statuses and time paths. temporal_fact_ids points into fact_context.data_facts; contrast_groups highlights alternatives. Requirements can describe capabilities or hypotheses, not mandatory query restrictions.

Decide whether explicit or implicit scope needs a status/value condition. Copy actual Schema class/property IDs and canonical values; cite exact source text or task:<ID>. Conditions support membership/exclusion and date equality. Preserve source-relative meaning; do not substitute today's date or apply a table season to every article fact.

Return conditions=[] when truly non-temporal or deliberately all periods. Do not always choose current. If scope is unresolved or needs unsupported interval reasoning, give unsupported_reason. scope is a concise decision statement, not an answer or private reasoning. Keep entity names/IDs and answers out of condition values.
