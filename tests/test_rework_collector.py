from tlmc.gh import GhError
from tlmc.rework.collector import collect_raw
from tlmc.rework.summarizer import ChainSummarizer, HeuristicSummarizer, Summary


class _FakeGh:
    def __init__(self, *, inline_err: bool = False, log_err: bool = False):
        self.inline_err = inline_err
        self.log_err = log_err

    def pr_view(self, repo, n):
        return {
            "state": "CLOSED",
            "comments": [{"author": {"login": "m"}, "body": "uses sorry in lemma 3", "createdAt": "t"}],
            "reviews": [{"author": {"login": "r"}, "state": "CHANGES_REQUESTED", "body": "Please fix"}],
            "statusCheckRollup": [
                {
                    "name": "lean",
                    "conclusion": "FAILURE",
                    "detailsUrl": "https://github.com/o/r/actions/runs/42/job/1",
                },
                {
                    "name": "lint",
                    "conclusion": "SUCCESS",
                    "detailsUrl": "https://github.com/o/r/actions/runs/99/job/2",
                },
            ],
        }

    def pr_inline_comments(self, repo, n):
        if self.inline_err:
            raise GhError("boom")
        return [{"user": {"login": "m"}, "body": "axiom propext not allowed", "path": "a.lean"}]

    def pr_failed_log(self, repo, run_id):
        if self.log_err:
            raise GhError("log boom")
        return "error: unknown constant foo"


def test_collect_and_heuristic():
    raw = collect_raw(_FakeGh(), "o/r", 7)
    assert len(raw["failed_checks"]) == 1
    assert raw["failed_checks"][0]["run_id"] == "42"
    assert "unknown constant" in raw["failed_checks"][0]["log"]
    assert raw["inline"][0]["path"] == "a.lean"

    s = HeuristicSummarizer().summarize(raw)
    assert s.known is True
    assert s.category in {"lean_error", "axioms"}
    assert len(s.action_items) >= 1


def test_collect_tolerates_inline_and_log_errors():
    raw = collect_raw(_FakeGh(inline_err=True, log_err=True), "o/r", 7)
    assert raw["inline"] == []
    assert raw["failed_checks"][0]["log"] == ""


def test_heuristic_unknown_on_empty_feedback():
    s = HeuristicSummarizer().summarize({"comments": [], "reviews": [], "inline": [], "failed_checks": []})
    assert s.known is False
    assert s.category == "unknown"


def test_chain_summarizer_falls_back_on_error():
    class _Broken:
        def summarize(self, raw):
            raise RuntimeError("agent crashed")

    chain = ChainSummarizer([_Broken(), HeuristicSummarizer()])
    res = chain.summarize({"comments": [{"body": "duplicate already solved"}], "reviews": [], "inline": [], "failed_checks": []})
    assert res.known is True and res.category == "duplicate"

    class _Unknown:
        def summarize(self, raw):
            return Summary("unknown", "", [], known=False)

    chain2 = ChainSummarizer([_Unknown(), HeuristicSummarizer()])
    res2 = chain2.summarize({"comments": [], "reviews": [], "inline": [], "failed_checks": [{"name": "ci", "log": ""}]})
    assert res2.known is True and res2.category == "ci_failure"
