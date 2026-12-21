"""Native text-question probes. Only the isolated worker runs submitted Python.

The static checks bound the probe vocabulary and keep the observations legible.
The security boundary is the disposable runsc container, never Python builtins.
"""

import ast
import re
from typing import Literal

from pydantic import Field, JsonValue, model_serializer, model_validator

from app.grading.python_scenarios import NAME, Call, Scenario, Strict, encode

CURRENT = "python-v3"
PROTOCOLS = ("python-v2", CURRENT)

BUILTINS = "abs all any bool bytes dict enumerate float int isinstance len list max min range reversed round set sorted str sum tuple type zip".split()


HELPERS = {
    "operator": {"setitem", "delitem", "getitem", "contains"},
    "copy": {"copy", "deepcopy"},
    "json": {"loads", "dumps"},
    "pickle": {"loads", "dumps"},
}


def helper_access(node, parents):
    attr = parents.get(node)
    call = parents.get(attr)
    if not (
        isinstance(attr, ast.Attribute)
        and attr.attr in HELPERS[node.id]
        and isinstance(call, ast.Call)
        and call.func is attr
    ):
        raise ValueError("标准库辅助模块只允许直接调用指定函数")
    if node.id == "pickle":
        outer = call if attr.attr == "loads" else parents.get(call)

        def single(c, method):
            return (
                isinstance(c, ast.Call)
                and isinstance(c.func, ast.Attribute)
                and isinstance(c.func.value, ast.Name)
                and c.func.value.id == "pickle"
                and c.func.attr == method
                and len(c.args) == 1
                and not c.keywords
                and not isinstance(c.args[0], ast.Starred)
            )

        if not single(outer, "loads") or not single(outer.args[0], "dumps"):
            raise ValueError("只允许同一表达式 pickle.loads(pickle.dumps(obj))")


def check_callback(node, parents, imports):
    """Permit small, closed transformations passed to the repository, never observations."""
    args = node.args
    names = {arg.arg for arg in args.args}
    reason = (
        f"Python 第 {node.lineno} 行 lambda 只允许把单个参数做简单转换或比较，"
        "作为仓库 API 的回调。不要捕获外部变量、调用自定义函数或返回固定答案"
    )
    if (
        len(args.args) != 1
        or args.defaults
        or args.kwonlyargs
        or args.posonlyargs
        or args.vararg
        or args.kwarg
        or names & (set(BUILTINS) | imports.keys() | {"print", "true", "null", "false"})
        or args.args[0].arg.startswith("_")
    ):
        raise ValueError(reason)
    expression = list(ast.walk(node.body))
    if len(expression) > 64 or not any(
        isinstance(n, ast.Name) and n.id in names for n in expression
    ):
        raise ValueError(reason)
    for n in expression:
        if isinstance(n, ast.Name):
            if n.id not in names and not (
                n.id in {"abs", "bool", "float", "int", "len", "round", "str"}
                and isinstance(parents[n], ast.Call)
                and parents[n].func is n
            ):
                raise ValueError(reason)
        elif isinstance(n, ast.Call):
            if (
                not isinstance(n.func, ast.Name)
                or n.func.id in names
                or n.keywords
                or len(n.args) != 1
            ):
                raise ValueError(reason)
        elif not isinstance(
            n,
            (
                ast.Load,
                ast.Constant,
                ast.Subscript,
                ast.Slice,
                ast.Tuple,
                ast.List,
                ast.Compare,
                ast.cmpop,
                ast.BoolOp,
                ast.boolop,
                ast.UnaryOp,
                ast.unaryop,
                ast.IfExp,
                ast.BinOp,
                ast.Add,
                ast.Sub,
                ast.Mult,
                ast.Div,
                ast.FloorDiv,
                ast.Mod,
            ),
        ):
            raise ValueError(reason)

    def passed_to_api(value):
        parent = parents[value]
        while isinstance(parent, (ast.Dict, ast.Tuple, ast.List, ast.keyword)):
            value, parent = parent, parents[parent]
        if not isinstance(parent, ast.Call) or parent.func is value:
            return False
        root = parent.func
        while isinstance(root, ast.Attribute):
            root = root.value
        return (
            isinstance(root, ast.Name) and root.id in imports and root.id not in HELPERS
        )

    if passed_to_api(node):
        return
    # A named callback may only be passed as an argument, never invoked by the probe.
    stmt = parents[node]
    if (
        isinstance(stmt, ast.Assign)
        and stmt.value is node
        and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name)
        and isinstance(parents[stmt], ast.Module)
    ):
        target = stmt.targets[0]
        refs = [
            n
            for n in parents
            if isinstance(n, ast.Name) and n.id == target.id and n is not target
        ]
        if refs and all(
            isinstance(n.ctx, ast.Load) and n.lineno > stmt.lineno and passed_to_api(n)
            for n in refs
        ):
            return
    raise ValueError(reason)


