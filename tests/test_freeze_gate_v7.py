from fibo_hybridqa import sequential_schema_v4 as s
from fibo_hybridqa.freeze_gate_v7 import evaluate
from test_function_registry_v7 import fixture


def test_formal_gate_requires_exact_current_graph_function_receipt(tmp_path):
    schema, function = fixture()
    training = tmp_path / "train"
    s.save(
        training / "summary.json",
        {
            "status": "completed",
            "completed": 35,
            "expected": 35,
            "freeze_ready": True,
            "runtime_incidents": [],
        },
    )
    s.save(training / "schema_final.json", schema)
    s.save(training / "functions_final.json", [function])
    s.save(
        training / "function_registry_final.json",
        {
            "receipts": {
                function["id"]: {
                    "function_id": function["id"],
                    "definition_sha256": s.digest(function),
                    "status": "passed",
                }
            }
        },
    )
    s.save(
        tmp_path / "runtime_review.json",
        {"status": "reviewed", "unresolved": []},
    )
    s.save(
        tmp_path / "round_audit/summary.json",
        {"rounds": 35, "historical_files_unchanged": True},
    )
    gate = evaluate(
        training,
        logical_validation={"status": "passed"},
        registry=None,
        runtime_review=None,
        round_audit=None,
    )
    assert gate["diagnostic_ready"] is True
    assert gate["formal_freeze_ready"] is True

    s.save(training / "function_registry_final.json", {"receipts": {}})
    blocked = evaluate(training, logical_validation={"status": "passed"})
    assert blocked["diagnostic_ready"] is True
    assert blocked["formal_freeze_ready"] is False
    assert "current_graph_execution_receipts" in blocked["blocking_checks"]


def test_formal_gate_blocks_entity_resolution_transitive_conflict(tmp_path):
    schema, function = fixture()
    training = tmp_path / "train"
    s.save(
        training / "summary.json",
        {
            "status": "completed",
            "completed": 35,
            "expected": 35,
            "freeze_ready": True,
            "runtime_incidents": [],
        },
    )
    s.save(training / "schema_final.json", schema)
    s.save(training / "functions_final.json", [function])
    s.save(
        training / "function_registry_final.json",
        {
            "receipts": {
                function["id"]: {
                    "function_id": function["id"],
                    "definition_sha256": s.digest(function),
                    "status": "passed",
                }
            }
        },
    )
    s.save(
        tmp_path / "runtime_review.json",
        {"status": "reviewed", "unresolved": []},
    )
    s.save(
        tmp_path / "round_audit/summary.json",
        {"rounds": 35, "historical_files_unchanged": True},
    )
    s.save(
        training / "questions/001/graph_adopted.json",
        {
            "entities": [],
            "object_facts": [],
            "data_facts": [],
            "issues": [],
            "chunking": {"version": "v7"},
            "chunk_audit": {
                "status": "passed",
                "coverage_complete": True,
                "hard_failures": [],
            },
            "merge_ledger": {"conflicts": []},
            "entity_resolution": {
                "stats": {"auto_merged_clusters": 2},
                "rejected_unions": [
                    {
                        "reason": "transitive merge would create identifier conflict"
                    }
                ],
            },
        },
    )
    gate = evaluate(training, logical_validation={"status": "passed"})
    assert "chunk_merge_provenance" in gate["blocking_checks"]
