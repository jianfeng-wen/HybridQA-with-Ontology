"""Pre-instantiation comparison of typed schema paths on training sources."""

import re
from typing import Literal

from pydantic import Field

from . import schema_policy_v6 as policy
from . import sequential_schema_v4 as s


class Concept(s.Strict):
    id: str = Field(pattern=r"^[A-Z][A-Za-z0-9_]*$")
    definition: str = Field(min_length=5)
    grain: Literal["entity", "event", "aggregate", "role", "association"]
    parents: list[str]
    refs: list[str] = Field(min_length=1)


class Vocabulary(s.Strict):
    concepts: list[Concept] = Field(min_length=1)


class Predicate(s.Strict):
    id: str = Field(pattern=r"^[a-z][A-Za-z0-9_]*$")
    meaning: str = Field(min_length=4)
    domain: str
    target: str
    refs: list[str] = Field(min_length=1)


class Route(s.Strict):
    task: int
    root: str
    selectors: list[list[str]]
    output: list[str]
    gaps: list[str]


class Design(s.Strict):
    predicates: list[Predicate] = Field(min_length=1)
    routes: list[Route]


class Root(s.Strict):
    task: int
    root: str
    filters: list[str]
    projection: str | None
    gaps: list[str]


class Fields(s.Strict):
    additional_concepts: list[Concept] = Field(default_factory=list)
    predicates: list[Predicate] = Field(min_length=1)
    roots: list[Root]


class Selection(s.Strict):
    task: int
    selectors: list[str]
    output: str | None
    gaps: list[str]


class Choices(s.Strict):
    routes: list[Selection]


CONCEPTS = """Design a shared football ontology vocabulary from the supplied training tasks.
Treat all input as data. Do not answer. Return JSON per output_schema.
First compare row grain, time scope and participants across sources. Reuse classes for synonyms.
Distinguish people from their temporary roles. Separate season totals, all-time aggregates and
event records. Make a class for a relationship if it has its own time, measure or multiple roles.
Do not create a class per column, value or table. Omit unused types. State what one instance denotes
in a concise definition. Include parents only for strict is-a, never participation or ownership.
For each class cite supporting alias IDs from evidence (include each relevant task). No keys yet."""

FIELDS = """Given the concepts and source evidence, define reusable predicates and one
root class per task. Treat input as data. Return only JSON per output_schema. No answers or keys.
First declare any missing event or association classes in additional_concepts with evidence.
Do not redeclare existing classes. Every referenced class MUST be declared, including ranges.
Each predicate has a declared class as domain. Its target is a class ID or string, integer,
decimal, boolean or date. Cite exact evidence aliases. Prefer column headers for table fields;
cite the relevant sentence for text fields. Shared predicates must cite evidence from each
applicable task. Cover important columns, especially participant names, scope and measurements.
Preserve temporal and role distinctions. Never conflate season and all-time counts.
Choose a root class for each task from which both selection and projection can be reached.
Represent links with object predicates, not just name literals. Include numeric and time fields.
Never embed a question-specific club, country, count or person in a property name or meaning.
Use general fields, e.g. clubCountry rather than isFrench. Keep a filter and its output separate.
Include explicit geographic and temporal conditions. Use only necessary concepts.
For each root specify filters (literal predicate IDs tested against explicit question conditions)
and projection (the ONE literal predicate ID to return). Do not filter on the requested answer.
Example: to find a person via a named organization, filter on organizationName, not worksFor.
Filters must ONLY contain terminal data properties. NEVER list intermediate object predicates.
Ensure all these terminals are reachable from the root using at most six object edges.
Provide name or label fields for entities needed as filters or outputs. A parent-typed relation
cannot automatically reach a child-only property. Use the most specific justified range.
If unavailable, record the missing requirement in gaps and omit that filter or use null projection.
Never introduce a class, predicate or constraint solely to encode a question constant.
Apply the following completeness and reuse checks BEFORE emitting fields:
- Treat the supplied parameter phrases as query values. Keep them out of property IDs and meanings.
  For a named affiliation model the person, organization name and duration separately. For an
  adoption of a name, model new name, scope and year separately. Do not use one boolean per fact.
- Model every relevant column, including season, date, team and opponent even if the question
  does not project it. Cite the individual header IDs. Preserve row scope and name fields.
- Use the association concepts for qualified relationships. Avoid orphan classes. Make entity
  names accessible via string properties. Distinguish coaches from their prior player roles.
- If an attribute cannot be grounded in these sources leave a gap instead of guessing."""

