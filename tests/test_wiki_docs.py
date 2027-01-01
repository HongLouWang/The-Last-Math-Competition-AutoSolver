from __future__ import annotations

import json
import sys

from tlmc.config import repo_root

ROOT = repo_root()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.wiki.markdown_utils import SCOPES  # noqa: E402
from scripts.wiki.validate_wiki import validate_wiki_corpus  # noqa: E402


def test_committed_wiki_corpus_integrity_and_bilingual_parity() -> None:
    wiki_root = ROOT / "docs" / "wiki"
    errors = validate_wiki_corpus(wiki_root, min_pages_per_scope=5)
    assert errors == [], "Wiki validation errors:\n" + "\n".join(errors)

    sidebar_path = wiki_root / ".vitepress" / "sidebar.json"
    assert sidebar_path.is_file(), "Missing docs/wiki/.vitepress/sidebar.json"
    sidebar = json.loads(sidebar_path.read_text(encoding="utf-8"))
    for scope in SCOPES:
        assert f"/{scope}/" in sidebar, f"Missing English sidebar entry for /{scope}/"
        assert f"/zh/{scope}/" in sidebar, f"Missing Chinese sidebar entry for /zh/{scope}/"
