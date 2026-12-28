"""AST-based CI guardrail for backend runtime logging coverage and broad exception hygiene.

Enforces four invariants across ``backend/src``:
  1. Runtime module logging coverage is at least ``MIN_COVERAGE_PCT`` (80.0%) of
     non-``__init__.py`` runtime modules. Pure data-definition modules (Pydantic
     schemas, static prompt modules, constant tables, Protocol interfaces, and
     logging configuration itself) are explicitly excluded so developers never
     add artificial log statements to non-runtime files.
  2. Exception handlers must follow strict observability hygiene:
       - Broad exception handlers (``except Exception``, ``except BaseException``,
         or bare ``except:``) must not swallow errors with a bare ``pass`` / ``...``
         body, omit both a log call and an unconditional re-raise, or emit
         ``debug`` / ``info`` / ``warning`` / ``error`` / ``critical`` / ``log``
         calls without preserving stack traces via ``exc_info=True`` (or
         ``logger.exception``) unless unconditionally re-raising or annotated
         with ``# logging-guardrail: ignore[broad-except]: <reason>``.
       - Narrow exception handlers (``except <Error>:``) must not swallow errors
         with a bare ``pass`` / ``...`` body unless annotated with an explicit
         inline opt-out pragma including a reason:
         ``# logging-guardrail: ignore[silent-except]: <reason>``.
  3. ``await asyncio.gather(..., return_exceptions=True)`` must not discard its
     return value (bare expression statement or assignment to ``_``) unless
     annotated with an explicit inline opt-out pragma including a reason:
     ``# logging-guardrail: ignore[discarded-gather]: <reason>``.
  4. ``asyncio.create_task(...)``, ``*.submit(...)``, and local helper wrappers
     returning their task/future must not discard their returned task/future
     (bare expression statement or assignment to ``_``), and ``task.cancel()``
     inside an async ``finally`` block must await the cancelled task, unless
     annotated with an explicit inline opt-out pragma including a reason:
     ``# logging-guardrail: ignore[discarded-task]: <reason>``.

Run from the repo root:
    python backend/scripts/check_logging_guardrails.py
"""

from __future__ import annotations

import ast
import io
import re
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_reconfigure):
    _reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "backend" / "src"

MIN_COVERAGE_PCT: float = 80.0

PRAGMA_RULE_BROAD_EXCEPT = "broad-except"
PRAGMA_RULE_SILENT_EXCEPT = "silent-except"
PRAGMA_RULE_DISCARDED_GATHER = "discarded-gather"
PRAGMA_RULE_DISCARDED_TASK = "discarded-task"

_PRAGMA_RE = re.compile(
    r"logging-guardrail:\s*ignore\[(?P<rule>[a-z-]+)\]\s*(?:(?::|-)\s*(?P<reason>.*))?$",
)

LOGGER_RECEIVER_NAMES: frozenset[str] = frozenset({"logger", "_logger", "log", "logging"})
LOG_EMIT_METHODS: frozenset[str] = frozenset(
    {"debug", "info", "warning", "warn", "error", "critical", "exception", "log"}
)
STACK_REQUIRED_METHODS: frozenset[str] = frozenset({"debug", "info", "warning", "warn", "error", "critical", "log"})

# Pure data-definition, static prompt, constant, interface, and logging-setup modules
# excluded from the runtime coverage denominator.
EXCLUDED_NON_RUNTIME_FILENAMES: frozenset[str] = frozenset({"schemas.py", "prompt.py", "constants.py"})
EXCLUDED_NON_RUNTIME_PREFIXES: tuple[str, ...] = ("schemas/",)
EXCLUDED_NON_RUNTIME_RELATIVE: frozenset[str] = frozenset(
    {
        "api/v1/ports.py",
        "api/v1/router.py",
        "business_api/contract.py",
        "business_api/openapi.py",
        "core/base_schema.py",
        "core/logging.py",
        "memory/config.py",
        "memory/state.py",
        "observability/status.py",
        "tools/descriptions.py",
    }
)

# core/logging.py contains fail-closed recursion-safe exception handlers that must not log.
BROAD_EXCEPT_EXEMPT_RELATIVE: frozenset[str] = frozenset({"core/logging.py"})


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


@dataclass(frozen=True)
class CoverageReport:
    total_runtime: int
    logged_runtime: int
    coverage_pct: float
    unlogged_modules: tuple[str, ...]
    excluded_modules: tuple[str, ...]


