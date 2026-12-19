"""Display entry points for the HybridQA v6 research workflow."""

import argparse


def main():
    parser = argparse.ArgumentParser(
        description="HybridQA v6",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Run these scripts from the repository root:
  Prepare data       python scripts/prepare_hybridqa_football_v1.py
  Train and evaluate python scripts/run_schema_generalization_v6.py --help
  Freeze             python scripts/freeze_hybridqa_v6.py --help
  Evaluate           python scripts/run_hybridqa_frozen_v6.py --help
  Compare arms       python scripts/run_test_arms_v6.py --help
  SPIRES study       python scripts/study_spires_v6.py --help
  Column binding     python scripts/study_slot_binding_v6.py --help
  Evidence fusion    python scripts/study_evidence_fusion_v6.py --help
  Limit diagnosis    python scripts/study_constraint_diagnosis_v6.py --help
  Identity migration python scripts/study_identity_migration_v6.py --help
  Key discovery      python scripts/study_key_learning_v6.py --help
  Requirements       python scripts/study_requirements_v6.py --help
  Domain preview     python scripts/preview_domain_requirements_v6.py --help
  Batch training     python scripts/run_batch_hybridqa_v6.py --help
  Joint schema       python scripts/study_joint_schema_v6.py --help
  Query bindings     python scripts/study_query_bindings_v6.py --help
  Text extraction    python scripts/study_text_extraction_v6.py --help
  Text episodes      python scripts/study_text_extraction_v6.py --guided --help
  Requirement paths  python scripts/audit_requirement_paths_v6.py --help
  Header comparison  python scripts/study_header_cells_v6.py --help
  Column projection  python scripts/study_role_projection_v6.py --help
  Passage audit      python scripts/audit_spires_passages_v6.py --help

See README.md for data paths and use a new output directory for each run.""",
    )
    parser.parse_args()
    parser.print_help()


if __name__ == "__main__":
    main()
