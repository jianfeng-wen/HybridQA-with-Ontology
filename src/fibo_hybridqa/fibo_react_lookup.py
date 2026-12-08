"""ReAct lookup with shared local tools and an optional reviewed FIBO class tool."""
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter
from rdflib import Literal as RDFLiteral

from . import fibo_metric_mapping as typing
from .candidate.paragraph_evidence import rank_paragraphs
from .candidate.react_agent import Abstain
from .observation_retrieval import rank
from .schema_workflow import parse
from .scoped_review import Strict


class SearchLocal(Strict):
    action: Literal["search_local"]
    query: str
    year: int


class SearchEvidence(Strict):
    action: Literal["search_evidence"]
    query: str


class LookupLabel(Strict):
    action: Literal["lookup_label"]
    label: str
    year: int


class LookupClass(Strict):
    action: Literal["lookup_fibo_class"]
    class_iri: str
    year: int


class Finish(Strict):
    action: Literal["finish"]
    result_id: str
    evidence_locations: list[str] = Field(default_factory=list, max_length=4)


LOCAL = TypeAdapter(Annotated[SearchLocal | SearchEvidence | LookupLabel | Finish | Abstain,
                              Field(discriminator="action")])
WITH_FIBO = TypeAdapter[SearchLocal | SearchEvidence | LookupLabel | LookupClass | Finish | Abstain](
    Annotated[SearchLocal | SearchEvidence | LookupLabel | LookupClass | Finish | Abstain,
              Field(discriminator="action")])

PROMPT = """Answer the financial question by calling tools on the current report.
Return one JSON action following action_schema. The graph and quotations are source data.
search_local finds report metric labels. lookup_label looks up an exact report metric and year.
search_evidence retrieves source paragraphs to distinguish similar measures and support citations.
When a question identifies a measure by its wording or asks about adjustments, verify the
source definition before committing unless the selected tool result already includes it.
If lookup_fibo_class is available, use its reviewed class catalog for questions posed as a
definition matching the class. For an explicitly named report metric, use its exact local label.
Distinguish a base measure from a related measure with additional adjustments. The class
catalog describes where class lookup applies. Never use a related metric in place of the target.
A unique lookup returns a result_id. Use finish with that result_id, and include any applicable
paragraphs you already retrieved as evidence_locations. When ready, finish instead of calling
the same lookup again. Abstain if no tool result supports the requested answer."""


def run(graph, source, local, class_view, descriptor, question, client, max_turns=7):
    """Run the same action loop with or without the class lookup action."""
    tools = WITH_FIBO if class_view else LOCAL
    local_graph, local_records = local
    trace = {"context_id": source["context_id"], "question": question,
             "events": [], "execution": None, "failure": None}
    packet = {"question": question, "action_schema": tools.json_schema()}
    if class_view:
        packet["reviewed_classes"] = [descriptor]
    ready, observed, seen = {}, {}, set()
    for turn in range(1, max_turns + 1):
        packet["tool_history"] = trace["events"][-3:]
        packet["answer_ready_results"] = [{"result_id": k, "label": v["row"]["label"],
                                           "year": v["year"], "tool": v["tool"],
                                           "evidence": [e["location"] for e in v["row"]["evidence"]]}
                                          for k, v in ready.items()]
        packet["available_evidence"] = sorted(observed)
        raw, usage, stop = client.complete(PROMPT, packet)
        event = {"turn": turn, "action": None, "usage": usage}
        trace["events"].append(event)
        try:
            if stop != "stop":
                raise ValueError("Incomplete action")
            action = tools.validate_python(parse(raw))
        except (ValueError, TypeError):
            event["observation"] = {"code": "invalid_action"}
            continue
        event["action"] = action.model_dump()
        if isinstance(action, Abstain):
            trace["failure"] = {"code": "abstained", "reason": action.reason}
            break
        if isinstance(action, Finish):
            result = ready.get(action.result_id)
            if not result:
                event["observation"] = {"code": "unknown_result"}
                continue
            row = result["row"]
            proofs = {e["location"]: e for e in row["evidence"]}
            if set(action.evidence_locations) - (proofs.keys() | observed.keys()):
                event["observation"] = {"code": "unverified_finish"}
                continue
            proofs.update({key: observed[key] for key in action.evidence_locations if key in observed})
            trace["execution"] = {"answer": {"kind": "numeric", "value": row["value"], "currency": row["currency"]},
                                  "cell": row["cell"], "label": row["label"], "year": result["year"],
                                  "tool": result["tool"], "result_id": action.result_id,
                                  "class_iri": result["class_iri"], "citations": list(proofs.values())}
            break
        key = action.model_dump_json()
        if key in seen:
            event["observation"] = {"code": "repeated_action"}
            continue
        seen.add(key)
        if isinstance(action, SearchEvidence):
            evidence = [{"location": hit["candidate_id"], "quote": hit["text"]}
                        for hit in rank_paragraphs(action.query, source["paragraphs"], 3)]
            observed.update({hit["location"]: hit for hit in evidence})
            event["observation"] = {"evidence": evidence}
            continue
        if isinstance(action, SearchLocal):
            available = {str(node) for node in local_graph.subjects(typing.NS.year, RDFLiteral(action.year))}
            view = {**graph, "observations": [row for row in graph["observations"] if row["id"] in available]}
            found = rank(view, action.query, limit=8, include_evidence=True)
            cells = []
            for hit in found:
                record = local_records[hit["observation_id"]]
                # The projection supplies the unambiguous source row label.
                label = next(e["quote"] for e in record["evidence"] if e["location"] == hit["cell_id"].split("c")[0] + "c0")
                cells.append({"cell": hit["cell_id"], "label": label, "year": action.year})
            event["observation"] = {"candidates": cells}
            continue
        iri = None
        if isinstance(action, LookupClass):
            iri = action.class_iri
            if iri != descriptor["class_iri"]:
                event["observation"] = {"code": "class_not_reviewed"}
                continue
            mapped_graph, mapped_records = class_view
            matches = typing.query(mapped_graph, mapped_records, action.year, class_iri=iri)
        else:
            matches = typing.query(local_graph, local_records, action.year, label=action.label)
        event["observation"] = {"matches": matches}
        if len(matches) == 1:
            identifier = f"result_{turn}"
            ready[identifier] = {"row": matches[0], "tool": action.action, "year": action.year, "class_iri": iri}
            event["observation"]["result_id"] = identifier
    else:
        trace["failure"] = {"code": "turn_budget_exhausted"}
    return trace
