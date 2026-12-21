"""Check package imports in the real, fixed sandbox before paying for a turn.

The file picker sees suggestions based on import syntax and the snapshot's
file names. Only an explicit grant ever adds bytes to a sandbox or a prompt.
The runner returns no repository output and cannot approve a question.
"""

import ast
import re
import sys
from pathlib import PurePosixPath

from app.authoring import preflight
from app.authoring.opencode import RunError
from app.grading import datasette


def module_name(path):
    return path[:-3].replace("/", ".").removesuffix(".__init__")


def _module_paths(name):
    base = name.replace(".", "/")
    return (base + "/__init__.py", base + ".py")


def referenced_modules(path, text):
    """Best-effort hints. Dynamic imports and optional branches need a real run."""
    try:
        tree = ast.parse(text, filename=path)
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        return
    parent = list(PurePosixPath(path).parts[:-1])
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level > len(parent):
                continue
            package = parent[: len(parent) - node.level + 1] if node.level else []
            if node.module:
                package.extend(node.module.split("."))
            if package:
                yield ".".join(package)
            for alias in node.names:
                if alias.name != "*":
                    yield ".".join([*package, alias.name])


def suggestions(files, inventory):
    """Do not read the contents of files outside the grant."""
    available = set(inventory)
    missing = set()
    for path, text in files.items():
        if not preflight.editable(path):
            continue
        for name in referenced_modules(path, text):
            if name.split(".")[0] in sys.stdlib_module_names:
                continue
            candidates = _module_paths(name)
            if not any(p in files for p in candidates):
                missing.update(p for p in candidates if p in available)
    return sorted(missing)


def entries(files):
    roots = set()
    for path in files:
        if not preflight.editable(path):
            continue
        module = module_name(path)
        parts = module.split(".")
        if (
            not all(x.isidentifier() for x in parts)
            or parts[0] in sys.stdlib_module_names
        ):
            continue
        if any(x.startswith("_") for x in parts):
            continue
        if any(
            "/".join(parts[:i]) + "/__init__.py" in files for i in range(1, len(parts))
        ):
            continue
        roots.add(module)
    return sorted(roots)


# This interpreter runs only inside datasette.evaluate's disposable runsc.
# Keep all arbitrary messages, tracebacks and environment data out of the API.
IMPORT_WORKER = r"""
import contextlib, importlib, json, resource, signal, sys
resource.setrlimit(resource.RLIMIT_CPU, (6, 7))
resource.setrlimit(resource.RLIMIT_FSIZE, (1048576, 1048576))
sys.path.append('/workspace')
for line in sys.stdin:
    request = json.loads(line)
    if request['op'] == 'health':
        result = dict(protocol=1, python=list(sys.version_info[:2]))
    else:
        signal.alarm(9)
        result = []
        with contextlib.redirect_stdout(sys.stderr):
            for module in request['modules']:
                try:
                    importlib.import_module(module)
                except ImportError as exc:
                    name = exc.name if type(exc.name) is str else ''
                    result.append(['missing', name[:240]])
                except Exception:
                    result.append(['error', ''])
                else:
                    result.append(['loaded', ''])
        signal.alarm(0)
    print(json.dumps(dict(id=request['id'], value=result)), flush=True)
"""


def check_imports(files, modules, image, url):
    try:
        response = datasette.evaluate(
            [dict(path=p, content=v) for p, v in files.items()],
            {"baseline": files, "writable": []},
            image,
            url,
            runner=lambda connection: connection.call(
                "imports", "probe", modules=modules
            ),
            worker=IMPORT_WORKER,
        )
    except datasette.CandidateFailure:
        raise RunError("RUNTIME") from None
    if (
        not isinstance(response, list)
        or len(response) != len(modules)
        or any(
            not isinstance(row, list)
            or len(row) != 2
            or row[0] not in ("loaded", "missing", "error")
            or not isinstance(row[1], str)
            or len(row[1]) > 240
            for row in response
        )
    ):
        raise RunError("RUNTIME")
    return response


def check(agent):
    from app.authoring import examples, native, prompts

    data = agent.inputs.data
    scope = data.get("scope") or {}
    files = agent.inputs.files
    if (
        data.get("probe_protocol") not in native.PROTOCOLS
        or data["kind"] not in ("auto", "repository_understanding", "code_review")
        or scope.get("preflight", {}).get("level") != "supported"
        or data.get("document")
        or (agent.lease.action == "draft" and not prompts.required_checks(data))
        or (data.get("plan_receipt") or {}).get("exploration")
    ):
        return
    roots = entries(files)
    # A runnable module elsewhere in a large tree may be all that is needed.
    # A failing optional dependency may never be used. Do not guess a target.
    if not roots or len(roots) > 8:
        return
    agent.lease.step("source_check")
    image = examples.sandbox_image(agent)
    agent.inputs.checkpoint["example_image"] = image
    result = check_imports(files, roots, image, agent.cfg.docker_url)
    if any(status == "loaded" for status, _ in result):
        return
    missing = sorted(
        {
            name
            for status, name in result
            if status == "missing"
            and re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*", name)
        }
    )
    hints = suggestions(files, agent.inputs.inventory)
    targets = {p for name in missing for p in _module_paths(name)}
    precise = [p for p in hints if p in targets]
    if missing and (precise or hints):
        agent.lease.save(
            source_issue=dict(files=(precise or hints)[:20], reason="missing")
        )
        raise RunError("SOURCE_INCOMPLETE")
    if agent.lease.action == "draft" and missing:
        agent.lease.save(source_issue=dict(files=[], reason="dependency"))
        raise RunError("SOURCE_INCOMPLETE")
