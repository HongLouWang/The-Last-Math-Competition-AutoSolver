from tlmc.rework.policy import has_changes_requested, should_detect


def _rev(author: str, state: str) -> dict:
    return {"type": "review", "author": author, "state": state}


def test_latest_review_per_author_wins():
    assert has_changes_requested([_rev("m", "CHANGES_REQUESTED")])
    assert not has_changes_requested([_rev("m", "CHANGES_REQUESTED"), _rev("m", "APPROVED")])
    assert not has_changes_requested([_rev("m", "CHANGES_REQUESTED"), _rev("m", "DISMISSED")])
    assert has_changes_requested([_rev("a", "APPROVED"), _rev("b", "CHANGES_REQUESTED")])
    assert not has_changes_requested([{"type": "comment", "author": "m", "body": "x"}])


def test_should_detect_matrix():
    cr = [_rev("m", "CHANGES_REQUESTED")]
    assert should_detect("closed", "closed", []) == "closed"
    assert should_detect("closed", "open", cr) is None
    assert should_detect("changes_requested", "open", cr) == "changes_requested"
    assert should_detect("changes_requested", "closed", []) is None
    assert should_detect("both", "closed", []) == "closed"
    assert should_detect("both", "open", cr) == "changes_requested"
    assert should_detect("both", "merged", cr) is None
    assert should_detect("both", "superseded", cr) is None
