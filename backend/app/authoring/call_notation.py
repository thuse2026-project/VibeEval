"""Lower a tiny, declarative call notation to the existing Python scenario protocol.

Only parse a single bounded statement. No imports, execution, eval, global
lookups, object introspection or user-defined code run in the worker. The
result still has to pass Scenario validation and the selected module policy.
"""

import ast
import math
import re
from itertools import count

from app.authoring import sources
from app.grading.python_scenarios import NAME, encode


def value(node, *, references=True, read=None):
    if isinstance(node, ast.Constant):
        item = node.value
        if (
            item is None
            or type(item) in (str, int, bool)
            or (type(item) is float and math.isfinite(item))
        ):
            if isinstance(item, str):
                item.encode("utf-8")
            return item
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
    ):
        number = value(node.operand)
        if type(number) in (int, float):
            return -number
    if isinstance(node, ast.List):
        return [value(v, references=references, read=read) for v in node.elts]
    if isinstance(node, ast.Dict):
        out = {}
        for k, v in zip(node.keys, node.values, strict=True):
            key = value(k, references=False)
            if not isinstance(key, str) or key in out or key in ("$ref", "$symbol"):
                raise ValueError("字典键应为不重复的普通字符串")
            out[key] = value(v, references=references, read=read)
        return out
    if references and read is not None and isinstance(node, ast.Subscript):
        return read(node)
    if references and isinstance(node, ast.Name) and re.fullmatch(NAME, node.id):
        return {"$ref": node.id}
    if references and isinstance(node, ast.Attribute):
        return {"$symbol": path(node)}
    raise ValueError("只能传入普通字面值、已保存的变量或仓库符号，嵌套调用请先另行赋值")


def path(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name) or not all(
        re.fullmatch(NAME, v) for v in [node.id, *parts]
    ):
        raise ValueError("需要模块函数、构造器或实例的公开方法")
    return ".".join([node.id, *reversed(parts)])


def call(node, names, argument=value):
    if isinstance(node, ast.Name) and node.id not in names:
        saved = "、".join(sorted(names)) or "无"
        raise ValueError(
            f"变量 {node.id} 未赋值，当前用例已保存的变量为 {saved}。"
            "首次赋值用单个 =，调用或已保存的变量与字面预期对照才用 =="
        )
    if isinstance(node, ast.Name) and node.id in names:
        # Read the saved object without coercing its type or invoking methods.
        # The existing driver can do this as a lookup in a one-element list.
        return dict(target="getitem", args=[[value(node)], 0])
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        return dict(target="getitem", args=[value(node.value), value(node.slice)])
    if isinstance(node, (ast.Dict, ast.List)):
        return dict(
            target="dict" if isinstance(node, ast.Dict) else "list",
            args=[argument(node)],
        )
    if not isinstance(node, ast.Call):
        raise ValueError(
            "必须是一个调用、容器初始值或单层下标。读取整个容器请用 dict(x) 或 list(x)"
        )
    target = path(node.func)
    if target.partition(".")[0] in names:
        if target.count(".") != 1:
            raise ValueError("只支持已保存实例的单层公开方法")
        target = "$" + target
    args = [argument(arg) for arg in node.args]
    kwargs = {}
    for kw in node.keywords:
        if not kw.arg or kw.arg in kwargs or not re.fullmatch(NAME, kw.arg):
            raise ValueError("仅接受不重复的具名参数")
        kwargs[kw.arg] = argument(kw.value)
    return dict(target=target, args=args, kwargs=kwargs)