def is_excluded_non_runtime(rel_posix: str) -> bool:
    """Return True when a module is a pure data-definition / static / config file excluded from coverage."""
    if rel_posix in EXCLUDED_NON_RUNTIME_RELATIVE:
        return True
    if any(rel_posix.startswith(prefix) for prefix in EXCLUDED_NON_RUNTIME_PREFIXES):
        return True
    filename = rel_posix.rsplit("/", 1)[-1]
    return filename in EXCLUDED_NON_RUNTIME_FILENAMES


def _is_logger_call(node: ast.Call, methods: frozenset[str]) -> bool:
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr not in methods:
        return False
    value = func.value
    if isinstance(value, ast.Name) and value.id.lower() in LOGGER_RECEIVER_NAMES:
        return True
    if isinstance(value, ast.Attribute) and value.attr.lower() in LOGGER_RECEIVER_NAMES:
        return True
    return False


def _module_emits_logs(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_logger_call(node, LOG_EMIT_METHODS):
            return True
    return False


def _is_broad_exception(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name) and handler.type.id in {"Exception", "BaseException"}:
        return True
    if isinstance(handler.type, ast.Tuple):
        return any(isinstance(elt, ast.Name) and elt.id in {"Exception", "BaseException"} for elt in handler.type.elts)
    return False


def _is_noop_stmt(stmt: ast.stmt) -> bool:
    if isinstance(stmt, ast.Pass):
        return True
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis


def _block_can_exit(stmts: list[ast.stmt], *, include_loop_jumps: bool = True) -> bool:
    """Return True if ``stmts`` can exit the enclosing handler without raising."""
    for stmt in stmts:
        if isinstance(stmt, ast.Raise):
            return False
        if isinstance(stmt, ast.Return):
            return True
        if include_loop_jumps and isinstance(stmt, (ast.Break, ast.Continue)):
            return True
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(stmt, ast.If):
            if _block_can_exit(stmt.body, include_loop_jumps=include_loop_jumps) or _block_can_exit(
                stmt.orelse, include_loop_jumps=include_loop_jumps
            ):
                return True
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            if _block_can_exit(stmt.body, include_loop_jumps=include_loop_jumps):
                return True
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
            if _block_can_exit(stmt.body, include_loop_jumps=False) or _block_can_exit(
                stmt.orelse, include_loop_jumps=include_loop_jumps
            ):
                return True
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            if (
                _block_can_exit(stmt.body, include_loop_jumps=include_loop_jumps)
                or _block_can_exit(stmt.orelse, include_loop_jumps=include_loop_jumps)
                or _block_can_exit(stmt.finalbody, include_loop_jumps=include_loop_jumps)
                or any(_block_can_exit(h.body, include_loop_jumps=include_loop_jumps) for h in stmt.handlers)
            ):
                return True
        elif isinstance(stmt, ast.Match):
            if any(_block_can_exit(case.body, include_loop_jumps=include_loop_jumps) for case in stmt.cases):
                return True
    return False


def _always_raises(stmts: list[ast.stmt]) -> bool:
    """Return True only when every execution path through ``stmts`` ends in ``raise``."""
    for stmt in stmts:
        if isinstance(stmt, ast.Raise):
            return True
        if isinstance(stmt, (ast.Return, ast.Break, ast.Continue)):
            return False
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(stmt, ast.If):
            if stmt.orelse and _always_raises(stmt.body) and _always_raises(stmt.orelse):
                return True
            if _block_can_exit(stmt.body) or _block_can_exit(stmt.orelse):
                return False
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            if _always_raises(stmt.body):
                return True
            if _block_can_exit(stmt.body):
                return False
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
            if _block_can_exit(stmt.body, include_loop_jumps=False) or _block_can_exit(stmt.orelse):
                return False
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            if _always_raises(stmt.finalbody):
                return True
            body_raises = _always_raises(stmt.body) or (bool(stmt.orelse) and _always_raises(stmt.orelse))
            handlers_raise = all(_always_raises(h.body) for h in stmt.handlers)
            if body_raises and handlers_raise:
                return True
            if (
                _block_can_exit(stmt.body)
                or _block_can_exit(stmt.orelse)
                or _block_can_exit(stmt.finalbody)
                or any(_block_can_exit(h.body) for h in stmt.handlers)
            ):
                return False
        elif isinstance(stmt, ast.Match):
            if any(_block_can_exit(case.body) for case in stmt.cases):
                return False
    return False


def _walk_handler_body(handler: ast.ExceptHandler) -> list[ast.AST]:
    """Walk AST nodes inside a handler body without descending into nested ExceptHandlers."""
    nodes: list[ast.AST] = []
    stack: list[ast.AST] = list(handler.body)
    while stack:
        current = stack.pop()
        if isinstance(current, ast.ExceptHandler):
            continue
        nodes.append(current)
        stack.extend(ast.iter_child_nodes(current))
    return nodes


def _has_truthy_exc_info(call: ast.Call) -> bool:
    for kw in call.keywords:
        if kw.arg == "exc_info":
            if isinstance(kw.value, ast.Constant) and kw.value.value is False:
                return False
            return True
    return False


def _extract_pragmas(source: str) -> dict[int, set[str]]:
    """Return mapping of 1-based line numbers to valid opt-out pragma rule names.

    A pragma is only accepted when it includes a non-empty reason after ``:`` or ``-``, e.g.:
    ``# logging-guardrail: ignore[broad-except]: delegated to self._fail``
    """
    pragmas: dict[int, set[str]] = {}
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for tok in tokens:
            if tok.type != tokenize.COMMENT:
                continue
            comment_text = tok.string.lstrip("#").strip()
            match = _PRAGMA_RE.search(comment_text)
            if not match:
                continue
            reason = (match.group("reason") or "").strip()
            if not reason:
                continue
            pragmas.setdefault(tok.start[0], set()).add(match.group("rule"))
    except tokenize.TokenError:
        pass
    return pragmas


def _has_pragma_in_range(pragmas: dict[int, set[str]], rule: str, start_line: int, end_line: int) -> bool:
    return any(rule in pragmas.get(line_no, ()) for line_no in range(start_line, end_line + 1))


def _is_discarded_gather_call(call: ast.Call) -> bool:
    func = call.func
    is_gather = (isinstance(func, ast.Attribute) and func.attr == "gather") or (
        isinstance(func, ast.Name) and func.id == "gather"
    )
    if not is_gather:
        return False
    return any(
        kw.arg == "return_exceptions" and isinstance(kw.value, ast.Constant) and kw.value.value is True
        for kw in call.keywords
    )


def _extract_awaited_gather_call(expr: ast.expr) -> ast.Call | None:
    if isinstance(expr, ast.Await) and isinstance(expr.value, ast.Call):
        if _is_discarded_gather_call(expr.value):
            return expr.value
    return None


def check_broad_except_file(path: Path, root: Path = SRC) -> list[Finding]:
    """Check a single Python file for silent, unlogged, or stackless broad exception handlers."""
    rel = path.relative_to(root).as_posix()
    if rel in BROAD_EXCEPT_EXEMPT_RELATIVE:
        return []
    shown = path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else str(path)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    pragmas = _extract_pragmas(source)
    findings: list[Finding] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue

        if not _is_broad_exception(node):
            if node.body and all(_is_noop_stmt(stmt) for stmt in node.body):
                end_line = node.end_lineno or node.lineno
                if _has_pragma_in_range(pragmas, PRAGMA_RULE_SILENT_EXCEPT, node.lineno, end_line):
                    continue
                findings.append(
                    Finding(
                        path=shown,
                        line=node.lineno,
                        message=(
                            "Silent narrow exception handler (pass/...) hides failures; "
                            "log the exception or annotate with "
                            "`# logging-guardrail: ignore[silent-except]: <reason>`"
                        ),
                    )
                )
            continue

        if node.body and all(_is_noop_stmt(stmt) for stmt in node.body):
            findings.append(
                Finding(
                    path=shown,
                    line=node.lineno,
                    message=(
                        "Silent broad exception handler (pass/...) is forbidden; log with exc_info=True or re-raise"
                    ),
                )
            )
            continue

        body_nodes = _walk_handler_body(node)
        if _always_raises(node.body):
            continue

        log_calls = [n for n in body_nodes if isinstance(n, ast.Call) and _is_logger_call(n, LOG_EMIT_METHODS)]
        if not log_calls:
            # Allow opt-out pragma on the ``except`` header line or comment lines before the first body statement.
            header_end = max(node.lineno, (node.body[0].lineno - 1) if node.body else node.lineno)
            if _has_pragma_in_range(pragmas, PRAGMA_RULE_BROAD_EXCEPT, node.lineno, header_end):
                continue
            findings.append(
                Finding(
                    path=shown,
                    line=node.lineno,
                    message=(
                        "Broad exception handler neither logs nor re-raises; "
                        "log with exc_info=True, re-raise, or annotate with "
                        "`# logging-guardrail: ignore[broad-except]: <reason>`"
                    ),
                )
            )
            continue

        has_stack_preserving_call = any(
            (isinstance(c.func, ast.Attribute) and c.func.attr == "exception") or _has_truthy_exc_info(c)
            for c in log_calls
        )
        if has_stack_preserving_call:
            continue

        header_end = max(node.lineno, (node.body[0].lineno - 1) if node.body else node.lineno)
        if _has_pragma_in_range(pragmas, PRAGMA_RULE_BROAD_EXCEPT, node.lineno, header_end):
            continue

        stack_required_calls = [c for c in log_calls if _is_logger_call(c, STACK_REQUIRED_METHODS)]
        for call in stack_required_calls:
            call_end = call.end_lineno or call.lineno
            if _has_pragma_in_range(pragmas, PRAGMA_RULE_BROAD_EXCEPT, call.lineno, call_end):
                continue
            findings.append(
                Finding(
                    path=shown,
                    line=call.lineno,
                    message=(
                        "Broad exception handler logs without stack trace; "
                        "pass exc_info=True, use logger.exception(...), or annotate with "
                        "`# logging-guardrail: ignore[broad-except]: <reason>`"
                    ),
                )
            )

    return findings


def check_discarded_gather_file(path: Path, root: Path = SRC) -> list[Finding]:
    """Check a single Python file for discarded ``await asyncio.gather(..., return_exceptions=True)`` calls."""
    shown = path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else str(path)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    pragmas = _extract_pragmas(source)
    findings: list[Finding] = []

    for node in ast.walk(tree):
        if not isinstance(node, (ast.Expr, ast.Assign)):
            continue
        call: ast.Call | None = None
        if isinstance(node, ast.Expr):
            call = _extract_awaited_gather_call(node.value)
        elif node.targets and all(isinstance(t, ast.Name) and t.id == "_" for t in node.targets):
            call = _extract_awaited_gather_call(node.value)
        if call is None:
            continue

        end_line = node.end_lineno or node.lineno
        if _has_pragma_in_range(pragmas, PRAGMA_RULE_DISCARDED_GATHER, node.lineno, end_line):
            continue

        findings.append(
            Finding(
                path=shown,
                line=node.lineno,
                message=(
                    "Discarded `await asyncio.gather(..., return_exceptions=True)` swallows child exceptions; "
                    "inspect and log returned exceptions or annotate with "
                    "`# logging-guardrail: ignore[discarded-gather]: <reason>`"
                ),
            )
        )

    return findings


def _is_discarded_task_call(
    call: ast.Call,
    *,
    local_wrappers: frozenset[str] = frozenset(),
    method_wrappers: frozenset[str] = frozenset(),
) -> str | None:
    """Return a display label if ``call`` schedules a background task/future via create_task, submit, or a wrapper."""
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr == "create_task":
        return "asyncio.create_task(...)"
    if isinstance(func, ast.Name) and func.id == "create_task":
        return "create_task(...)"
    if isinstance(func, ast.Attribute) and func.attr == "submit":
        return "*.submit(...)"
    if isinstance(func, ast.Name) and func.id in local_wrappers:
        return f"{func.id}(...)"
    if isinstance(func, ast.Attribute) and func.attr in method_wrappers:
        return f"*.{func.attr}(...)"
    return None


def _returns_non_future_annotation(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Return True when a function's explicit return annotation is bool or None (not a Task/Future)."""
    ret = fn.returns
    if ret is None:
        return False
    if isinstance(ret, ast.Constant) and ret.value is None:
        return True
    if isinstance(ret, ast.Name) and ret.id in {"bool", "None"}:
        return True
    return False


def _iter_function_own_nodes(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    """Walk AST nodes directly inside ``fn`` without descending into nested functions or classes."""
    nodes: list[ast.AST] = []
    stack: list[ast.AST] = list(fn.body)
    while stack:
        current = stack.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        nodes.append(current)
        stack.extend(ast.iter_child_nodes(current))
    return nodes


def _collect_local_task_wrappers(tree: ast.AST) -> tuple[frozenset[str], frozenset[str]]:
    """Find local functions and methods in ``tree`` that return an unobserved create_task/submit task or future."""
    fn_entries: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, bool]] = []

    def _visit(node: ast.AST, *, in_class: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                _visit(child, in_class=True)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn_entries.append((child, in_class))
                _visit(child, in_class=False)
            else:
                _visit(child, in_class=in_class)

    _visit(tree, in_class=False)

    local_wrappers: set[str] = set()
    method_wrappers: set[str] = set()
    changed = True
    while changed:
        changed = False
        frozen_local = frozenset(local_wrappers)
        frozen_method = frozenset(method_wrappers)
        for fn, is_method in fn_entries:
            target_set = method_wrappers if is_method else local_wrappers
            if fn.name in target_set or _returns_non_future_annotation(fn):
                continue
            own_nodes = _iter_function_own_nodes(fn)
            task_vars: set[str] = set()
            observed_vars: set[str] = set()
            for n in own_nodes:
                if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                    if (
                        _is_discarded_task_call(n.value, local_wrappers=frozen_local, method_wrappers=frozen_method)
                        is not None
                    ):
                        for tgt in n.targets:
                            if isinstance(tgt, ast.Name):
                                task_vars.add(tgt.id)
                elif isinstance(n, ast.AnnAssign) and isinstance(n.value, ast.Call) and isinstance(n.target, ast.Name):
                    if (
                        _is_discarded_task_call(n.value, local_wrappers=frozen_local, method_wrappers=frozen_method)
                        is not None
                    ):
                        task_vars.add(n.target.id)
                elif (
                    isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "add_done_callback"
                    and isinstance(n.func.value, ast.Name)
                ):
                    observed_vars.add(n.func.value.id)

            returns_unobserved_task = False
            for n in own_nodes:
                if not isinstance(n, ast.Return) or n.value is None:
                    continue
                if isinstance(n.value, ast.Call):
                    if (
                        _is_discarded_task_call(n.value, local_wrappers=frozen_local, method_wrappers=frozen_method)
                        is not None
                    ):
                        returns_unobserved_task = True
                        break
                elif isinstance(n.value, ast.Name) and n.value.id in task_vars and n.value.id not in observed_vars:
                    returns_unobserved_task = True
                    break

            if returns_unobserved_task:
                target_set.add(fn.name)
                changed = True

    return frozenset(local_wrappers), frozenset(method_wrappers)


def _iter_async_finally_blocks(tree: ast.AST) -> list[list[ast.stmt]]:
    """Return ``finalbody`` statement lists for all ``try...finally`` blocks directly inside ``async def`` scopes."""
    blocks: list[list[ast.stmt]] = []

    def _visit(node: ast.AST, *, in_async: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.AsyncFunctionDef):
                _visit(child, in_async=True)
            elif isinstance(child, (ast.FunctionDef, ast.ClassDef)):
                _visit(child, in_async=False)
            else:
                if in_async and isinstance(child, (ast.Try, ast.TryStar)) and child.finalbody:
                    blocks.append(child.finalbody)
                _visit(child, in_async=in_async)

    _visit(tree, in_async=False)
    return blocks


def _awaited_targets_in_stmts(stmts: list[ast.stmt]) -> set[str]:
    """Collect normalized expression strings (names/attributes) referenced inside ``await`` expressions."""
    awaited: set[str] = set()
    for stmt in stmts:
        for node in ast.walk(stmt):
            if not isinstance(node, ast.Await):
                continue
            for sub in ast.walk(node.value):
                if isinstance(sub, (ast.Name, ast.Attribute)):
                    awaited.add(ast.unparse(sub))
    return awaited


def check_discarded_task_file(path: Path, root: Path = SRC) -> list[Finding]:
    """Check a single Python file for discarded task/future calls and unawaited task cancellations."""
    shown = path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else str(path)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    pragmas = _extract_pragmas(source)
    local_wrappers, method_wrappers = _collect_local_task_wrappers(tree)
    findings: list[Finding] = []

    for node in ast.walk(tree):
        if not isinstance(node, (ast.Expr, ast.Assign)):
            continue
        if isinstance(node, ast.Assign) and not (
            node.targets and all(isinstance(t, ast.Name) and t.id == "_" for t in node.targets)
        ):
            continue
        if not isinstance(node.value, ast.Call):
            continue
        label = _is_discarded_task_call(
            node.value,
            local_wrappers=local_wrappers,
            method_wrappers=method_wrappers,
        )
        if label is None:
            continue

        end_line = node.end_lineno or node.lineno
        if _has_pragma_in_range(pragmas, PRAGMA_RULE_DISCARDED_TASK, node.lineno, end_line):
            continue

        findings.append(
            Finding(
                path=shown,
                line=node.lineno,
                message=(
                    f"Discarded `{label}` swallows unhandled background exceptions; "
                    "retain the task/future and attach a done callback or annotate with "
                    "`# logging-guardrail: ignore[discarded-task]: <reason>`"
                ),
            )
        )

    for finalbody in _iter_async_finally_blocks(tree):
        awaited_targets = _awaited_targets_in_stmts(finalbody)
        for stmt in finalbody:
            for inner in ast.walk(stmt):
                if not (
                    isinstance(inner, ast.Call)
                    and isinstance(inner.func, ast.Attribute)
                    and inner.func.attr == "cancel"
                ):
                    continue
                target_src = ast.unparse(inner.func.value)
                if target_src in awaited_targets:
                    continue
                end_line = inner.end_lineno or inner.lineno
                if _has_pragma_in_range(pragmas, PRAGMA_RULE_DISCARDED_TASK, inner.lineno, end_line):
                    continue
                findings.append(
                    Finding(
                        path=shown,
                        line=inner.lineno,
                        message=(
                            f"Cancelled task `{target_src}.cancel()` in `finally` block is not awaited; "
                            "await task completion (handling CancelledError) or annotate with "
                            "`# logging-guardrail: ignore[discarded-task]: <reason>`"
                        ),
                    )
                )

    return findings


def audit_coverage(src: Path = SRC) -> CoverageReport:
    """Compute logging coverage across non-__init__.py runtime modules under ``src``."""
    logged: list[str] = []
    unlogged: list[str] = []
    excluded: list[str] = []

    for path in sorted(src.rglob("*.py")):
        if path.name == "__init__.py":
            continue
        rel = path.relative_to(src).as_posix()
        if is_excluded_non_runtime(rel):
            excluded.append(rel)
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if _module_emits_logs(tree):
            logged.append(rel)
        else:
            unlogged.append(rel)

    total = len(logged) + len(unlogged)
    pct = (len(logged) / total * 100.0) if total > 0 else 100.0
    return CoverageReport(
        total_runtime=total,
        logged_runtime=len(logged),
        coverage_pct=pct,
        unlogged_modules=tuple(unlogged),
        excluded_modules=tuple(excluded),
    )


def run(
    src: Path = SRC,
    *,
    min_coverage_pct: float = MIN_COVERAGE_PCT,
) -> tuple[CoverageReport, list[Finding]]:
    """Run coverage, broad-exception, and discarded-gather checks over ``src``."""
    report = audit_coverage(src)
    findings: list[Finding] = []
    for path in sorted(src.rglob("*.py")):
        if path.name == "__init__.py":
            continue
        findings.extend(check_broad_except_file(path, root=src))
        findings.extend(check_discarded_gather_file(path, root=src))
        findings.extend(check_discarded_task_file(path, root=src))
    if report.coverage_pct < min_coverage_pct:
        findings.append(
            Finding(
                path=src.relative_to(REPO_ROOT).as_posix() if src.is_relative_to(REPO_ROOT) else str(src),
                line=1,
                message=(
                    f"Runtime logging coverage {report.coverage_pct:.1f}% "
                    f"({report.logged_runtime}/{report.total_runtime}) is below {min_coverage_pct:.1f}% threshold"
                ),
            )
        )
    return report, findings


def main() -> int:
    report, findings = run()
    print(
        f"Runtime logging coverage: {report.logged_runtime}/{report.total_runtime} "
        f"({report.coverage_pct:.1f}%, threshold {MIN_COVERAGE_PCT:.1f}%, "
        f"{len(report.excluded_modules)} non-runtime module(s) excluded)."
    )
    if not findings:
        print("OK: logging coverage and broad exception guardrails passed.")
        return 0
    for finding in findings:
        print(finding)
    if report.unlogged_modules and report.coverage_pct < MIN_COVERAGE_PCT:
        print("\nUnlogged runtime modules:")
        for mod in report.unlogged_modules:
            print(f"  - {mod}")
    print(f"\nFound {len(findings)} logging guardrail violation(s).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