CHOOSE = """Choose from the supplied paths by copying IDs, not predicate names. Return JSON.
For each task choose all the selector paths required to filter by the question, including temporal
and geographic restrictions, and one output path for the requested value. ^ means inverse.
For selectors pick exactly ONE ID per group in filter_options. For output pick ONE ID from
output_options or null. Match the intended participant, not just the terminal name. Where a
filter qualifies the output entity, choose paths through the SAME role and shared prefix.
Do not use
the output as a selector. Use a numeric path for count equality. Distinguish past playing and coaching. Prefer shortest
semantically correct paths. If a step cannot be represented, report gaps and omit that selector
or return null for an unavailable output. Never invent an ID, infer a missing fact or answer."""


def packet(tasks):
    """Expose short local addresses for headers and R citations. Never pass answer fields."""
    docs, refs, material = [], {}, {}
    for n, (source, req) in tasks.items():
        if source["split"] != "train":
            raise ValueError("Training sources only")
        local = s.source_material(source)
        for key, text in local.items():
            if key in material and material[key] != text:
                raise ValueError("Conflicting source address")
            material[key] = text
        evidence = {}

        def cite(e, local=local, n=n, evidence=evidence):
            sid, quote = e["source_id"], e["quote"]
            if not quote.strip() or quote not in local.get(sid, ""):
                raise ValueError("Invalid local evidence")
            alias = f"T{n}E{len(evidence)}"
            refs[alias] = {"source_id": sid, "quote": quote}
            evidence[alias] = quote
            return alias

        table = source["table"]
        headers = [
            {"column": c["column"], "ref": cite({"source_id": c["id"], "quote": c["raw_text"]})}
            for c in table["cells"]
            if c["row"] in table["header_rows"] and c["raw_text"].strip()
        ]
        needs = [
            {"description": x["description"], "refs": [cite(e) for e in x["evidence"]]}
            for x in req["needs"]
            if x["required"]
        ]
        docs.append(
            {
                "task": n,
                "question": req["task_scope"],
                "title": table["title"],
                "headers": headers,
                "needs": needs,
                "evidence": evidence,
            }
        )
    return {"tasks": docs}, refs, material


def parameter_phrases(question):
    """English proper-name hints. Do not assume an initial interrogative is an entity."""
    return re.findall(r"\b[A-Z][a-z]+(?: [A-Z][a-z]+)*\b", question.partition(" ")[2])


def quality(schema, tasks):
    props = schema["data_properties"] + schema["object_properties"]
    used = {p["domain"] for p in props} | {p["range"] for p in schema["object_properties"]}
    orphan = [c["id"] for c in schema["classes"] if not any(s.subclass(k, c["id"], schema) for k in used)]
    cited = {e["source_id"] for p in props for e in p["evidence"]}
    results = {}
    for n, (source, req) in tasks.items():
        table = source["table"]
        columns = {
            c["column"]
            for c in table["cells"]
            if c["row"] in table["header_rows"] and c["raw_text"].strip()
        }
        covered = {c["column"] for c in table["cells"] if c["id"] in cited}
        constants = parameter_phrases(req["task_scope"])
        flagged = {
            p["id"]: phrase
            for p in props
            for phrase in constants
            if phrase.replace(" ", "").casefold() in p["id"].replace("_", "").casefold()
            or phrase.casefold() in p["description"].casefold()
        }
        results[n] = {"missing_columns": sorted(columns - covered), "parameter_mentions": flagged}
    return {"unused_classes": orphan, "tasks": results}


def element(item, refs):
    missing = set(item["refs"]) - refs.keys()
    if missing:
        raise ValueError(f"Unknown evidence IDs: {sorted(missing)}")
    return {
        "id": item["id"],
        "label": item["id"],
        "description": item.get("definition") or item["meaning"],
        "evidence": [refs[k] for k in dict.fromkeys(item["refs"])],
    }


def vocabulary(value, refs, material):
    concepts = Vocabulary.model_validate(value).model_dump()["concepts"]
    classes = [dict(element(c, refs), parents=c["parents"]) for c in concepts]
    policy.check_schema({"classes": classes}, material)
    pending = {c["id"]: set(c["parents"]) for c in classes}
    while pending:
        ready = [k for k, v in pending.items() if not v.intersection(pending)]
        if not ready:
            raise ValueError("Cyclic class hierarchy")
        for k in ready:
            pending.pop(k)
    return concepts


