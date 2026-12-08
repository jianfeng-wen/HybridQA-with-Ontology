# Typed hybrid candidate retrieval

Inputs: evidence-backed mention/concept records and a complete, versioned local ontology index. Expected reference targets never enter retrieval input.

Output: typed candidate pool with source definitions and traceable channel ranks; no ontology axioms or accepted mappings.

Pipeline: role routing -> spelling/word normalization -> class/property pool separation -> BM25 on label/definition/structure documents + normalized name matching + ONNX dense retrieval -> reciprocal rank fusion with exact-label anchor retention -> top-20 candidates -> later semantic judgment.

Implementation intentionally retains uncertainty and distinguishes type references from identity. Current class pools are broad; semantic role routing is an engineering heuristic rather than a learned type classifier. Dense retrieval is a generic English model, not finance fine-tuned. Broader-than concepts and compositional policies may still be missed. No new numerical observations are inferred.

Evaluation: 40 engineer-authored development references. 30 constructed ontology queries; 10 source-based cases of which 5 are unresolved. Positive references often specify a related type/model, not equivalence. Validate target choices independently before scientific claims. Preserve original lexical baseline and report equal-budget Recall@5 separately from top-20 retrieval. No semantic-match precision claim.

Model and vector artifacts are project-local; hashes bind vectors to the ontology and document representation. Version dependency locks and retain the reference file when sharing the project. Models and large outputs remain ignored by Git.
