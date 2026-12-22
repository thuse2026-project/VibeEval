"""Python v3. Sent as source ONLY to a disposable networkless runsc worker.

No imports from the application, no answer, token, filenames outside the
snapshot, grader state or expected outputs. The host validates the reply.
"""

import ast
import builtins
import contextlib
import datetime
import json
import resource
import signal
import sys


class InvalidObservation(BaseException):
    def __init__(self, label, line):
        self.label, self.line = label, line


def recorded(value, depth=0):
    """Typed deterministic projection. Never stringify arbitrary objects."""
    if depth > 12:
        raise ValueError
    if type(value) in (datetime.date, datetime.datetime, datetime.time):
        return {"$python": type(value).__name__, "iso": value.isoformat()}
    if type(value) is datetime.timedelta:
        return {
            "$python": "timedelta",
            "microseconds": value // datetime.timedelta(microseconds=1),
        }
    if type(value) in (set, frozenset):
        if len(value) > 256:
            raise ValueError
        items = [recorded(x, depth + 1) for x in value]
        return {
            "$python": type(value).__name__,
            "items": sorted(items, key=lambda x: json.dumps(x, sort_keys=True)),
        }
    if isinstance(value, (list, tuple)):
        if len(value) > 1024:
            raise ValueError
        return [recorded(x, depth + 1) for x in value]
    if isinstance(value, dict):
        if (
            len(value) > 1024
            or "$python" in value
            or not all(isinstance(k, str) for k in value)
        ):
            raise ValueError
        return {k: recorded(v, depth + 1) for k, v in value.items()}
    if type(value) in (str, int, float, bool, type(None)):
        return value
    raise TypeError


def mutable_snapshot(value):
    """Bounded fingerprints of plain containers, never repr of user objects."""
    left = 128

    def visit(x, depth):
        nonlocal left
        left -= 1
        if left < 0 or depth > 5:
            raise ValueError
        kind = type(x)
        if kind in (list, tuple, dict, set) and len(x) <= 64:
            if kind is dict:
                return tuple(
                    (visit(k, depth + 1), visit(v, depth + 1)) for k, v in x.items()
                )
            return tuple(visit(v, depth + 1) for v in x)
        if kind in (int, bool, float, type(None)) or kind is str and len(x) <= 512:
            return (kind, x)
        raise ValueError

    if type(value) in (list, dict, set):
        try:
            return visit(value, 0)
        except (ValueError, RecursionError):
            pass
    return None


