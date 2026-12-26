Task: Revise the shared Schema for the ENTIRE batch from the joint diagnosis. Return output_schema JSON; G and F will be rebuilt afterward.

Preserve committed IDs, keys and signatures. Use current corpus evidence for changed meanings, copying exact original spans without correcting grammar. Fix reusable modeling gaps, not one sample's answer; do not introduce instance-specific classes/predicates or facts.

For each requirement, verify paths for its participant types and map coverage exactly once. Broaden endpoints only with real superclass/equivalence paths preserving old accepted types. Report unsupported scope instead of fabricating evidence or equating unrelated classes.

Reuse fixed TimeCore_ definitions unchanged and return valid temporal_bindings for covered temporal needs. Preserve business participants, source-relative status and time precision; a missing endpoint does not establish currentness.

Recheck class grain, property ownership and entity versus history separation. Return modeling_decisions for changed business classes. Domain time-role predicates use semantic_role="temporal_role:<snake_case_role>" with a foundation position/interval range; bind covered roles by property_id. Preserve distinct decision, planned/actual occurrence and validity roles. Do not replace these roles with one generic validity time or infer current values from the largest date.

Preserve explicit identity attributes using identity_name/identity_identifier/identity_alias/identity_descriptor on Schema literal properties; declare this meaning once, without a duplicate descriptor list in modeling_decisions. Entity designs retain scoped key_candidates and identity_limitation where unresolved; labels do not replace literal attributes. Association/event/history records need no artificial identity descriptor; ordinary notes, positions and quantities stay ordinary attributes. Do not promote a source-scoped key, unqualified name or unsupported uniqueness claim into a cross-source primary_key. Current committed keys remain protected by migration checks.
