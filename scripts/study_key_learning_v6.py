"""Offline discovery of candidate class keys and guarded event-key migration."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from importlib.metadata import version
from pathlib import Path

from study_identity_migration_v6 import archive, replay
from study_linkml_v6 import PREPARED, write
from study_slot_binding_v6 import cohort

from fibo_hybridqa.dataset_paths import HYBRIDQA_ROOT
from fibo_hybridqa.dependency_replay_v6 import validate_program
from fibo_hybridqa.evidence_fusion_v6 import linked, violations
from fibo_hybridqa.graph_bindings_v4 import binding_issues
from fibo_hybridqa.graph_policy_v6 import enrich
from fibo_hybridqa.key_learning_v6 import (
    confirmed_aliases,
    date_value,
    discover,
    evidence_scores,
    learn_mentions,
    metrics,
    norm,
    profile,
    remap_direct,
)
from fibo_hybridqa.oak_runtime_v6 import run_function
from fibo_hybridqa.physical_units_v6 import check_graph
from fibo_hybridqa.schema_policy_v6 import check_schema
from fibo_hybridqa.sequential_schema_v4 import digest, source_material

# Reviewable raw table projections, kept separate from graph paths. Location can describe the club.
VENUE = {
    "stadium",
    "venue",
    "ground",
    "arena",
    "home stadium",
    "home venue",
    "stadium name",
}
CITY = {"city", "location", "stadium location", "home city"}
CAP = {"stadium capacity", "capacity"}
CLUB = {"team", "club", "team name"}
PROJECTIONS = {
    "Stadium": {"name": VENUE, "location": CITY, "capacity": CAP},
    "Club": {"name": CLUB, "location": CITY, "venue": VENUE},
    "Player": {
        "name": {"player"},
        "nation": {"nation"},
        "years": {"years", "years active", "date"},
    },
    "Coach": {"name": {"coach", "head coach", "manager"}, "team": CLUB},
}


def mentions(source):
    table = source["table"]
    if table["header_rows"] != [0]:
        return
    pages = {p["wiki_id"]: p for p in source["paragraphs"] if p["kind"] == "linked_passage"}
    rows = defaultdict(dict)
    for c in table["cells"]:
        rows[c["row"]][c["column"]] = c
    for label, mapping in PROJECTIONS.items():
        cols = {}
        for field, names in mapping.items():
            hits = [j for j, c in rows[0].items() if norm(c["raw_text"]) in names]
            if len(hits) == 1:
                cols[field] = hits[0]
        if "name" not in cols or (label == "Club" and "venue" not in cols):
            continue
        for i, row in rows.items():
            if not i or cols["name"] not in row:
                continue
            target = row[cols["name"]]
            if len(target["links"]) > 1:
                continue
            page = linked(target, pages)
            fields = {
                k: norm(row[j]["raw_text"])
                for k, j in cols.items()
                if j in row
                and len(row[j]["links"]) <= 1
                and norm(row[j]["raw_text"]) not in ("", "n/a", "none", "?", "unknown", "-", "–", "—")
            }
            if "name" not in fields:
                continue
            if page and norm(page["text"]) in ("", "n/a", "unknown"):
                page = None
            yield (
                label,
                {
                    "context": source["context_id"],
                    "id": target["id"],
                    "fields": fields,
                    "wiki": page["wiki_id"] if page else None,
                    "body": digest(norm(page["text"])) if page else None,
                },
            )


def raw_study(contexts):
    train, extra = defaultdict(list), defaultdict(list)
    for source, _, _ in contexts.values():
        for label, r in mentions(source):
            train[label].append(r)
    # Select candidates before reading any transfer tables.
    results = {}
    for cls, fields in PROJECTIONS.items():
        records = train[cls]
        eligible = learn_mentions(records, fields)
        complete = [r for r in records if all(k in r["fields"] for k in fields)]
        results[cls] = {
            "minimal": eligible,
            "conditional": learn_mentions(complete, fields),
            "complete_rows": len(complete),
        }
    tables = {}
    for src, hashes in cohort():
        tables[src["context_id"]] = hashes
        for label, r in mentions(src):
            extra[label].append(r)
    for cls, item in results.items():
        keys = {("name",)} | {("name", k) for k in PROJECTIONS[cls] if k != "name"}
        keys.update(
            tuple(sorted(x, key=lambda k: (k != "name", k))) for x in item["minimal"] + item["conditional"]
        )
        known = {r["wiki"] for r in train[cls] if r["wiki"]}
        fresh = [r for r in extra[cls] if r["wiki"] and r["wiki"] not in known]
        item["scores"] = {
            "+".join(key): {
                "train": evidence_scores(train[cls], key),
                "extra": evidence_scores(extra[cls], key),
                "unseen": evidence_scores(fresh, key),
            }
            for key in sorted(keys)
        }
        for key in keys:
            for part, batch in [
                ("train", train[cls]),
                ("extra", extra[cls]),
                ("unseen", fresh),
            ]:
                shared = [r for r in batch if all(k in r["fields"] for k in (*key, "name"))]
                item["scores"]["+".join(key)][part]["name_on_shared_rows"] = evidence_scores(
                    shared, ["name"]
                )
    if not tables:
        raise ValueError("Missing transfer tables")
    return {
        "transfer_tables": len(tables),
        "transfer_hashes": tables,
        "classes": results,
    }


# A reviewed interpretation of the source. Never infer the event type from uniqueness alone.
EVENT = "ScoringMilestone"
MAPPING = {
    "recordPlayer": (
        "milestonePlayer",
        "Player",
        "The player who held or shared the scoring record.",
    ),
    "appearanceYears": (
        "milestoneDate",
        "Date",
        "The complete date on the scoring record row.",
    ),
    "appearanceCount": (
        "milestoneGoals",
        "Goals",
        "The goal total when this scoring record was set.",
    ),
    "recordOpponent": (
        "milestoneOpponent",
        "Opponent",
        "The opposing team on the record date.",
    ),
}


def event_rows(src):
    rows = defaultdict(dict)
    for c in src["table"]["cells"]:
        rows[c["row"]][c["column"]] = c
    headers = {
        old: next(j for j, c in rows[0].items() if c["raw_text"] == label)
        for old, (_, label, _) in MAPPING.items()
        if sum(c["raw_text"] == label for c in rows[0].values()) == 1
    }
    if len(headers) != len(MAPPING) or src["table"]["header_rows"] != [0]:
        raise ValueError("Ambiguous event table")
    return {i: {old: rows[i][j] for old, j in headers.items()} for i in sorted(rows)}


def split_check(rows, key):
    # A within-table stress test, including collisions spanning the two parts.
    data = [
        {
            k: date_value(c["raw_text"]) if k == "appearanceYears" else norm(c["raw_text"])
            for k, c in r.items()
        }
        for i, r in rows.items()
        if i
    ]
    n = len(data) // 2
    fields = set(MAPPING) - {"appearanceCount"}
    candidates = discover({1: data[:n]}, fields, base=key[:1])
    if key not in candidates:
        raise ValueError("No first-half evidence supporting this refinement")

    def compare(rows):
        return {
            "base": metrics({1: rows}, key[:1]),
            "candidate": metrics({1: rows}, key),
        }

    return {
        "candidates": candidates,
        "first": compare(data[:n]),
        "second": compare(data[n:]),
        "combined": compare(data),
    }


def event_trial(schema, graph, source, owner, candidate):
    if candidate != ["recordPlayer", "appearanceYears"]:
        raise ValueError("Only a player plus time refinement has a reviewed mapping")
    (title,) = [p for p in source["paragraphs"] if p.get("source_uid") == "title"]
    if "goalscoring record" not in norm(title["text"]):
        raise ValueError("Unverified scoring record scope")
    rows = event_rows(source)
    split = split_check(rows, candidate)
    if split["combined"]["candidate"]["duplicate_nodes"]:
        raise ValueError("Ambiguous source key")
    trial, updated = deepcopy(schema), deepcopy(graph)
    proposed = {EVENT} | {v[0] for v in MAPPING.values()}
    if proposed & {p["id"] for group in schema.values() for p in group}:
        raise ValueError("Proposed identifiers in use")
    evidence = [{"source_id": title["id"], "quote": title["text"]}]
    key = [MAPPING[f][0] for f in candidate]
    trial["classes"].append(
        {
            "id": EVENT,
            "label": "Scoring milestone",
            "description": "A player held or shared a national scoring record on a specific date in this table.",
            "origin": "modeling_inference",
            "evidence": evidence,
            "parents": [],
            "equivalent_classes": [],
            "primary_key": [[k] for k in key],
        }
    )
    for old, (new, label, description) in MAPPING.items():
        group = "object_properties" if old in ("recordPlayer", "recordOpponent") else "data_properties"
        (prop,) = [p for p in schema[group] if p["id"] == old and p["domain"] == owner]
        header = rows[0][old]
        field = dict(
            prop,
            id=new,
            domain=EVENT,
            label="Milestone " + label,
            description=description,
            semantic_role="milestone_" + label.lower(),
            origin="modeling_inference",
            evidence=evidence + [{"source_id": header["id"], "quote": label}],
            equivalent_properties=[],
            superproperties=[],
        )
        if old == "appearanceYears":
            field["datatype"] = "date"
        trial[group].append(field)
    active = {e["id"] for e in graph["entities"] if e["class_id"] == owner}
    facts = defaultdict(dict)
    for f in updated["object_facts"] + updated["data_facts"]:
        if f.get("object") in active:
            raise ValueError("Unreviewed incoming relation")
        if f["subject"] not in active:
            continue
        old = f["predicate"]
        if old not in MAPPING or old in facts[f["subject"]]:
            raise ValueError("Unexpected or repeated event field")
        facts[f["subject"]][old] = f
    index = {r["recordPlayer"]["id"]: i for i, r in rows.items() if i}
    seen, changed = set(), []
    for node in sorted(active):
        record = facts[node]
        if set(record) != set(MAPPING):
            raise ValueError("Incomplete event")
        (ref,) = record["recordPlayer"]["evidence"]
        i = index.get(ref["source_id"])
        if not i or i in seen:
            raise ValueError("Unverified event row")
        seen.add(i)
        for old, f in record.items():
            c = rows[i][old]
            if f["evidence"] != [{"source_id": c["id"], "quote": c["raw_text"]}]:
                raise ValueError("Misaligned event cell")
            if "value" in f and f["value"] != c["raw_text"]:
                raise ValueError("Unverified event value")
            if old == "appearanceCount" and f["unit"]["unit"] != "goal":
                raise ValueError("Expected goal units")
            if old == "appearanceYears":
                f["value"] = date_value(f["value"])
            f["predicate"] = MAPPING[old][0]
        changed.append(
            {
                "row": i,
                "old": node,
                "player": record["recordPlayer"]["object"],
                "day": record["appearanceYears"]["value"],
            }
        )
    if seen != set(rows) - {0}:
        raise ValueError("Incomplete row alignment")
    for e in updated["entities"]:
        if e["id"] in active:
            e["class_id"] = EVENT
    updated, lineage = remap_direct(updated, source["context_id"], EVENT, key)
    lineage.update(
        records=changed,
        owner=EVENT,
        field=key[1],
        key=key,
        projection=MAPPING,
        split=split,
        schema=digest(trial),
        source=digest(source),
        graph=digest(updated),
    )
    return trial, updated, lineage


def probe_function(parent, trial, info):
    """Adapt the existing lookup -> association -> object plan to a player/date query."""
    fn = deepcopy(parent)
    steps = fn["steps"]
    player, opponent = info["relations"]
    fn.update(
        id="opponents_on_record_date",
        label="Opponents on the player record date",
        description="Return the opponents of a player on a dated record in this source.",
        origin="modeling_inference",
        evidence=next(c["evidence"] for c in trial["classes"] if c["id"] == info["owner"]),
        schema_dependencies=[
            "Player",
            "playerName",
            info["owner"],
            info["field"],
            player,
            opponent,
            "NationalTeam",
            "teamName",
        ],
    )
    (p,) = fn["parameters"]
    p.update(
        name="player",
        description="Player name",
        slot={"type": "string", "description": "Player name", "enum": None},
    )
    fn["parameters"].append(
        dict(
            p,
            name="day",
            description="Event day",
            slot={"type": "string", "description": "Date in the graph's format", "enum": None},
        )
    )
    steps[0]["arguments"] = {
        "entity_types": ["Player"],
        "property_filters": {"playerName": {"$param": "player"}},
    }
    steps[2]["arguments"]["relation_types"] = [player]
    steps[3]["arguments"]["items"] = {"$step": "on_day"}
    steps[4]["arguments"]["relation_types"] = [opponent]
    steps[5]["arguments"]["property_names"] = ["teamName"]
    steps[6]["arguments"]["field"] = "teamName"
    steps.insert(
        3,
        {
            "id": "on_day",
            "operator": "filter_categorical",
            "arguments": {
                "entities": {"$step": "records"},
                "conditions": [
                    {
                        "field": info["field"],
                        "values": [{"$param": "day"}],
                        "exclude": False,
                    }
                ],
            },
            "parameter": None,
            "expression": None,
        },
    )
    validate_program(fn, trial)
    return fn


def verify_calls(fn, sc, graph, src, old_fn, previous, old):
    rows = event_rows(src)
    del rows[0]
    aliases = confirmed_aliases(
        [r["recordPlayer"] for r in rows.values()],
        src["paragraphs"],
        graph,
        "playerName",
    )
    ready = enrich(sc, graph)
    old_ready = enrich(previous, old)
    baseline = deepcopy(fn)
    baseline["parameters"].pop()
    baseline["steps"].pop(3)
    baseline["steps"][3]["arguments"]["items"] = {"$step": "records"}
    baseline["schema_dependencies"].remove("milestoneDate")
    validate_program(baseline, sc)

    def execute(plan, args, rival, schema=sc, prepared=ready):
        answer = run_function(plan, args, schema, prepared, prepared=True)
        (opponent,) = plan["steps"][-3]["arguments"]["relation_types"]
        sources = {
            r["source_id"]
            for f in prepared["object_facts"]
            if f["predicate"] == opponent and f["id"] in answer["fact_ids"]
            for r in f["evidence"]
        }
        label = norm(rival["raw_text"])
        ok = (
            len(answer["value"]) == 1
            and norm(answer["value"][0]) in {label, label + " national football team"}
            and sources == {rival["id"]}
        )
        return {"value": answer["value"], "verified": ok, "cites": sorted(sources)}

    tests = []
    dates = defaultdict(set)
    for r in rows.values():
        dates[norm(r["recordPlayer"]["raw_text"])].add(date_value(r["appearanceYears"]["raw_text"]))
    all_days = set.union(*dates.values())
    for i, row in rows.items():
        player = row["recordPlayer"]["raw_text"]
        day = date_value(row["appearanceYears"]["raw_text"])
        rival = row["recordOpponent"]
        alias = aliases.get(norm(player))
        name = alias["name"] if alias else player
        args = {"player": name, "day": day}
        plain = execute(fn, {"player": player, "day": day}, rival)
        resolved = execute(fn, args, rival) if name != player else plain
        old_result = execute(
            old_fn, {"player": name, "day": row["appearanceYears"]["raw_text"]}, rival, previous, old_ready
        )
        only = execute(baseline, {"player": name}, rival)
        alternatives = sorted(all_days - dates[norm(player)])
        wrong = alternatives[i % len(alternatives)]
        negative = execute(fn, {"player": name, "day": wrong}, rival)
        tests.append(
            {
                "row": i,
                "player": player,
                "alias": alias,
                "arguments": args,
                "raw": plain,
                "resolved": resolved,
                "old_with_filter": old_result,
                "player_only": only,
                "negative_day": wrong,
                "negative_empty": negative["value"] == [] and not negative["cites"],
            }
        )
    return tests


def challenge(sc, contexts, report, library, out):
    owner = "AppearanceRecord"
    valid = [r for r in report[owner]["refinements"] if not r["flags"]]
    if len(valid) != 1:
        raise ValueError("Reassess candidate selection")
    key = valid[0]["key"]
    rounds = [
        n
        for n, (_, g, _) in contexts.items()
        if any(
            r["code"] == "DUPLICATE_PRIMARY_KEY"
            and any(e["class_id"] == owner and e["id"] in r["entities"] for e in g["entities"])
            for r in binding_issues(sc, g)
        )
    ]
    if len(rounds) != 1:
        raise ValueError("Need separate reviews for each affected context")
    (index,) = rounds
    src, old, _ = contexts[index]
    trial, updated, info = event_trial(sc, old, src, owner, key)
    check_schema(
        trial,
        {k: v for source, _, _ in contexts.values() for k, v in source_material(source).items()},
    )
    check_graph(dict(updated, issues=[]), trial, source_material(src))
    if binding_issues(trial, updated):
        raise ValueError("Key still unbound or duplicated")
    before, after = violations(sc, old), violations(trial, updated)
    retired = [
        r
        for r in before
        if r["entity"] in info["entities"] and r["constraint"] == "AppearanceRecordHasOneNation"
    ]
    if Counter((r["constraint"], r["entity"]) for r in before if r not in retired) != Counter(
        (r["constraint"], r["entity"]) for r in after
    ):
        raise ValueError("Unexpected change in shape problems")
    again, _ = remap_direct(updated, src["context_id"], info["owner"], info["key"])
    if digest(again) != digest(updated):
        raise ValueError("Non-idempotent rekey")
    for group in ("data_facts", "object_facts"):
        if len(old[group]) != len(updated[group]):
            raise ValueError("Lost assertions")
    parent = next(f for f in library if f["id"] == "get_players_by_club")
    info["relations"] = ["milestonePlayer", "milestoneOpponent"]
    fn = probe_function(parent, trial, info)
    old_fn = probe_function(
        parent, sc, {"owner": owner, "field": key[1], "relations": ["recordPlayer", "recordOpponent"]}
    )
    tests = verify_calls(fn, trial, updated, src, old_fn, sc, old)
    write(
        out / "trial.json",
        {
            "schema": trial,
            "graph": updated,
            "lineage": info,
            "function": fn,
            "control_function": old_fn,
            "calls": tests,
        },
    )
    replayed = replay(sc, trial, library, contexts, {index: updated})
    write(out / "replay.json", replayed)
    return {
        "context": index,
        "owner": info["owner"],
        "key": info["key"],
        "records": len(info["records"]),
        "facts": len(info["facts"]),
        "verified": {
            k: sum(t[k]["verified"] for t in tests)
            for k in ["player_only", "raw", "resolved", "old_with_filter"]
        },
        "retired_shape_checks": len(retired),
        "negative_empty": sum(t["negative_empty"] for t in tests),
        "unresolved_shapes": Counter(s["constraint"] for s in after),
        "replay": {k: v for k, v in replayed.items() if k != "affected"},
    }


def run(train, output):
    if any(output.resolve().is_relative_to(p.resolve()) for p in (train, PREPARED, HYBRIDQA_ROOT)):
        raise ValueError("Use separate output")
    output.mkdir(parents=True, exist_ok=False)
    sc, library, contexts = archive(train)
    graphs = {n: g for n, (_, g, _) in contexts.items()}
    report = profile(sc, graphs)
    write(output / "classes.json", report)
    raw = raw_study(contexts)
    write(output / "mentions.json", raw)
    print("Classes profiled", len(report), flush=True)
    challenge_result = challenge(sc, contexts, report, library, output)
    stats = [r["baseline"] for r in report.values()]
    failures = [f for r in report.values() for change in r["revisions"] for f in change["rejected"]]
    summary = {
        "schema": digest(sc),
        "solver": version("python-sat"),
        "classes": len(stats),
        "rejected": len(failures),
        "rejected_unbound": sum(bool(f["stats"]["unbound"]) for f in failures),
        "rejected_collision": sum(bool(f["stats"]["collision_pairs"]) for f in failures),
        "nodes": sum(r["total"] for r in stats),
        "unbound": sum(r["unbound"] for r in stats),
        "duplicates": sum(r["duplicate_nodes"] for r in stats),
        "pairs": sum(r["collision_pairs"] for r in stats),
        "affected": [k for k, v in report.items() if v["baseline"]["duplicate_nodes"]],
        "trial": challenge_result,
    }
    write(output / "summary.json", summary)
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.train, args.output)
