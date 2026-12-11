"""Separate diagnostic readiness from formal frozen-kernel readiness."""
from copy import deepcopy
from pathlib import Path
import json

from . import sequential_schema_v4 as s
from .function_models_v4 import template_types
from .program_contract_v6 import validate_program
from .reasoner_policy_v3 import reason


def _read(path, default=None):
    path = Path(path)
    if not path.exists():
        return deepcopy(default)
    return json.loads(path.read_text(encoding="utf-8"))


def _check(check_id, passed, detail, blocking=True):
    return {
        "id": check_id,
        "status": "passed" if passed else "failed" if blocking else "observation",
        "blocking": blocking,
        "detail": detail,
    }


def _static_contracts(schema, functions):
    errors = []
    elements = {item["id"] for values in schema.values() for item in values}
    for function in functions:
        try:
            validate_program(function, schema)
            template_types(function, schema)
            missing = sorted(
                set(function.get("schema_dependencies", [])) - elements
            )
            if missing:
                raise ValueError("Stale schema dependencies: " + repr(missing))
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            errors.append({"function_id": function.get("id"), "error": str(exc)})
    return errors


def _receipt_index(registry):
    receipts = (registry or {}).get("receipts", {})
    if isinstance(receipts, list):
        return {
            receipt["function_id"]: receipt
            for receipt in receipts
            if receipt.get("function_id")
        }
    return receipts


def _merge_audit(training):
    rows = []
    for path in sorted(Path(training).glob("questions/*/graph_adopted.json")):
        graph = _read(path, {})
        if "merge_ledger" not in graph and "chunk_audit" not in graph:
            continue
        chunk_audit = graph.get("chunk_audit") or {}
        merge_ledger = graph.get("merge_ledger") or {}
        entity_resolution = graph.get("entity_resolution") or {}
        conflicts = merge_ledger.get("conflicts", [])
        observed_issue = set(graph.get("issues", []))
        unexplained = []
        for conflict in conflicts:
            expected = (
                "Merge conflict in "
                + str(conflict.get("kind"))
                + " "
                + str(conflict.get("item_id"))
                + " from chunk "
                + str(conflict.get("chunk_id"))
            )
            if expected not in observed_issue:
                unexplained.append(conflict)
        rows.append(
            {
                "file": str(path.relative_to(Path(training))),
                "chunk_audit_status": chunk_audit.get("status"),
                "coverage_complete": chunk_audit.get("coverage_complete"),
                "hard_failures": chunk_audit.get("hard_failures", []),
                "conflict_count": len(conflicts),
                "unexplained_conflicts": unexplained,
                "entity_resolution": {
                    "stats": entity_resolution.get("stats"),
                    "rejected_unions": entity_resolution.get(
                        "rejected_unions", []
                    ),
                },
            }
        )
    failed = [
        row
        for row in rows
        if row["hard_failures"]
        or row["unexplained_conflicts"]
        or row["entity_resolution"]["rejected_unions"]
        or row.get("coverage_complete") is False
    ]
    return {
        "applicable": bool(rows),
        "graphs_checked": len(rows),
        "failed": failed,
        "status": "not_applicable" if not rows else "passed" if not failed else "failed",
    }


