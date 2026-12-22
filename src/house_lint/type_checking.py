"""Recognizing `if TYPE_CHECKING:` guards, for the rules that treat them specially."""

import ast


def type_checking_names(tree: ast.Module) -> tuple[frozenset[str], frozenset[str]]:
    """Top-level names bound to `typing.TYPE_CHECKING`, and names bound to the `typing` module.

    `import typing as t` and `from typing import TYPE_CHECKING as TC` are the same guard in
    different spellings.
    """
    flag_names = {"TYPE_CHECKING"}
    module_names = {"typing"}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "typing" and alias.asname is not None:
                    module_names.add(alias.asname)
        elif isinstance(node, ast.ImportFrom) and node.module == "typing" and node.level == 0:
            for alias in node.names:
                if alias.name == "TYPE_CHECKING" and alias.asname is not None:
                    flag_names.add(alias.asname)
    return frozenset(flag_names), frozenset(module_names)


def is_type_checking_guard(
    test: ast.expr, flag_names: frozenset[str], module_names: frozenset[str]
) -> bool:
    if isinstance(test, ast.Name):
        return test.id in flag_names
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id in module_names
    )


__all__ = ["is_type_checking_guard", "type_checking_names"]
