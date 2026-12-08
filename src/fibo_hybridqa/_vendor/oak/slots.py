"""Appendix-B style runtime slots with literal evidence spans and typed values."""
from .core import check_value


def function_slot_specs(function, schema):
    """Constrain dynamic field selectors to ontology property names, without labels."""
    import copy
    specs = {name: copy.deepcopy(kind if isinstance(kind, dict) else {"type": kind})
             for name, kind in function["inputs"].items()}
    properties = sorted({name for entity in schema["entities"].values()
                         for name in entity.get("properties", {})})
    def visit(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ("field", "fields", "order_by", "tie_breaker"):
                    for item in child if isinstance(child, list) else [child]:
                        if isinstance(item, str) and item.startswith("$") and item[1:] in specs:
                            specs[item[1:]].setdefault("enum", properties)
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(function["steps"])
    return specs


def extract_runtime_slots(*, query, slot_specs, backend, task_context="", max_attempts=3):
    specs = {s["name"]: s for s in slot_specs} if isinstance(slot_specs, list) else {
        name: {"name": name, **(kind if isinstance(kind, dict) else {"type": kind})} for name, kind in slot_specs.items()}
    feedback = []
    for _ in range(max_attempts):
        response = backend.ask(
            'Extract only the declared typed runtime slots. Return JSON '
            '{"slots":{slot_name:{"value":typed_value,"evidence":exact_query_substring,'
            '"basis":"explicit|strongly_implied"}}}. Evidence must be a nonempty verbatim substring '
            'of the original query, not a paraphrase. Do not invent constraints. Required slots must be '
            'supported; omitted optional slots use their declared default. For enum slots, map the query wording '
            'to one exact canonical enum value while keeping the original wording as evidence. Never read reference answers.',
            {"query": query, "slot_specs": specs, "task_context": task_context, "feedback": feedback}, stage="slots")
        try:
            slots = response["slots"]
            if set(slots) - set(specs):
                raise ValueError("Undeclared runtime slot")
            arguments = {}
            for name, spec in specs.items():
                if name not in slots:
                    if spec.get("required", True):
                        raise ValueError(f"Missing required slot {name}")
                    if "default" in spec:
                        arguments[name] = spec["default"]
                    continue
                slot = slots[name]
                if not check_value(slot["value"], spec["type"]):
                    raise ValueError(f"Slot {name} has wrong type")
                if "enum" in spec and slot["value"] not in spec["enum"]:
                    raise ValueError(f"Slot {name} must be one of {spec['enum']}")
                if not isinstance(slot.get("evidence"), str) or not slot["evidence"].strip() or slot["evidence"] not in query:
                    raise ValueError(f"Slot {name} requires a verbatim query evidence span")
                if slot.get("basis") not in ("explicit", "strongly_implied"):
                    raise ValueError(f"Slot {name} requires an attribution basis")
                arguments[name] = slot["value"]
            return {"arguments": arguments, "slots": slots}
        except (KeyError, TypeError, ValueError) as exc:
            feedback.append({"error": str(exc), "previous": response})
    raise ValueError(f"Runtime slot extraction failed: {feedback[-1]['error']}")
