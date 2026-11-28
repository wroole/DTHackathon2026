"""Trivial compiler equivalence. Compile source but never load or run the module."""

import ast
import marshal
import warnings
from types import CodeType


def code_signature(code: CodeType) -> tuple:
    constants = []
    for value in code.co_consts:
        if isinstance(value, CodeType):
            constants.append(code_signature(value))
        else:
            # Preserve constant types and signed zero. In Python, True == 1 == 1.0.
            constants.append(marshal.dumps(value, 2))
    return (
        code.co_code,
        tuple(constants),
        code.co_names,
        code.co_varnames,
        code.co_freevars,
        code.co_cellvars,
        code.co_argcount,
        code.co_posonlyargcount,
        code.co_kwonlyargcount,
        code.co_flags,
        code.co_name,
        code.co_qualname,
        code.co_exceptiontable,
    )


def compiled_signature(source: str) -> tuple:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        code = compile(source, "<greenline>", "exec", dont_inherit=True, optimize=0)
    return code_signature(code)


def is_viable(mutated: str, original_signature: tuple) -> bool:
    try:
        return compiled_signature(mutated) != original_signature
    except (SyntaxError, ValueError, OverflowError, RecursionError):
        return False


def maybe_equivalent(node: ast.Compare, parents: dict[ast.AST, ast.AST]) -> bool:
    """A redundant upper-bound test inside range(stop) is suspicious, not proof."""
    if len(node.ops) != 1 or not isinstance(node.ops[0], (ast.Lt, ast.LtE)):
        return False
    if not isinstance(node.left, ast.Name):
        return False
    parent = parents.get(node)
    while parent is not None:
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            break
        if isinstance(parent, ast.For) and isinstance(parent.target, ast.Name):
            call = parent.iter
            if parent.target.id == node.left.id and isinstance(call, ast.Call):
                if isinstance(call.func, ast.Name) and call.func.id == "range" and len(call.args) in (1, 2):
                    return ast.dump(call.args[-1]) == ast.dump(node.comparators[0])
        parent = parents.get(parent)
    return False