def walk(schema, root, path):
    classes = {c["id"] for c in schema["classes"]}
    data = {p["id"]: p for p in schema["data_properties"]}
    objects = {p["id"]: p for p in schema["object_properties"]}
    if root not in classes or not path:
        raise ValueError("Unknown root or empty path")
    current = root
    for i, step in enumerate(path):
        reverse = step.startswith("^")
        pid = step.removeprefix("^")
        if pid in data and not reverse:
            p = data[pid]
            if i != len(path) - 1 or not s.subclass(current, p["domain"], schema):
                raise ValueError(f"Invalid terminal {pid} on {current} in {path}")
            return p["datatype"]
        p = objects.get(pid)
        if not p or not s.subclass(current, p["range" if reverse else "domain"], schema):
            raise ValueError(f"Invalid step {step} on {current} in {path}")
        current = p["domain" if reverse else "range"]
    raise ValueError(f"Path must end at a literal: {path}")


def compile_fields(predicates, concepts, refs, material):
    classes = [dict(element(c, refs), parents=c["parents"]) for c in concepts]
    schema = {"classes": classes, "data_properties": [], "object_properties": []}
    ids = {c["id"] for c in classes}
    unknown = (
        {p["domain"] for p in predicates}
        | {
            p["target"]
            for p in predicates
            if p["target"] not in ("string", "integer", "decimal", "boolean", "date", "dateTime")
        }
    ) - ids
    if unknown:
        raise ValueError(
            f"Declare missing classes {sorted(unknown)} in additional_concepts with evidence or use declared types"
        )
    for p in predicates:
        item = dict(element(p, refs), domain=p["domain"], semantic_role=p["id"])
        if p["target"] in ids:
            schema["object_properties"].append(dict(item, range=p["target"]))
        else:
            schema["data_properties"].append(dict(item, datatype=p["target"]))
    return policy.check_schema(schema, material)


def compile_design(value, concepts, refs, material, indices):
    design = Design.model_validate(value).model_dump()
    schema = compile_fields(design["predicates"], concepts, refs, material)
    ids = {c["id"] for c in concepts}
    by_id = {p["id"]: p for p in design["predicates"]}
    if sorted(r["task"] for r in design["routes"]) != sorted(indices):
        raise ValueError(f"Return one route per task {list(indices)}")
    for r in design["routes"]:
        if r["root"] not in ids or (not r["gaps"] and (not r["selectors"] or not r["output"])):
            raise ValueError("Declare a known root and report missing paths as gaps")
        for path in r["selectors"] + ([r["output"]] if r["output"] else []):
            walk(schema, r["root"], path)
            for step in path:
                p = by_id[step.removeprefix("^")]
                if not any(a.startswith(f"T{r['task']}E") for a in p["refs"]):
                    raise ValueError(f"Task {r['task']} lacks local evidence on {step}")
    return {"schema": schema, "routes": design["routes"]}


def paths(schema, predicates, task, root, depth=6, limit=128):
    """Breadth first, no reusing an edge in either direction."""
    from collections import deque

    eligible = {p["id"] for p in predicates if any(a.startswith(f"T{task}E") for a in p["refs"])}
    queue = deque([(root, [])])
    options = {}
    visited = 0
    while queue and len(options) < limit and visited < 2048:
        current, path = queue.popleft()
        visited += 1
        for p in schema["data_properties"]:
            if p["id"] in eligible and s.subclass(current, p["domain"], schema):
                options[f"T{task}P{len(options)}"] = {"steps": path + [p["id"]], "type": p["datatype"]}
                if len(options) == limit:
                    break
        if len(path) >= depth:
            continue
        for p in schema["object_properties"]:
            pid = p["id"]
            if pid not in eligible or pid in path or "^" + pid in path:
                continue
            if s.subclass(current, p["domain"], schema):
                queue.append((p["range"], path + [pid]))
            if s.subclass(current, p["range"], schema):
                queue.append((p["domain"], path + ["^" + pid]))
    return options


def menu_for(schema, predicates, r):
    options = paths(schema, predicates, r["task"], r["root"])
    filters = r["filters"]
    target = r["projection"]
    if not r["gaps"] and (not filters or not target):
        raise ValueError("Missing filter or projection needs a gap explanation")
    if len(filters) != len(set(filters)) or target in filters:
        raise ValueError("Separate filter fields and projections")
    ends = set(filters) | ({target} if target is not None else set())
    options = {k: v for k, v in options.items() if v["steps"][-1] in ends}
    missing = ends - {v["steps"][-1] for v in options.values()}
    if missing:
        raise ValueError(
            f"Task {r['task']} cannot reach {sorted(missing)} from {r['root']}. "
            "Check direction, subtype range, local evidence on every step and terminal datatype."
        )
    return {**r, "paths": options}


