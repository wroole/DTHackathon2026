"""Contexts where changing a token mostly creates noise instead of testing a rule."""

import ast
from pathlib import PurePosixPath


def is_test_file(file: str) -> bool:
    """True for test code (test_*.py, *_test.py, conftest.py, anything under a test/ or tests/ folder).
    The one rule every check uses, so they all agree on what is a test."""
    path = PurePosixPath(file.replace("\\", "/"))
    return (
        path.name.startswith("test_")
        or path.name.endswith("_test.py")
        or path.name == "conftest.py"
        or any(part in ("test", "tests") for part in path.parts[:-1])
    )


def parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def noisy_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == "print"
    while isinstance(func, ast.Attribute):
        func = func.value
        if isinstance(func, ast.Attribute) and func.attr in ("logging", "logger"):
            return True
    return isinstance(func, ast.Name) and func.id in ("logging", "logger")


def main_guard(test: ast.expr) -> bool:
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq):
        return False
    values = (test.left, test.comparators[0])
    has_name = any(isinstance(node, ast.Name) and node.id == "__name__" for node in values)
    has_main = any(isinstance(node, ast.Constant) and node.value == "__main__" for node in values)
    return has_name and has_main


def is_arid(node: ast.AST, parents: dict[ast.AST, ast.AST], is_test: bool = False) -> bool:
    child = None
    while node is not None:
        parent = parents.get(node)
        if isinstance(node, ast.Call) and noisy_call(node):
            return True
        if isinstance(node, (ast.JoinedStr, ast.TypeAlias, ast.type_param)):
            return True
        if isinstance(node, ast.Raise) and child is node.exc:
            return True
        if isinstance(node, ast.Assert) and not is_test:
            return True
        if isinstance(node, ast.If) and child not in node.orelse and main_guard(node.test):
            return True
        if isinstance(node, (ast.arg, ast.AnnAssign)) and child is node.annotation:
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in ("__repr__", "__str__") or child is node.returns:
                return True
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            if isinstance(node.value.value, str) and isinstance(
                parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                if node is parent.body[0]:
                    return True
        child = node
        node = parent
    return False