def parse(code, files=None):
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, OverflowError) as exc:
        raise ValueError(
            f"Python 第 {getattr(exc, 'lineno', '?')} 行语法有误"
        ) from None
    nodes = list(ast.walk(tree))
    if len(nodes) > 650 or not tree.body:
        raise ValueError("请使用简短的 Python 验证程序")
    allowed = {
        p[:-3].replace("/", ".").removesuffix(".__init__")
        for p in files or ()
        if p.endswith(".py") and not p.startswith("tests/")
    }
    imports = {}
    parents = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
    prints = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for alias in stmt.names:
                mod = alias.name if isinstance(stmt, ast.Import) else stmt.module
                if mod in HELPERS:
                    if not isinstance(stmt, ast.Import) or alias.asname:
                        raise ValueError("标准库辅助模块只能直接 import 模块名")
                    imports[mod] = mod
                    continue
                if (
                    not mod
                    or getattr(stmt, "level", 0)
                    or alias.name.startswith(("_", "*"))
                    or (files is not None and mod not in allowed)
                ):
                    raise ValueError("只能绝对导入已选仓库模块")
                name = alias.asname or alias.name.split(".")[0]
                if name in HELPERS:
                    raise ValueError("不可覆盖标准库辅助名称")
                imports[name] = (
                    mod + "." + alias.name
                    if isinstance(stmt, ast.ImportFrom)
                    else mod
                    if alias.asname
                    else name
                )
        elif (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Call)
            and isinstance(stmt.value.func, ast.Name)
            and stmt.value.func.id == "print"
        ):
            if len(stmt.value.args) != 1 or stmt.value.keywords:
                raise ValueError("每项观测单独 print 一个表达式")
            expr = stmt.value.args[0]
            if isinstance(expr, (ast.Constant, ast.BoolOp, ast.IfExp, ast.Starred)):
                raise ValueError("请直接观测仓库结果，不可打印固定值或条件拼接的答案")
            prints.append(stmt)
    if not imports or not prints or tree.body[-1] is not prints[-1]:
        raise ValueError("须导入仓库并以单参数 print 观测结束")
    reserved = set(BUILTINS) | {"print"}
    if any(k in reserved or k.startswith("_") for k in imports):
        raise ValueError("不可覆盖内置名称")
    for n in nodes:
        if isinstance(n, ast.stmt) and not isinstance(
            n,
            (
                ast.Import,
                ast.ImportFrom,
                ast.Assign,
                ast.AugAssign,
                ast.Expr,
                ast.Delete,
                ast.For,
                ast.If,
            ),
        ):
            raise ValueError("只写直接验证语句，预期异常直接在 print 内触发，平台捕获")
        if isinstance(n, (ast.Import, ast.ImportFrom)) and n not in tree.body:
            raise ValueError("导入仅允许位于顶层")
        if isinstance(n, ast.Lambda):
            check_callback(n, parents, imports)
        if isinstance(n, (ast.NamedExpr, ast.Yield, ast.YieldFrom, ast.Await)):
            raise ValueError(
                f"Python 第 {n.lineno} 行不支持 {type(n).__name__}，请拆成直接执行的语句"
            )
        if isinstance(n, ast.Name):
            if n.id in HELPERS:
                if n.id not in imports:
                    raise ValueError("需要显式导入标准库辅助模块")
                helper_access(n, parents)
            if n.id.startswith("_") or (
                not isinstance(n.ctx, ast.Load) and n.id in reserved | imports.keys()
            ):
                raise ValueError("不可访问私有名称或覆盖导入")
            if n.id == "print" and not any(n is s.value.func for s in prints):
                raise ValueError("print 仅作顶层观测")
        if (
            isinstance(n, ast.Attribute)
            and n.attr.startswith("_")
            and not (
                n.attr == "__name__"
                and isinstance(n.value, ast.Call)
                and isinstance(n.value.func, ast.Name)
                and n.value.func.id == "type"
                and isinstance(n.ctx, ast.Load)
            )
        ):
            raise ValueError("不可访问私有属性")
        if isinstance(n, ast.Call):
            if (
                isinstance(n.func, ast.Name)
                and n.func.id not in reserved | imports.keys()
            ):
                raise ValueError(f"不支持调用 {n.func.id}，请直接调用已导入的仓库接口")
            if not isinstance(n.func, (ast.Name, ast.Attribute)):
                raise ValueError("请直接调用仓库接口")
    return tree, imports, prints


