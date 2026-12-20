"""Find every regex the extractor package can run, without a hand-kept list.

Shared by the tests that must hold for all patterns, present and future (linear
time on hostile input, a sound literal pre-filter). Two sources:

* compiled patterns reachable from a module global, directly or inside a
  dict / list / tuple (that is how each category declares its vendors);
* patterns written inline as a string literal in a ``re.search(...)``-style
  call, read from the source.

A pattern built at call time from a non-literal string (the per-domain
subdomain regex) cannot be found either way: ``dynamic_pattern_sites`` lists
those places so a test can demand a sample for each.
"""
from __future__ import annotations

import ast
import importlib
import os
import pkgutil
import re

import services.extractor as _pkg

_RE_FUNCS = {
    "compile", "search", "match", "fullmatch", "split",
    "findall", "finditer", "sub", "subn",
}
_MAX_DEPTH = 4


def unwrap(obj):
    """The real ``re.Pattern`` behind a pre-filter stand-in, else ``obj``."""
    inner = getattr(obj, "regex", None)
    return inner if isinstance(inner, re.Pattern) else obj


def _module_names() -> list[str]:
    # patterns first: a pattern defined there and imported elsewhere is named
    # after the module that defines it.
    names = sorted(info.name for info in pkgutil.iter_modules(_pkg.__path__) if info.name != "__main__")
    return sorted(names, key=lambda name: name != "patterns")


def module_patterns() -> dict[tuple[str, int], tuple[str, re.Pattern]]:
    """``(source, flags) -> (qualified name, pattern)`` for module globals."""
    found: dict[tuple[str, int], tuple[str, re.Pattern]] = {}

    def walk(obj, path: str, depth: int) -> None:
        obj = unwrap(obj)
        if isinstance(obj, re.Pattern):
            key = (obj.pattern, obj.flags)
            # Within the module that names it first, keep the shortest name:
            # patterns.S3_RE rather than patterns.CLOUD_BUCKET_PATTERNS[0].
            known = found.get(key)
            if known is None or (
                known[0].split(".", 1)[0] == path.split(".", 1)[0]
                and len(path) < len(known[0])
            ):
                found[key] = (path, obj)
            return
        if depth >= _MAX_DEPTH:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                walk(v, f"{path}[{k!r}]", depth + 1)
        elif isinstance(obj, (list, tuple, set, frozenset)):
            for i, v in enumerate(obj):
                walk(v, f"{path}[{i}]", depth + 1)

    for name in _module_names():
        mod = importlib.import_module(f"{_pkg.__name__}.{name}")
        for attr, val in vars(mod).items():
            if not attr.startswith("__"):
                walk(val, f"{name}.{attr}", 0)
    return found


def _const_str(node: ast.AST) -> str | None:
    """A string literal, including ``"a" + "b"`` written across lines."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _const_str(node.left), _const_str(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _flag_value(node: ast.AST) -> int | None:
    """``re.I``, ``re.DOTALL | re.IGNORECASE``... as an int; None otherwise."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
            and node.value.id == "re" and node.attr.isupper():
        return int(getattr(re, node.attr))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left, right = _flag_value(node.left), _flag_value(node.right)
        if left is not None and right is not None:
            return left | right
    return None


class _ReCalls(ast.NodeVisitor):
    def __init__(self, module: str) -> None:
        self.module = module
        self.scope: list[str] = []
        self.literal: list[tuple[str, str, int]] = []   # (where, source, flags)
        self.dynamic: list[str] = []                    # enclosing function

    def _visit_scope(self, node) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _visit_scope

    def visit_Call(self, node: ast.Call) -> None:
        fn = node.func
        if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) \
                and fn.value.id == "re" and fn.attr in _RE_FUNCS and node.args:
            source = _const_str(node.args[0])
            if source is None:
                # Module level: the compiled result is a global, found by
                # module_patterns(). Inside a function it is built per call.
                if self.scope:
                    self.dynamic.append(f"{self.module}.{'.'.join(self.scope)}")
            else:
                flags = 0
                for arg in list(node.args[1:]) + [kw.value for kw in node.keywords]:
                    value = _flag_value(arg)
                    if value is not None:
                        flags |= value
                self.literal.append((f"{self.module}:{node.lineno}", source, flags))
        self.generic_visit(node)


def _scan_sources() -> tuple[list[tuple[str, str, int]], list[str]]:
    literal, dynamic = [], []
    for name in _module_names():
        path = os.path.join(_pkg.__path__[0], f"{name}.py")
        with open(path, encoding="utf-8") as fh:
            visitor = _ReCalls(name)
            visitor.visit(ast.parse(fh.read(), filename=path))
        literal += visitor.literal
        dynamic += visitor.dynamic
    return literal, dynamic


def dynamic_pattern_sites() -> set[str]:
    """Functions that compile a pattern from a string built at call time."""
    return set(_scan_sources()[1])


def all_patterns() -> list[tuple[str, re.Pattern]]:
    """Every distinct pattern of the package as ``(name, pattern)``, sorted."""
    found = module_patterns()
    for where, source, flags in _scan_sources()[0]:
        compiled = re.compile(source, flags)
        found.setdefault((compiled.pattern, compiled.flags), (where, compiled))
    return sorted(found.values(), key=lambda item: item[0])


def name_uses(variable: str) -> set[tuple[str, str]]:
    """``(module, function)`` of every place the package reads ``variable``
    (imports and the assignment that defines it do not count). The function
    is "" at module level."""
    uses: set[tuple[str, str]] = set()

    class Visitor(ast.NodeVisitor):
        def __init__(self, module: str) -> None:
            self.module = module
            self.scope: list[str] = []

        def _visit_scope(self, node) -> None:
            self.scope.append(node.name)
            self.generic_visit(node)
            self.scope.pop()

        visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _visit_scope

        def visit_Name(self, node: ast.Name) -> None:
            if node.id == variable and isinstance(node.ctx, ast.Load):
                uses.add((self.module, ".".join(self.scope)))

    for name in _module_names() + ["__init__"]:
        path = os.path.join(_pkg.__path__[0], f"{name}.py")
        with open(path, encoding="utf-8") as fh:
            Visitor(name).visit(ast.parse(fh.read(), filename=path))
    return uses
