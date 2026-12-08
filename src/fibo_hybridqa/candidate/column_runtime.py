"""Source QA entry with fair-value column roles preserved before planning."""
from ..query_planner import PROMPT
from .fair_value_columns import select_question_role, with_column_roles
from .passage_runtime import main
from .review_runtime import ReviewRuntime

VERSION = "integrated-column-role-candidate-v4"


class ColumnPlanClient:
    """Clarify only the planning request after a column has been selected."""
    def __init__(self, client):
        self.client = client

    def complete(self, system, packet):
        if system.startswith(PROMPT):
            system += ("\nThe requested fair-value column is already selected for the whole catalog. "
                       "Choose the asset category and period using exact catalog labels. "
                       "Do not put a fair-value level or total-column role in scope. "
                       "Use null for scope when the selected entry has no scope.")
        return self.client.complete(system, packet)


class ColumnRuntime(ReviewRuntime):
    def build_views(self, record):
        original, graph, audit = super().build_views(record)
        updated, column_audit = with_column_roles(graph, record["source"])
        return original, updated, {**audit, "column_roles": column_audit}

    def answer_candidate(self, graph, source, question, client):
        if graph["context_id"] != source["context_id"]:
            raise ValueError("Column evidence belongs to a different context")
        view, selection = select_question_role(graph, question)
        if selection is not None and not view["observations"]:
            return {"question": question, "context_id": graph["context_id"], "release_id": self.release_id,
                    "candidate_version": VERSION, "plan": None, "execution": None, "column_role_selection": selection,
                    "failure": {"stage": "retrieval", "code": "no_observation_for_column_role"}}
        result = super().answer_candidate(view, source, question, ColumnPlanClient(client) if selection else client)
        return {**result, "candidate_version": VERSION,
                **({"column_role_selection": selection} if selection else {})}


if __name__ == "__main__":
    main(ColumnRuntime)