def normalize_generated(code, *, protocol=None):
    """Prepare a proposed program before execution. Never edit a sealed case."""
    if protocol:
        from app.authoring import lab

        tree, imports, _ = lab.parse(code, protocol=protocol)
    else:
        tree, imports, _ = parse(code)
    bound = set(imports) | {
        n.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)
    }
    constants = {"true": True, "false": False, "null": None}
    if protocol:
        for item in ast.walk(tree):
            if isinstance(item, ast.arg):
                bound.add(item.arg)
            elif isinstance(item, (ast.ExceptHandler, ast.FunctionDef)):
                bound.add(item.name)
            elif isinstance(item, ast.alias):
                bound.add(item.asname or item.name.split(".")[0])

    class Literals(ast.NodeTransformer):
        def visit_Name(self, node):
            if node.id in constants and node.id not in bound:
                return ast.copy_location(ast.Constant(constants[node.id]), node)
            return node

    if protocol == CURRENT:
        normalize_reports(tree)
    return ast.unparse(Literals().visit(tree))


def normalize_reports(tree):
    """Publish and run the same type-only exception observations.

    A diagnostic like print(str(exc)) is not a stable way to observe failure.
    Never infer which handler will run or supply a literal exception name.
    """
    from app.authoring.probe_observers import exception_sites

    reports = exception_sites(tree)
    if not reports:
        return
    occupied = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    occupied.update(
        n.name
        for n in ast.walk(tree)
        if isinstance(n, (ast.ExceptHandler, ast.FunctionDef))
    )
    occupied.update(
        n.asname or n.name.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.alias)
    )
    for handler in (n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)):
        head = handler.body[0]
        if head.lineno not in reports:
            continue
        if not handler.name:
            name = "capturedError"
            while name in occupied:
                name += "X"
            occupied.add(name)
            handler.name = name
        head.value.args = [
            ast.Attribute(
                value=ast.Call(
                    func=ast.Name(id="type", ctx=ast.Load()),
                    args=[ast.Name(id=handler.name, ctx=ast.Load())],
                    keywords=[],
                ),
                attr="__name__",
                ctx=ast.Load(),
            )
        ]


class PythonProbe(Strict):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    name: str = Field(min_length=1, max_length=140)
    python: str = Field(min_length=1, max_length=6000)
    protocol: Literal["python-v2", "python-v3"] | None = None

    @model_serializer(mode="wrap")
    def archive(self, handler):
        # Adding even a null field would invalidate the immutable v1 digests.
        row = handler(self)
        if self.protocol is None:
            row.pop("protocol", None)
        return row

    def syntax(self, files=None):
        if self.protocol:
            from app.authoring import lab

            return lab.parse(self.python, files, protocol=self.protocol)
        return parse(self.python, files)

    def check_modules(self, files):
        self.syntax(files)

    @property
    def steps(self):
        """Only literal inputs for existing static scope checks, never for execution."""
        tree, imports, _ = self.syntax()
        result = []
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            root, sep, tail = ast.unparse(n.func).partition(".")
            if root not in imports:
                continue
            try:
                args = [ast.literal_eval(v) for v in n.args]
                kwargs = {k.arg: ast.literal_eval(k.value) for k in n.keywords}
                result.append(
                    Call(target=imports[root] + sep + tail, args=args, kwargs=kwargs)
                )
            except (ValueError, TypeError, RecursionError, OverflowError):
                continue
        return result


