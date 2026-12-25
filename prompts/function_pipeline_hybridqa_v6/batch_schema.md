Task: Build ONE incremental Schema S from the shared requirements, all source views and previous_schema. Return output_schema JSON.

Modeling:
- Define reusable classes, typed relations and attributes. Separate entities from association/event/observation records; bind qualifiers to the record they describe.
- Verify each covered requirement has usable paths for EVERY required participant type. A class/property ID alone does not demonstrate coverage. Declare unsupported scope when paths cannot express it.
- Check domain/range, direction and semantic grain. For association records define their business participant predicates. Use specific semantic_role values; avoid generic attribute roles.
- Do not infer universal cardinality or identity from the few observed instances. Return primary_key=[] on ALL class upserts; committed keys are restored and new keys selected separately.

Evidence and compatibility:
- Cite a literal substring of the exact evidence_index source unit, preserving original spelling and grammar. Use a shorter exact span when uncertain; source_id aliases are expanded by code. Questions are not instance evidence.
- Preserve committed IDs and signatures. Broadening endpoints requires actual superclass/equivalence paths accepting every old participant type; do not equate unrelated classes or narrow endpoints without migration.
- Map every global requirement exactly once in coverage; report representation gaps explicitly.

When previous_schema contains TimeCore_, reuse it unchanged. Covered temporal needs require temporal_bindings={requirement_id,class_id,kind}. The class must inherit TimeCore_QualifiedFact and have business participants. Use the inherited interface; do not create parallel time classes/properties or use object restrictions to enumerate literal strings.
