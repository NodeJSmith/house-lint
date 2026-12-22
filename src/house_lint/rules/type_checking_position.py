"""Detect top-level TYPE_CHECKING blocks followed by imports."""

import ast

from house_lint.analysis import CandidateFinding, append_candidate, candidate_for_statement
from house_lint.python_source import PythonSource
from house_lint.type_checking import is_type_checking_guard, type_checking_names


def detect(
    source: PythonSource, options: object, *, limit: int | None = None
) -> list[CandidateFinding]:
    """Return HSL003 candidates for misplaced top-level type-checking guards."""
    tree = source.tree
    flag_names, module_names = type_checking_names(tree)
    findings: list[CandidateFinding] = []
    for index, node in enumerate(tree.body):
        if not isinstance(node, ast.If) or not is_type_checking_guard(
            node.test, flag_names, module_names
        ):
            continue
        if any(isinstance(later, (ast.Import, ast.ImportFrom)) for later in tree.body[index + 1 :]):
            append_candidate(
                findings,
                candidate_for_statement(
                    source, "HSL003", "if TYPE_CHECKING block followed by imports", node
                ),
                source,
                limit,
            )
    return findings


__all__ = ["detect"]