class PythonCase(PythonProbe):
    expected: list[dict[str, JsonValue]] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def contract(self):
        tree, _, prints = self.syntax()
        dynamic = self.protocol and any(s not in tree.body for s in prints)
        if (not dynamic and len(prints) != len(self.expected)) or len(
            encode(self.model_dump())
        ) > 32768:
            raise ValueError("每次 print 对应一项 expected，程序和预期合计不超过 32 KB")
        for v in self.expected:
            if set(v) != {"value"} and not (
                set(v) == {"raised"}
                and isinstance(v["raised"], str)
                and re.fullmatch(NAME, v["raised"])
            ):
                raise ValueError("预期须为 value 或 raised 对象")
        return self


def scenario(row):
    if isinstance(row, PythonCase) or isinstance(row, dict) and "python" in row:
        return PythonCase.model_validate(row)
    return Scenario.model_validate(row)


def program(raw):
    return raw["python"] if "python" in raw else raw["steps"]


def driver(case):
    if isinstance(case, dict):
        version = case.get("protocol")
    else:
        version = case.protocol
    if version is None:
        return DRIVER
    from app.authoring import lab

    if version == CURRENT:
        return lab.SUPERVISED_DRIVER
    if version != lab.PROTOCOL:
        raise ValueError("未知的 Python 验证协议")
    return lab.DRIVER


def driver_bundle(cases):
    # Stable order in mixed historical and newly revised material.
    versions = {driver(case) for case in cases}
    return (DRIVER if DRIVER in versions else "") + "".join(sorted(versions - {DRIVER}))


def outputs_by_line(code, origins, *, protocol=None):
    """Observation order follows the path that ran, not lexical print order."""
    from app.authoring.probe_observers import exception_sites

    tree = ast.parse(code)
    reports = exception_sites(tree) if protocol == CURRENT else {}
    statements = {
        n.lineno: ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Expr)
    }
    return [
        dict(
            line=o["line"],
            expression=statements[o["line"]],
            **(
                {"protected_operation": ast.unparse(reports[o["line"]])}
                if o["line"] in reports
                else {}
            ),
        )
        for o in origins
    ]


def check_origins(case, row):
    if not case.protocol:
        return
    tree, _, prints = case.syntax()
    visited = {v["step"] for v in row["visits"]}
    sites = {
        node.lineno: i
        for i, stmt in enumerate(tree.body, 1)
        for node in ast.walk(stmt)
        if node in prints
    }
    links = row.get("origins")
    if (
        not isinstance(links, list)
        or not 1 <= len(links) <= 32
        or len(links) != len(row["actual"])
    ):
        raise ValueError("缺少逐项观测来源")
    mandatory = {n.lineno for n in prints if n in tree.body}
    loop_sites = {
        n.lineno
        for loop in ast.walk(tree)
        if case.protocol == CURRENT and isinstance(loop, ast.For)
        for n in ast.walk(loop)
        if n in prints
    }
    previous = 0
    for link in links:
        if (
            not isinstance(link, dict)
            or set(link) != {"line", "steps"}
            or type(link["line"]) is not int
            or link["line"] not in sites
            or (
                link["line"] <= previous
                and not (
                    link["line"] in loop_sites
                    and previous in loop_sites
                    and sites[previous] == sites[link["line"]]
                )
            )
            or not isinstance(link["steps"], list)
            or not link["steps"]
            or not all(
                type(i) is int and i in visited and i <= sites[link["line"]]
                for i in link["steps"]
            )
            or sorted(set(link["steps"])) != link["steps"]
        ):
            raise ValueError("观测与执行轨迹不一致")
        previous = link["line"]
        mandatory.discard(previous)
    if mandatory:
        raise ValueError("遗漏程序的顶层观测")