def lower_lookup(node, names, prefix, reserved):
    """Split nested argument calls and reads into bounded scenario steps."""

    def argument(arg):
        if not isinstance(arg, (ast.Call, ast.Subscript)):
            return value(arg, read=argument)
        # Only inline simple, single-input transformations. Keep setup,
        # multi-argument calls and side effects as explicit statements.
        if isinstance(arg, ast.Call) and (len(arg.args) != 1 or arg.keywords):
            raise ValueError("内层调用需有一个明确的输入，其他调用请先单独赋值")
        inner = lower_lookup(arg, names, prefix, reserved)
        name = next(reserved)
        prefix.append(dict(**inner, store=name))
        return {"$ref": name}

    if isinstance(node, ast.Compare):
        # Identity is a boolean observation in the guest. The two operands
        # must be saved references, never author-supplied code or addresses.
        if len(node.ops) != 1 or not isinstance(node.ops[0], (ast.Is, ast.IsNot)):
            raise ValueError(
                "对象身份请用单个 a is b 或 a is not b，布尔预期只填在 expect 中，不能连写比较"
            )
        pair = [node.left, node.comparators[0]]
        if any(
            not (isinstance(item, ast.Name) and item.id in names)
            and not isinstance(item, ast.Subscript)
            for item in pair
        ):
            raise ValueError(
                "身份比较两边只能是已保存的变量或其下标，请先单独保存调用结果"
            )
        return dict(
            target=(
                "same_object" if isinstance(node.ops[0], ast.Is) else "different_object"
            ),
            args=[argument(item) for item in pair],
        )
    if not isinstance(node, ast.Subscript):
        return call(node, names, argument)
    indexes = []
    while isinstance(node, ast.Subscript):
        indexes.append(value(node.slice))
        node = node.value
    if not isinstance(node, ast.Name) or node.id not in names:
        raise ValueError("下标只能读取已保存的对象，不能嵌套调用")
    current = value(node)
    if len(indexes) > 32:
        raise ValueError("下标层数超过 32 步，请简化操作")
    while len(indexes) > 1:
        # Keep intermediate references internal. Never shadow an identifier
        # supplied by the author, including one used later in the scenario.
        name = next(reserved)
        prefix.append(dict(target="getitem", args=[current, indexes.pop()], store=name))
        current = {"$ref": name}
    return dict(target="getitem", args=[current, indexes.pop()])


def statement(line, names, prefix, reserved, literals, last):
    if isinstance(line, list):
        # Separate the observed expression and JSON prediction. Neither part
        # can refer to the other. Use the exact same restricted AST checks.
        if (
            len(line) != 2
            or not isinstance(line[0], str)
            or len(line[0]) > 1600
            or not sources.safe_material(line)
        ):
            raise ValueError(
                "观测写成两项数组，第一项是调用表达式，第二项是预期 JSON 值"
            )
        expression, expected = line
        try:
            ast.parse(expression.strip(), mode="eval")
        except (SyntaxError, RecursionError, OverflowError):
            raise ValueError("只写调用或已定义的变量。不要在数组中赋值") from None
        # Keep the observation separate from its prediction, including
        # comparisons. 'a is b == True' is a chained comparison in Python.
        line = "(" + expression.strip() + ") == " + repr(expected)
    if (
        not isinstance(line, str)
        or not 1 <= len(line) <= 1600
        or "\n" in line
        or "\r" in line
    ):
        raise ValueError("每条操作必须是单行短字符串")
    line = line.strip()
    try:
        tree = ast.parse(line, mode="exec")
    except (SyntaxError, RecursionError, OverflowError):
        raise ValueError("请检查括号、引号及参数写法") from None
    if len(tree.body) != 1 or sum(1 for _ in ast.walk(tree)) > 256:
        raise ValueError("请将复杂操作拆成多个简短单行步骤")
    stmt = tree.body[0]
    if stmt.end_col_offset != len(line.encode("utf8")):
        raise ValueError("不要写注释或额外字符")
    if (
        isinstance(stmt, ast.Assign)
        and len(stmt.targets) == 1
        and isinstance(stmt.targets[0], ast.Name)
    ):
        name = stmt.targets[0].id
        if name in names or not re.fullmatch(NAME, name):
            raise ValueError("变量名需唯一且为英文标识符")
        if isinstance(stmt.value, (ast.Constant, ast.UnaryOp)):
            # Bind an immutable literal without adding code to the driver.
            literal = value(stmt.value, references=False)
            literals[name] = literal
            step = dict(target="getitem", args=[[literal], 0])
        else:
            step = lower_lookup(stmt.value, names, prefix, reserved)
        names.add(name)
        return dict(**step, store=name)
    if not isinstance(stmt, ast.Expr) and not (
        isinstance(stmt, ast.Assert) and stmt.msg is None
    ):
        raise ValueError("仅允许赋值、调用结果与预期对照或预期异常")
    expr = stmt.test if isinstance(stmt, ast.Assert) else stmt.value
    if (
        isinstance(expr, ast.Compare)
        and len(expr.ops) == 1
        and isinstance(expr.ops[0], ast.Eq)
    ):
        expected = expr.comparators[0]
        if isinstance(expected, ast.Name):
            if expected.id not in literals:
                raise ValueError(
                    "右侧必须是确定的字面预期，不能用运行结果作为它自己的答案。"
                    "去掉变量相互比较，分别观测两个变量的具体返回值"
                )
            planned = literals[expected.id]
        else:
            planned = value(expected, references=False)
        if (
            isinstance(expr.left, ast.Name)
            and last
            and last.get("target") == "getitem"
            and last.get("args") == [[{"$ref": expr.left.id}], 0]
            and "expect" in last
            and encode(last["expect"]) != encode({"value": planned})
        ):
            raise ValueError(
                "与上一条重复读取同一变量。只写一次该变量与唯一预期值的对照；"
                "需要比较原值和返回值时，请分别观测不同变量，不能让同一个结果同时等于两个值"
            )
        return dict(
            **lower_lookup(expr.left, names, prefix, reserved),
            expect=dict(value=planned),
        )
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "raises"
        and not expr.keywords
        and len(expr.args) == 2
        and isinstance(expr.args[0], ast.Name)
    ):
        return dict(**call(expr.args[1], names), expect=dict(raised=expr.args[0].id))
    raise ValueError("观测请写 调用 == 预期值，或 raises(异常类名, 调用)")


