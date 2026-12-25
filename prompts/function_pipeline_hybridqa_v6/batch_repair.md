Task: Revise the shared Schema for the ENTIRE batch from the joint diagnosis. Return output_schema JSON; G and F will be rebuilt afterward.

Preserve committed IDs, keys and signatures. Use current corpus evidence for changed meanings, copying exact original spans without correcting grammar. Fix reusable modeling gaps, not one sample's answer; do not introduce instance-specific classes/predicates or facts.

For each requirement, verify paths for its participant types and map coverage exactly once. Broaden endpoints only with real superclass/equivalence paths preserving old accepted types. Report unsupported scope instead of fabricating evidence or equating unrelated classes.

Reuse fixed TimeCore_ definitions unchanged and return valid temporal_bindings for covered temporal needs. Preserve business participants, source-relative status and time precision; a missing endpoint does not establish currentness.

Recheck class grain, property ownership and entity versus history separation. Return modeling_decisions for changed business classes. Domain time-role predicates use semantic_role="temporal_role:<snake_case_role>" with a foundation position/interval range; bind covered roles by property_id. Preserve distinct decision, planned/actual occurrence and validity roles. Do not replace these roles with one generic validity time or infer current values from the largest date.
