import hashlib
from pathlib import Path

from tlmc.sync.parsers import map_open_prs, parse_conjectures, parse_metadata

FIX = Path(__file__).parent / "fixtures"


def test_parse_metadata_statuses():
    meta = parse_metadata(FIX / "metadata_sample.csv")
    assert meta["00000000001"].status == "open"
    assert meta["00000000214"].status in {"proven", "disproven"}
    assert meta["00000000214"].first_solver


def test_parse_conjectures_hash():
    conj = parse_conjectures(FIX / "conjectures")
    md, sha = conj["00000000001"]
    assert md.startswith("# 00000000001")
    assert sha == hashlib.sha256(md.encode()).hexdigest()
    assert set(conj) == {"00000000001", "00000000214"}


def test_map_open_prs_by_files_title_and_branch_excluding_own():
    prs = [
        {"number": 1, "url": "u1", "title": "x", "headRefName": "a", "author": {"login": "alice"},
         "files": [{"path": "solutions/00000000005/alice_submission_1/report.tex"}]},
        {"number": 2, "url": "u2", "title": "Disproof of 00000000006", "headRefName": "b",
         "author": {"login": "bob"}, "files": []},
        {"number": 3, "url": "u3", "title": "y", "headRefName": "submission-00000000007",
         "author": {"login": "carol"}, "files": []},
        {"number": 4, "url": "u4", "title": "Disproof of 00000000008", "headRefName": "c",
         "author": {"login": "HongLouWang"}, "files": []},
    ]
    m = map_open_prs(prs, own_login="HongLouWang")
    assert set(m) == {"00000000005", "00000000006", "00000000007"}
    assert m["00000000005"] == [{"number": 1, "url": "u1", "author": "alice"}]