# Keep the protocol, expected values and reference answers out of the snippet's
# namespace. Import noise and repository prints never count as observations.
DRIVER = (
    "ALLOWED="
    + repr(BUILTINS)
    + "\n"
    + r"""
import ast, builtins, contextlib, json, resource, signal, sys
resource.setrlimit(resource.RLIMIT_CPU,(6,7))
resource.setrlimit(resource.RLIMIT_FSIZE,(1048576,1048576))
sys.path.append('/workspace')
def run(code,paths):
    env={'__builtins__':{k:getattr(builtins,k) for k in ALLOWED+['__import__']}}
    derived=set()
    outputs=[]
    visits=[]
    tree=ast.parse(code)
    for i,s in enumerate(tree.body,1):
        lines={}
        def trace(frame,event,arg):
            path=frame.f_code.co_filename
            if path not in paths or frame.f_code.co_name=='<module>':
                return None
            if event=='line':
                hits=lines.setdefault(paths[path],[])
                if len(hits)<64 and frame.f_lineno not in hits:
                    hits.append(frame.f_lineno)
            return trace
        output=isinstance(s,ast.Expr) and isinstance(s.value,ast.Call) and isinstance(s.value.func,ast.Name) and s.value.func.id=='print'
        importing=isinstance(s,(ast.Import,ast.ImportFrom))
        expr=s.value.args[0] if output else s.value if isinstance(s,ast.Assign) else s
        depends=any(isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load) and n.id in derived for n in ast.walk(expr))
        try:
            if not importing:
                sys.settrace(trace)
            if output:
                value=eval(compile(ast.Expression(expr),'<probe>','eval'),env)
                sys.settrace(None)
            else:
                exec(compile(ast.Module([s],[]),'<probe>','exec'),env)
        except Exception as exc:
            if not output or isinstance(exc,(NameError,SyntaxError,ImportError,MemoryError)):
                return dict(setup_error=type(exc).__name__,line=s.lineno)
            observed={'raised':type(exc).__name__}
        else:
            if output:
                try:
                    observed={'value':json.loads(json.dumps(value,allow_nan=False))}
                except Exception:
                    return dict(setup_error='UnserializableValue',line=s.lineno)
        finally:
            sys.settrace(None)
        if lines:
            visits.append(dict(step=i,lines=lines,arguments={}))
        if output:
            if not (lines or depends):
                return dict(setup_error='UnrelatedOutput',line=s.lineno)
            outputs.append(observed)
        elif not importing:
            for n in ast.walk(s):
                if isinstance(n,ast.Name) and not isinstance(n.ctx,ast.Load):
                    derived.discard(n.id)
                    if isinstance(s,(ast.Assign,ast.AugAssign)) and (depends or lines):
                        derived.add(n.id)
    return dict(observations=outputs,visits=visits)
for line in sys.stdin:
    request=json.loads(line)
    if request['op']=='health':
        result=dict(protocol=1,python=list(sys.version_info[:2]))
    else:
        signal.alarm(9)
        with contextlib.redirect_stdout(sys.stderr):
            result=run(request['python'],request['paths'])
        signal.alarm(0)
    print(json.dumps(dict(id=request['id'],value=result),allow_nan=False),flush=True)
"""
)


def check_visits(case, files, visits):
    tree, _, _ = case.syntax(files)
    if not isinstance(visits, list) or not visits or len(encode(visits)) > 16384:
        raise ValueError("未获得可核对的仓库调用轨迹")
    prev = 0
    for row in visits:
        if (
            not isinstance(row, dict)
            or set(row) != {"step", "lines", "arguments"}
            or type(row["step"]) is not int
            or not prev < row["step"] <= len(tree.body)
            or not isinstance(row["lines"], dict)
            or not row["lines"]
            or row["arguments"] != {}
        ):
            raise ValueError("源码轨迹无效")
        prev = row["step"]
        if case.protocol and isinstance(
            tree.body[prev - 1], (ast.Import, ast.ImportFrom)
        ):
            raise ValueError("导入阶段不能充当仓库调用轨迹")
        for path, nums in row["lines"].items():
            if (
                path not in files
                or not path.endswith(".py")
                or not isinstance(nums, list)
                or not nums
                or not all(
                    type(i) is int and 1 <= i <= len(files[path].splitlines())
                    for i in nums
                )
            ):
                raise ValueError("轨迹超出固定源码")