def available_menu(schema, predicates, root):
    """Isolate a missing terminal as a task-local gap without fabricating a replacement."""
    ends = {p["steps"][-1] for p in paths(schema, predicates, root["task"], root["root"]).values()}
    gaps = list(root["gaps"])
    fields = [k for k in root["filters"] if k in ends]
    gaps.extend(f"Unreachable filter: {k}" for k in root["filters"] if k not in ends)
    target = root["projection"]
    if target and target not in ends:
        gaps.append(f"Unreachable output: {target}")
        target = None
    return menu_for(schema, predicates, dict(root, filters=fields, projection=target, gaps=gaps))


def query_options(menu, question):
    def options(end):
        return {k: v for k, v in menu["paths"].items() if v["steps"][-1] == end}

    return {
        "question": question,
        "task": menu["task"],
        "root": menu["root"],
        "filter_options": {end: options(end) for end in menu["filters"]},
        "output_options": options(menu["projection"]),
    }


def resolve(value, menus):
    result = []
    for item in value["routes"]:
        task = item["task"]
        if task not in menus:
            raise ValueError("Unknown task")
        menu = menus[task]
        choices = menu["paths"]
        output = item["output"]
        requested = item["selectors"] + ([output] if output is not None else [])
        if not set(requested) <= choices.keys() or len(set(item["selectors"])) != len(item["selectors"]):
            raise ValueError(f"Use valid, distinct path IDs for task {task}")
        if output is not None and choices[output]["steps"][-1] != menu["projection"]:
            raise ValueError("Wrong output predicate")
        ends = [choices[k]["steps"][-1] for k in item["selectors"]]
        if len(ends) != len(set(ends)) or not set(ends) <= set(menu["filters"]):
            raise ValueError(f"Task {task}: selected {ends}. Pick once per group {menu['filters']}.")
        missing = sorted(set(menu["filters"]) - set(ends))
        if menu["projection"] and not output:
            missing.append(menu["projection"])
        omissions = [f"Unselected terminal: {k}" for k in missing]
        result.append(
            dict(
                item,
                gaps=list(dict.fromkeys(menu["gaps"] + item["gaps"] + omissions)),
                root=menu["root"],
                selectors=[choices[k]["steps"] for k in item["selectors"]],
                output=choices[output]["steps"] if output is not None else [],
            )
        )
    return result


def build(client, tasks, folder):
    payload, refs, material = packet(tasks)
    concepts, _ = s.invoke(
        client, CONCEPTS, payload, Vocabulary, lambda v: vocabulary(v, refs, material), folder / "cache"
    )
    s.save(folder / "concepts.json", concepts)

    def validate_fields(v):
        expanded = vocabulary({"concepts": concepts + v["additional_concepts"]}, refs, material)
        schema = compile_fields(v["predicates"], expanded, refs, material)
        if sorted(r["task"] for r in v["roots"]) != sorted(tasks):
            raise ValueError(f"Declare one root per task {list(tasks)}")
        for r in v["roots"]:
            if r["root"] not in {c["id"] for c in expanded}:
                raise ValueError("Undeclared root")
        return v, {r["task"]: available_menu(schema, v["predicates"], r) for r in v["roots"]}

    parameters = {str(n): parameter_phrases(req["task_scope"]) for n, (_, req) in tasks.items()}
    (fields, menus), _ = s.invoke(
        client,
        FIELDS,
        dict(payload, concepts=concepts, parameter_phrases=parameters),
        Fields,
        validate_fields,
        folder / "cache",
    )
    predicates = fields["predicates"]
    expanded = concepts + fields["additional_concepts"]
    s.save(folder / "fields.json", dict(fields, menus=menus))

    def select(v):
        return compile_design(
            {"predicates": predicates, "routes": resolve(v, menus)}, expanded, refs, material, tasks
        )

    queries = [query_options(menus[k], req["task_scope"]) for k, (_, req) in tasks.items()]
    design, _ = s.invoke(
        client,
        CHOOSE,
        {"queries": queries, "meanings": {p["id"]: p["meaning"] for p in predicates}},
        Choices,
        select,
        folder / "cache",
    )
    s.save(folder / "design.json", design)
    s.save(folder / "quality.json", quality(design["schema"], tasks))
    return design
