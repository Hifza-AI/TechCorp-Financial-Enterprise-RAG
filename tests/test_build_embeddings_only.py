"""--only into the main index folder is refused: it would replace the full index (28 Dec 2026)."""
import sys

import pytest

import build_embeddings as B


def test_only_into_main_folder_is_refused(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["build_embeddings.py", "--only", "Target"])
    with pytest.raises(SystemExit, match="ALONE"):
        B.main() if hasattr(B, "main") else exec(open(B.__file__, encoding="utf-8").read(), {"__name__": "__main__"})
