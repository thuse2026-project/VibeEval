"""Policy for new Python probes. Never import or evaluate the subject on the host.

The boundary is a new runsc instance for each call. This check limits the tool
surface, keeps the program reviewable and separates callbacks from observations.
"""

import ast
import sys
from pathlib import Path

from app.authoring import native, probe_observers

PROTOCOL = "python-v2"
EXCEPTIONS = (
    "Exception ArithmeticError AssertionError AttributeError IndexError KeyError "
    "LookupError OverflowError RuntimeError StopIteration TypeError ValueError ZeroDivisionError"
).split()
BUILTINS = (
    native.BUILTINS
    + EXCEPTIONS
    + (
        "bin callable chr divmod filter format frozenset hex iter map next oct ord pow "
        "print repr slice isinstance"
    ).split()
)
# The public subset can be used via either Python import spelling. In
# particular a verification program has no filesystem or process API.
HELPERS = {
    **native.HELPERS,
    "datetime": set("date datetime time timedelta timezone UTC".split()),
    "functools": {"partial", "reduce"},
    "collections": {"Counter", "defaultdict", "deque", "OrderedDict"},
    "itertools": set(
        "chain combinations groupby islice pairwise permutations product repeat zip_longest".split()
    ),
    "time": {"monotonic", "perf_counter", "time"},
    "math": set(
        "ceil floor fabs factorial fsum gcd inf isclose isfinite isnan log pi prod sqrt trunc".split()
    ),
    "decimal": {"Decimal"},
    "re": set("compile escape findall fullmatch match search split sub".split()),
}
FORBIDDEN = set(
    "eval exec compile open input globals locals vars dir getattr setattr delattr "
    "hasattr breakpoint help exit quit os sys subprocess socket builtins pathlib "
    "shutil ctypes importlib marshal inspect signal resource threading multiprocessing "
    "requests urllib read_text write_text read_bytes write_bytes unlink rmdir "
    "popen system fork spawn connect environ settrace setprofile sleep".split()
)


def _reject(node, message):
    raise ValueError(f"Python 第 {getattr(node, 'lineno', '?')} 行 {message}")


def optional_projection(node):
    """A guarded read may represent missing data, never an alternative answer."""
    if not (
        isinstance(node, ast.IfExp)
        and isinstance(node.test, ast.Name)
        and isinstance(node.orelse, ast.Constant)
        and node.orelse.value is None
    ):
        return False
    value = node.body
    while isinstance(value, (ast.Subscript, ast.Attribute)):
        value = value.value
    return isinstance(value, ast.Name) and value.id == node.test.id


