"""Enable reviewed monetary lookups at the source QA entry point."""
from .lookup_review import review_lookup
from .passage_runtime import ParagraphRuntime, main

VERSION = "integrated-lookup-review-candidate-v3"


class ReviewRuntime(ParagraphRuntime):
    def extend_with_paragraphs(self, prior, source, question, client):
        reviewed = review_lookup(prior, source, question, client)
        result = super().extend_with_paragraphs(reviewed, source, question, client)
        return {**result, "candidate_version": VERSION}


if __name__ == "__main__":
    main(ReviewRuntime)
