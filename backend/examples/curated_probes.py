"""Compile only checked-in unittest fixtures. The host keeps assertion order,
operators and literals. The guest receives individual calls and setup only.
"""

import ast
import hashlib

from app.grading.curated_worker import freeze


class Observations:
    def __init__(self, setup):
        self.calls = []
        self.checks = []
        self.constants = {}
        self.setup = [setup]

    def read(self, expression):
        setup = "\n".join(self.setup)
        self.setup.clear()
        compile(setup, "<setup>", "exec")
        compile(expression, "<observation>", "eval")
        if "self.assert" in setup or "self.assert" in expression:
            raise ValueError("untranslated assertion")
        self.calls.append({"setup": setup, "expression": expression})
        return len(self.calls) - 1

    def check(self, op, expression, expected=None, other=None):
        index = self.read(expression)
        self.checks.append(
            dict(
                op=op,
                index=index,
                expected=freeze(expected),
                other=self.read(other) if other is not None else None,
            )
        )

    def loop(self, node):
        if not isinstance(node.iter, (ast.Tuple, ast.List)) or node.orelse:
            raise ValueError("unsupported test loop")
        if ast.unparse(node.target) == "(titles, end)":
            if (
                len(node.body) != 2
                or ast.unparse(node.body[1])
                != "self.assertEqual((got, cursor), (titles, end))"
            ):
                raise ValueError("unexpected pagination check")
            for page in ast.literal_eval(node.iter):
                self.setup.append(ast.unparse(node.body[0]))
                self.check("assertEqual", "(got, cursor)", page)
            return
        name = f"_loop_{node.lineno}"
        self.setup.append(f"{name} = {ast.unparse(node.iter)}")
        for i in range(len(node.iter.elts)):
            self.setup.append(f"{ast.unparse(node.target)} = {name}[{i}]")
            self.statements(node.body)

    def exception(self, node):
        contexts = [ast.unparse(item.context_expr) for item in node.items]
        if (
            not all(c.startswith("self.subTest(") for c in contexts[:-1])
            or len(node.body) != 1
            or not isinstance(node.body[0], ast.Expr)
        ):
            raise ValueError("unexpected context")
        exceptions = {
            "self.assertRaises(ValueError)": "ValueError",
            "self.assertRaises(KeyError)": "KeyError",
        }
        self.check(
            "assertRaises", ast.unparse(node.body[0].value), exceptions[contexts[-1]]
        )

    def assertion(self, call):
        name = call.func.attr
        first, *rest = call.args
        value = ast.unparse(first)
        if call.keywords or len(rest) > 1:
            raise ValueError("unsupported assertion")
        if name in ("assertTrue", "assertFalse"):
            self.check(name, f"bool({value})")
        elif name == "assertIsNone":
            self.check(name, value)
        elif name == "assertIsInstance" and ast.unparse(rest[0]) == "list":
            self.check("assertTrue", f"isinstance({value}, list)")
        elif name == "assertIsNot":
            self.check(name, f"id({value})", other=f"id({ast.unparse(rest[0])})")
        elif name in ("assertIs", "assertEqual", "assertNotEqual"):
            other = ast.unparse(rest[0])
            try:
                expected = (
                    self.constants[other]
                    if other in self.constants
                    else ast.literal_eval(rest[0])
                )
            except ValueError:
                self.check(name, value, other=other)
            else:
                self.check(name, value, expected)
        else:
            raise ValueError(f"unsupported assertion: {name}")

    def statements(self, nodes):
        for node in nodes:
            if isinstance(node, ast.For):
                self.loop(node)
            elif isinstance(node, ast.With):
                self.exception(node)
            elif (
                isinstance(node, ast.Assign)
                and ast.unparse(node.targets[0]) == "expected"
            ):
                self.constants["expected"] = ast.literal_eval(node.value)
            elif (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Call)
                and ast.unparse(node.value.func).startswith("self.assert")
            ):
                self.assertion(node.value)
            elif isinstance(node, (ast.Assign, ast.AugAssign, ast.Expr)):
                self.setup.append(ast.unparse(node))
            else:
                raise ValueError(f"unsupported test statement {type(node).__name__}")


def probe(source, suite, method):
    module = ast.parse(source)
    body = []
    selected = []
    for node in module.body:
        if isinstance(node, (ast.ImportFrom, ast.FunctionDef)):
            body.append(node)
        if isinstance(node, ast.ClassDef) and (not suite or node.name == suite):
            if any(
                f.name == method for f in node.body if isinstance(f, ast.FunctionDef)
            ):
                selected.append(node)
    (case,) = selected
    (test,) = [
        f for f in case.body if isinstance(f, ast.FunctionDef) and f.name == method
    ]
    case.bases = []
    case.body = [
        f
        for f in case.body
        if isinstance(f, ast.FunctionDef) and not f.name.startswith("test_")
    ] or [ast.Pass()]
    body.append(case)
    body.append(ast.parse(f"self = {case.name}()").body[0])
    if any(isinstance(f, ast.FunctionDef) and f.name == "setUp" for f in case.body):
        body.append(ast.parse("self.setUp()").body[0])
    steps = Observations(ast.unparse(ast.Module(body=body, type_ignores=[])))
    steps.statements(test.body)
    if not steps.checks or steps.setup:
        raise ValueError("incomplete probe")
    return {"method": method, "calls": steps.calls, "checks": steps.checks}


def criteria(inputs, public, private):
    for source, checksum in (
        (public, inputs.public_sha256),
        (private, inputs.private_sha256),
    ):
        if hashlib.sha256(source.encode()).hexdigest() != checksum:
            raise ValueError("objective sources changed")
    return [
        {
            "key": group.key,
            "name": group.name,
            "max": group.points,
            "public": group.public,
            "probes": [
                probe(
                    public if group.public else private,
                    None if group.public else inputs.private_suite,
                    method,
                )
                for method in group.methods
            ],
        }
        for group in inputs.groups
    ]
