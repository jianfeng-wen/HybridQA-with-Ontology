"""Apply source-row binding before the existing graph planner."""
from .column_runtime import ColumnRuntime
from .comparison_rows import comparison_view
from .fair_value_columns import QUESTION_LEVEL, QUESTION_TOTAL
from .passage_runtime import main

VERSION = "integrated-comparison-row-candidate-v5"


class RowRuntime(ColumnRuntime):
    def answer_candidate(self, graph, source, question, client):
        column_query = graph.get("column_roles") and (QUESTION_LEVEL.search(question) or QUESTION_TOTAL.search(question))
        view, selection = (graph, None) if column_query else comparison_view(graph, source, question)
        if selection and selection["status"] != "bound":
            return {"question": question, "context_id": graph["context_id"], "release_id": self.release_id,
                    "candidate_version": VERSION, "plan": None, "execution": None, "comparison_row_selection": selection,
                    "failure": {"stage": "retrieval", "code": selection["status"]}}
        result = super().answer_candidate(view, source, question, client)
        return {**result, "candidate_version": VERSION, **({"comparison_row_selection": selection} if selection else {})}


if __name__ == "__main__":
    main(RowRuntime)