def check_observations(tree, prints, excluded, reports):
    """Reject detached components even when a sibling called the repository.

    Runtime provenance is recorded per statement. A repository visit elsewhere
    in that statement cannot certify a constant, a discarded call or an input
    chosen from a literal tuple. Leave normal projections and comparisons intact.
    """
    recorded = set()
    assignments = {}
    writes = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            writes[n.id] = writes.get(n.id, 0) + 1
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1:
            target = n.targets[0]
            if isinstance(target, ast.Name) and writes[target.id] == 1:
                assignments[target.id] = n.value

    def validate(value):
        if isinstance(value, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
            items = value.values if isinstance(value, ast.Dict) else value.elts
            if items:
                for child in items:
                    validate(child)
                return
        if not any(
            isinstance(n, ast.Name)
            and isinstance(n.ctx, ast.Load)
            and n.id not in excluded
            and not isinstance(assignments.get(n.id), ast.Constant)
            for n in ast.walk(value)
        ):
            _reject(value, "每个输出都需来自仓库结果，不能把固定值和真实调用一起输出")
        for n in ast.walk(value):
            if isinstance(n, ast.Subscript):
                target = n.value
                if isinstance(target, ast.Name):
                    target = assignments.get(target.id)
                if isinstance(target, (ast.Tuple, ast.List, ast.Dict)):
                    items = (
                        target.values if isinstance(target, ast.Dict) else target.elts
                    )
                    if any(isinstance(c, ast.Call) for c in ast.walk(target)) and any(
                        isinstance(c, ast.Constant) for c in items
                    ):
                        _reject(
                            n,
                            "不要从混合常量和调用的容器中选取结果，请直接观测仓库返回值",
                        )

    for statement in prints:
        if statement.lineno in recorded:
            _reject(statement, "每行只允许一个观测点")
        recorded.add(statement.lineno)
        if statement.lineno in reports:
            # The interpreter substitutes the actual exception, never this text.
            continue
        for expr in statement.value.args:
            validate(expr)
            if isinstance(expr, ast.Name) and expr.id in assignments:
                source = assignments[expr.id]
                if isinstance(source, (ast.Subscript, ast.IfExp, ast.BoolOp)):
                    if isinstance(source, ast.BoolOp) or (
                        isinstance(source, ast.IfExp)
                        and not optional_projection(source)
                    ):
                        _reject(source, "输出表达式不能按条件替换真实结果")
                    validate(source)


def parse(code, files=None, *, protocol=PROTOCOL):
    supervised = protocol == native.CURRENT
    builtins = SUPERVISED_BUILTINS if supervised else BUILTINS
    forbidden = FORBIDDEN - {"hasattr"} if supervised else FORBIDDEN
    try:
        if not isinstance(code, str) or not 0 < len(code) <= 6000:
            raise ValueError
        tree = ast.parse(code)
        nodes = list(ast.walk(tree))
    except (SyntaxError, ValueError, RecursionError, OverflowError) as exc:
        raise ValueError(
            f"Python 第 {getattr(exc, 'lineno', '?')} 行语法有误或超过 6000 字"
        ) from None
    if not tree.body or len(nodes) > 900:
        raise ValueError("请缩短独立验证程序")
    modules = {
        p[:-3].replace("/", ".").removesuffix(".__init__")
        for p in files or ()
        if p.endswith(".py") and not p.startswith("tests/")
    }
    parents = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
    imports = {}
    helpers = {}
    funcs = set()
    for node in nodes:
        if isinstance(node, ast.FunctionDef):
            if (
                node.decorator_list
                or node.type_params
                or node.name in funcs
                or node.name.startswith("_")
            ):
                _reject(node, "请用无装饰器的普通函数，函数名不得重复或使用私有名称")
            funcs.add(node.name)
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if node not in tree.body or getattr(node, "level", 0):
            _reject(node, "只能在文件开头绝对导入已选模块")
        for alias in node.names:
            mod = node.module if isinstance(node, ast.ImportFrom) else alias.name
            name = alias.asname or alias.name.split(".")[0]
            if (
                not mod
                or name in imports
                or name in helpers
                or name in builtins
                or alias.name.startswith("*")
                or isinstance(node, ast.ImportFrom)
                and alias.name.startswith("_")
                or name.startswith("_")
                or any(
                    x.startswith("__" if supervised else "_") for x in mod.split(".")
                )
            ):
                _reject(node, "不能重复导入、覆盖内置名或导入私有名称")
            if mod in HELPERS:
                if mod == "pickle" and (
                    isinstance(node, ast.ImportFrom) or alias.asname
                ):
                    _reject(node, "pickle 仅支持直接导入并原样往返")
                member = alias.name if isinstance(node, ast.ImportFrom) else None
                if member and member not in HELPERS[mod]:
                    _reject(node, "标准库接口不在允许范围内")
                helpers[name] = (mod, member)
            else:
                if (files is not None and mod not in modules) or mod.split(".")[
                    0
                ] in sys.stdlib_module_names:
                    _reject(
                        node, "只能导入授权的仓库模块和允许的标准库，禁止 " + mod[:80]
                    )
                imports[name] = (
                    mod + "." + alias.name
                    if isinstance(node, ast.ImportFrom)
                    else mod
                    if alias.asname
                    else name
                )
    if not imports:
        raise ValueError("需要导入已选源码并调用其公开 API")
    reserved = set(builtins) | imports.keys() | helpers.keys()
    if funcs & (reserved | forbidden):
        raise ValueError("函数名不可覆盖内置、导入或保留名称")
    prints = []
    reports = probe_observers.exception_sites(tree) if supervised else {}
    for node in nodes:
        parent = parents.get(node)
        if isinstance(node, ast.stmt) and not isinstance(
            node,
            (
                ast.Assign,
                ast.AugAssign,
                ast.AnnAssign,
                ast.Expr,
                ast.Delete,
                ast.For,
                ast.If,
                ast.Import,
                ast.ImportFrom,
                ast.FunctionDef,
                ast.Return,
                ast.Raise,
                ast.Pass,
                ast.Try,
                ast.Break,
                ast.Continue,
            ),
        ):
            _reject(
                node, "不支持该语句，请使用普通函数、顺序调用、条件、循环和异常处理"
            )
        if isinstance(node, (ast.Yield, ast.YieldFrom, ast.Await, ast.NamedExpr)):
            _reject(node, "请拆成普通调用和赋值")
        if isinstance(node, (ast.arg, ast.ExceptHandler)):
            key = node.arg if isinstance(node, ast.arg) else node.name
            if key and (key.startswith("_") or key in reserved | funcs | forbidden):
                _reject(node, "参数或异常名不能覆盖导入、内置或保留名称")
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            _reject(node, "明确捕获普通异常类型，不要使用裸 except")
        if isinstance(node, ast.Name):
            name = node.id
            if name.startswith("_") and name != "_" or name in forbidden:
                _reject(node, "禁止私有名称、文件、系统和动态调用")
            if name == "hasattr" and not (
                isinstance(parent, ast.Call)
                and parent.func is node
                and len(parent.args) == 2
                and not parent.keywords
                and isinstance(parent.args[1], ast.Constant)
                and isinstance(parent.args[1].value, str)
                and parent.args[1].value.isidentifier()
                and not parent.args[1].value.startswith("_")
                and parent.args[1].value not in FORBIDDEN
            ):
                _reject(node, "hasattr 只允许检查明确写出的公开属性名")
            if not isinstance(node.ctx, ast.Load) and name in reserved | funcs:
                _reject(node, "不可覆盖导入、函数或内置名称")
            if name in helpers:
                mod, member = helpers[name]
                if mod == "pickle":
                    native.helper_access(node, parents)
                elif not member and not (
                    isinstance(parent, ast.Attribute)
                    and parent.attr in HELPERS[mod]
                    and isinstance(parent.ctx, ast.Load)
                ):
                    _reject(node, f"{mod} 仅支持 " + ", ".join(sorted(HELPERS[mod])))
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") and not (
                node.attr == "__name__"
                and isinstance(node.ctx, ast.Load)
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "type"
            ):
                _reject(node, "禁止私有属性，类型名用 type(x).__name__")
            if node.attr in FORBIDDEN and not (
                node.attr == "compile"
                and isinstance(node.value, ast.Name)
                and helpers.get(node.value.id) == ("re", None)
            ):
                _reject(node, "禁止系统与文件操作")
            if (
                not isinstance(node.ctx, ast.Load)
                and isinstance(node.value, ast.Name)
                and node.value.id in reserved
            ):
                _reject(node, "不可修改导入的模块或内置对象")
        if isinstance(node, ast.Call):
            # A public factory may return a callable (including a decorator).
            # Its inner target and every argument are checked separately.
            if not isinstance(node.func, (ast.Name, ast.Attribute, ast.Call)):
                _reject(node, "先保存对象，再调用公开接口")
            if isinstance(node.func, ast.Name):
                if node.func.id == "type" and (len(node.args) != 1 or node.keywords):
                    _reject(node, "仅支持 type(x)")
                if node.func.id == "print":
                    if (
                        not isinstance(parent, ast.Expr)
                        or not node.args
                        or node.keywords
                    ):
                        _reject(
                            node, "不要嵌套 print 或指定输出目标，每项只用一次 print"
                        )
                    ancestor = parent
                    while ancestor in parents:
                        ancestor = parents[ancestor]
                        if isinstance(ancestor, (ast.FunctionDef, ast.Lambda)) or (
                            not supervised and isinstance(ancestor, ast.For)
                        ):
                            _reject(node, "请在主程序中 print 观测，回调内只更新数据")
                    if parent.lineno not in reports and any(
                        isinstance(
                            x,
                            (
                                ast.Constant,
                                ast.Starred,
                                ast.BoolOp,
                                ast.IfExp,
                                ast.Lambda,
                            ),
                        )
                        and not optional_projection(x)
                        for x in node.args
                    ):
                        _reject(
                            node, "仅打印真实结果，不附加标签、常量、条件选择或固定预期"
                        )
                    prints.append(parent)
    if not 1 <= len(prints) <= 32:
        raise ValueError("需用 1 到 32 个 print 记录仓库的真实结果")
    check_observations(tree, prints, set(builtins) | helpers.keys(), reports)
    return tree, imports, sorted(prints, key=lambda n: n.lineno)


DRIVER = (
    "ALLOWED = "
    + repr(BUILTINS)
    + "\n"
    + Path(__file__)
    .with_name("probe_runtime.py")
    .read_text(encoding="utf-8")
    .replace("\r\n", "\n")
)

# Frozen v2 bytes above remain part of historical approval digests.
SUPERVISED_BUILTINS = [*BUILTINS, "hasattr", "ascii", "format"]
SUPERVISED_DRIVER = (
    "ALLOWED = "
    + repr(SUPERVISED_BUILTINS)
    + "\n"
    + Path(__file__).with_name("probe_observers.py").read_text(encoding="utf-8")
    + "\n"
    + Path(__file__).with_name("probe_runtime3.py").read_text(encoding="utf-8")
).replace("\r\n", "\n")