def evaluate(
    training,
    runtime_review=None,
    logical_validation=None,
    registry=None,
    round_audit=None,
    expected_rounds=35,
):
    training = Path(training)
    summary = _read(training / "summary.json", {})
    schema = _read(training / "schema_final.json")
    functions = _read(training / "functions_final.json")
    runtime_review = runtime_review or _read(
        training.parent / "runtime_review.json", {}
    )
    registry = registry or _read(
        training / "function_registry_final.json", {}
    )
    round_audit = round_audit or _read(
        training.parent / "round_audit/summary.json", {}
    )
    if logical_validation is None:
        owl = training / "schema_final.owl"
        logical_validation = reason(owl) if owl.exists() else {
            "status": "missing",
            "detail": "schema_final.owl does not exist",
        }
    checks = []
    complete = (
        summary.get("status") == "completed"
        and summary.get("completed") == expected_rounds
        and summary.get("expected") == expected_rounds
    )
    checks.append(
        _check(
            "training_complete",
            complete,
            {
                "status": summary.get("status"),
                "completed": summary.get("completed"),
                "expected": summary.get("expected"),
            },
        )
    )
    schema_ok = isinstance(schema, dict) and bool(schema)
    functions_ok = isinstance(functions, list) and bool(functions)
    checks.append(
        _check(
            "kernel_present",
            schema_ok and functions_ok,
            {"schema_present": schema_ok, "function_count": len(functions or [])},
        )
    )
    static_errors = _static_contracts(schema, functions) if schema_ok and functions_ok else []
    checks.append(
        _check("static_function_contracts", not static_errors, static_errors)
    )
    receipt_index = _receipt_index(registry)
    missing_receipts = []
    failed_receipts = []
    for function in functions or []:
        receipt = receipt_index.get(function["id"])
        if receipt is None or receipt.get("definition_sha256") != s.digest(function):
            missing_receipts.append(function["id"])
        elif receipt.get("status") != "passed":
            failed_receipts.append(
                {
                    "function_id": function["id"],
                    "error": receipt.get("error"),
                }
            )
    checks.append(
        _check(
            "current_graph_execution_receipts",
            not missing_receipts and not failed_receipts,
            {
                "missing_function_ids": missing_receipts,
                "failed_receipts": failed_receipts,
            },
        )
    )
    unresolved_runtime = runtime_review.get("unresolved", [])
    runtime_ok = (
        runtime_review.get("status") == "reviewed"
        and not unresolved_runtime
        and not summary.get("runtime_incidents")
    )
    checks.append(
        _check(
            "runtime_review",
            runtime_ok,
            {
                "status": runtime_review.get("status"),
                "unresolved": unresolved_runtime,
                "summary_runtime_incidents": len(summary.get("runtime_incidents") or []),
            },
        )
    )
    merge = _merge_audit(training)
    checks.append(
        _check(
            "chunk_merge_provenance",
            merge["status"] in ("passed", "not_applicable"),
            merge,
        )
    )
    logical_ok = logical_validation.get("status") == "passed"
    checks.append(
        _check(
            "hermit_consistency",
            logical_ok,
            {
                "status": logical_validation.get("status"),
                "unsatisfiable_classes": logical_validation.get(
                    "unsatisfiable_classes", []
                ),
                "detail": logical_validation.get("detail"),
            },
        )
    )
    rounds_ok = (
        round_audit.get("historical_files_unchanged") is True
        and round_audit.get("rounds", 0) >= expected_rounds
    )
    checks.append(
        _check(
            "round_audit",
            rounds_ok,
            {
                "rounds": round_audit.get("rounds"),
                "historical_files_unchanged": round_audit.get(
                    "historical_files_unchanged"
                ),
            },
        )
    )
    checks.append(
        _check(
            "training_freeze_declaration",
            summary.get("freeze_ready") is True,
            {
                "freeze_ready": summary.get("freeze_ready"),
                "note": "Training may still be diagnostically complete when this is false.",
            },
        )
    )
    formal = all(
        check["status"] == "passed" for check in checks if check["blocking"]
    )
    blockers = [
        check["id"]
        for check in checks
        if check["blocking"] and check["status"] != "passed"
    ]
    return {
        "version": "freeze-gate-v7",
        "diagnostic_ready": complete,
        "formal_freeze_ready": formal,
        "status": "formal_ready" if formal else "diagnostic_only" if complete else "blocked",
        "blocking_checks": blockers,
        "checks": checks,
        "checks_sha256": s.digest(checks),
        "meaning": (
            "diagnostic_ready permits error analysis only; "
            "formal_freeze_ready permits frozen replay/test execution."
        ),
    }
