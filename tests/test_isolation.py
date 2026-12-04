"""The agent package must not be able to reach the answer key or the flag file."""

from __future__ import annotations

import ast
from pathlib import Path

AGENT_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "triage"
FORBIDDEN_TEXT = ("scenarios.yaml", "demo.flagd.json", "flag_file", "TRIAGE_FLAG_FILE")


def test_agent_never_imports_the_eval_package() -> None:
    for path in AGENT_PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            assert not any(n == "evals" or n.startswith("evals.") for n in names), path


def test_agent_never_references_the_answer_key() -> None:
    for path in AGENT_PACKAGE.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for text in FORBIDDEN_TEXT:
            assert text not in source, f"{path.name} mentions {text}"