def operation(item):
    """Lower an explicit operation through the same restricted AST as legacy lines."""
    if not isinstance(item, dict):
        return item
    expr = item.get("call")
    if not isinstance(expr, str) or not expr.strip() or len(expr) > 1600:
        raise ValueError("call 只能填写一个短表达式")
    if set(item) == {"call", "expect"}:
        return [expr, item["expect"]]
    for field in ("let", "raises"):
        if set(item) == {"call", field}:
            symbol = item[field]
            if not isinstance(symbol, str) or not re.fullmatch(NAME, symbol):
                raise ValueError(field + " 需要单个英文标识符")
            if field == "let":
                return f"{symbol} = {expr}"
            return f"raises({symbol}, {expr})"
    raise ValueError("call 必须配一个 let、expect 或 raises")


def lower(lines):
    if not isinstance(lines, list) or not 1 <= len(lines) <= 32:
        raise ValueError("lines 应为 1 至 32 条简短操作")
    steps = []
    names = set()
    literals = {}
    normalized = []
    for i, entry in enumerate(lines, 1):
        try:
            normalized.append(operation(entry))
        except ValueError as exc:
            raise ValueError(f"第 {i} 条操作的{exc}") from None
    lines = normalized
    expressions = [s[0] if isinstance(s, list) and s else s for s in lines]
    raw = " ".join(s for s in expressions if isinstance(s, str) and len(s) <= 1600)
    identifiers = set(re.findall(NAME, raw))
    reserved = (f"path{i}" for i in count() if f"path{i}" not in identifiers)
    for index, line in enumerate(lines, 1):
        try:
            prefix = []
            step = statement(
                line, names, prefix, reserved, literals, steps[-1] if steps else None
            )
            if not sources.safe_material([*prefix, step]):
                raise ValueError("请移除凭据或无效字符")
            if len(steps) + len(prefix) >= 32:
                raise ValueError("展开调用或下标后超过 32 步，请简化操作")
            steps.extend(prefix)
            steps.append(step)
        except (ValueError, TypeError, RecursionError, OverflowError) as exc:
            note = (
                str(exc)
                if type(exc) is ValueError and sources.visible_text(str(exc))
                else "格式无效"
            )
            raise ValueError(f"第 {index} 条操作{note}") from None
    return steps
