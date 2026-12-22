"""Shared by the host parser and the disposable interpreter. Standard library only."""

import ast


def exception_sites(tree):
    """Map a simple exception report to the operation which actually failed.

    A literal label, str(error) or type(error).__name__ is never evidence.
    In these slots the supervisor records the caught exception class itself.
    No explicit raise, arbitrary handling code or implicit fallback is eligible.
    """
    sites = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try) or len(node.body) != 1:
            continue
        operation = node.body[0]
        if not isinstance(operation, (ast.Expr, ast.Assign, ast.Delete, ast.AugAssign)):
            continue
        for handler in node.handlers:
            first = handler.body[0]
            if not isinstance(first, ast.Expr) or not isinstance(first.value, ast.Call):
                continue
            call = first.value
            if not isinstance(call.func, ast.Name) or call.func.id != "print":
                continue
            if (
                call.args
                and not call.keywords
                and all(_diagnostic(arg, handler.name) for arg in call.args)
            ):
                sites[first.lineno] = operation
    return sites


def _diagnostic(node, name):
    if isinstance(node, ast.Constant) and type(node.value) is str:
        return True
    if isinstance(node, ast.Name):
        return node.id == name
    if isinstance(node, ast.Attribute) and node.attr == "__name__":
        call = node.value
        spellings = {"type"}
    else:
        call = node
        spellings = {"str", "repr", "type"}
    return (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id in spellings
        and len(call.args) == 1
        and not call.keywords
        and isinstance(call.args[0], ast.Name)
        and call.args[0].id == name
    )
