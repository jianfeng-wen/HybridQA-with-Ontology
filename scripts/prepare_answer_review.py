from prepare_integrated_revision import construct
from prepare_paragraph_revision import ROOT, prepare

OUT = ROOT / "outputs/answer_review"
GROUPS = {
    "text": (5, lambda q: q["answer_from"] == "text" and q["answer_type"] == "span"),
    "lookup_control": (3, lambda q: q["answer_from"] == "table" and q["answer_type"] == "span"),
    "arithmetic_control": (2, lambda q: q["answer_from"] == "table" and q["answer_type"] == "arithmetic"),
}

if __name__ == "__main__":
    prepare(OUT, 108, GROUPS)
    construct(OUT)