def run(code, paths, allowed):
    tree = ast.parse(code)
    reports = exception_sites(tree)  # noqa: F821 -- assembled into the worker
    env = {"__builtins__": {k: getattr(builtins, k) for k in [*allowed, "__import__"]}}
    derived = {}
    outputs = []
    origins = []
    visits = []
    sites = {}
    lines = {}
    visited = 0

    def trace(frame, event, arg):
        nonlocal visited
        file = paths.get(frame.f_code.co_filename)
        if not file or frame.f_code.co_name == "<module>":
            return None
        if event == "line":
            hits = lines.setdefault(file, [])
            if len(hits) < 64 and frame.f_lineno not in hits:
                visited += 1
                if visited > 1024:
                    raise InvalidObservation("TraceLimit", statement.lineno)
                hits.append(frame.f_lineno)
        return trace

    def depends(node):
        return {
            derived[n.id]
            for n in ast.walk(node)
            if isinstance(n, ast.Name)
            and isinstance(n.ctx, ast.Load)
            and n.id in derived
        }

    def capture(site, *values, error=None):
        # The print function in a callback goes to stderr. Only observation
        # statements inserted by the driver can produce an output record.
        node = sites[site]
        steps = set()
        protected = reports.get(site)
        if protected is not None:
            caught = sys.exception()
            if not isinstance(caught, Exception) or isinstance(
                caught,
                (NameError, SyntaxError, ImportError, MemoryError, RecursionError),
            ):
                raise InvalidObservation("InvalidException", site)
            error = type(caught).__name__
        for expr in [protected] if protected is not None else node.args:
            refs = depends(expr)
            if lines:
                refs.add(index)
            if not refs:
                raise InvalidObservation("UnrelatedOutput", site)
            steps.update(refs)
        if len(outputs) >= 32:
            raise InvalidObservation("TooManyOutputs", site)
        if error:
            observed = {"raised": error}
        else:
            value = values[0] if len(values) == 1 else list(values)
            try:
                raw = json.dumps(recorded(value), allow_nan=False)
                if len(raw) > 32768:
                    raise ValueError
                observed = {"value": json.loads(raw)}
            except (TypeError, ValueError, OverflowError, RecursionError):
                raise InvalidObservation("UnserializableValue", site) from None
        outputs.append(observed)
        origins.append(dict(line=site, steps=sorted(steps)))

    class Observe(ast.NodeTransformer):
        def visit_Expr(self, node):
            call = node.value
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id == "print"
            ):
                sites[node.lineno] = call
                node.value = ast.Call(
                    func=ast.Name(id="_observe", ctx=ast.Load()),
                    # A handler cannot claim an exception class by printing a
                    # label or stringifying an unrelated object.
                    args=[ast.Constant(node.lineno)]
                    + ([] if node.lineno in reports else call.args),
                    keywords=[],
                )
            return node

    env["_observe"] = capture
    for index, statement in enumerate(tree.body, 1):
        lines = {}
        importing = isinstance(statement, (ast.Import, ast.ImportFrom))
        refs = depends(statement)
        # Track effects from repository callbacks, including append-only
        # event buffers. Do not certify prefilled or subsequently edited data.
        before = {
            k: (id(v), snap)
            for k, v in env.items()
            if not k.startswith("_") and (snap := mutable_snapshot(v)) is not None
        }
        prior = len(outputs)
        Observe().visit(statement)
        direct = isinstance(statement, ast.Expr) and statement.lineno in sites
        compiled = compile(
            ast.fix_missing_locations(ast.Module(body=[statement], type_ignores=[])),
            "<probe>",
            "exec",
        )
        try:
            if not importing:
                sys.settrace(trace)
            exec(compiled, env)
            if not importing and sys.gettrace() is not trace:
                raise InvalidObservation("TraceLost", statement.lineno)
        except Exception as exc:
            sys.settrace(None)
            if (
                not direct
                or len(outputs) != prior
                or isinstance(
                    exc,
                    (NameError, SyntaxError, ImportError, MemoryError, RecursionError),
                )
            ):
                return dict(setup_error=type(exc).__name__, line=statement.lineno)
            capture(statement.lineno, error=type(exc).__name__)
        finally:
            sys.settrace(None)
        if lines:
            visits.append(dict(step=index, lines=lines, arguments={}))
        for name, (identity, old) in before.items():
            v = env.get(name)
            if id(v) == identity and mutable_snapshot(v) != old:
                if lines:
                    derived[name] = index
                else:
                    derived.pop(name, None)
        if isinstance(
            statement,
            (
                ast.Assign,
                ast.AugAssign,
                ast.AnnAssign,
                ast.Delete,
                ast.Try,
                ast.For,
                ast.If,
            ),
        ):
            for n in ast.walk(statement):
                if not isinstance(n, ast.Name) or isinstance(n.ctx, ast.Load):
                    continue
                derived.pop(n.id, None)
                if isinstance(n.ctx, ast.Store) and n.id in env:
                    if lines:
                        derived[n.id] = index
                    elif refs and isinstance(
                        statement, (ast.Assign, ast.AnnAssign, ast.AugAssign)
                    ):
                        derived[n.id] = min(refs)
    if not outputs:
        return dict(setup_error="NoObservations", line=tree.body[-1].lineno)
    return dict(observations=outputs, origins=origins, visits=visits)


def main(allowed):
    resource.setrlimit(resource.RLIMIT_CPU, (6, 7))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1048576, 1048576))
    sys.path.append("/workspace")
    for line in sys.stdin:
        request = json.loads(line)
        if request["op"] == "health":
            result = dict(protocol=1, python=list(sys.version_info[:2]))
        else:
            signal.alarm(9)
            with contextlib.redirect_stdout(sys.stderr):
                try:
                    result = run(request["python"], request["paths"], allowed)
                except InvalidObservation as err:
                    result = dict(setup_error=err.label, line=err.line)
                except (SyntaxError, ValueError, OverflowError, RecursionError) as err:
                    result = dict(
                        setup_error=type(err).__name__,
                        line=getattr(err, "lineno", None) or 1,
                    )
            signal.alarm(0)
        print(
            json.dumps(dict(id=request["id"], value=result), allow_nan=False),
            flush=True,
        )


if __name__ == "__main__":
    main(ALLOWED)  # noqa: F821 -- supplied by the worker
