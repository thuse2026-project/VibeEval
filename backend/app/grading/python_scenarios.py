"""Versioned black-box tests for dependency-free Python repositories.

Only the observation driver and call arguments enter the runsc guest. Private
oracles, weights and caps stay with the caller. The submitted program can
choose its response, never its score. No generated test is executed on host.
"""

import hashlib
import json
import re

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from app.grading import datasette
from app.stage_resources.types import safe_path

PROFILE = "python_calls_v1"
PUBLIC_PATH = "tests/test_public.py"
NAME = r"[A-Za-z][A-Za-z0-9_]{0,63}"
TARGET = rf"^(?:{NAME}(?:\.{NAME})+|\${NAME}\.{NAME}|len|list|tuple|dict|getitem|setitem|delitem|type_name|hashable|same_object|different_object)$"

_PRELUDE = r"""
import importlib
import json
def observe(steps):
    values={}
    result=[]
    def lookup(name):
"""
# Keep the original protocol byte-for-byte for archived phase-0 papers.
_BASIC = r"""        if name in ("len","list"):
            return len if name=="len" else list
"""
_EXTENDED = r"""        if name in ("len","list","tuple"):
            return {"len":len,"list":list,"tuple":tuple}[name]
        if name=="getitem":
            return lambda value,key:value[key]
        if name=="type_name":
            return lambda value:type(value).__name__
        if name=="hashable":
            def check(value):
                try:
                    hash(value)
                except TypeError:
                    return False
                return True
            return check
"""
_BODY = r"""        parent,attr=name.rsplit(".",1)
        obj=values[parent[1:]] if name.startswith("$") else importlib.import_module(parent)
        return getattr(obj,attr)
    def resolve(x):
        if isinstance(x,list):
            return [resolve(v) for v in x]
        if isinstance(x,dict):
            if set(x)=={"$ref"}:
                return values[x["$ref"]]
            if set(x)=={"$symbol"}:
                return lookup(x["$symbol"])
            return {k:resolve(v) for k,v in x.items()}
        return x
"""
_LEGACY_LOOP = r"""    for step in steps:
        try:
            obj=lookup(step["target"])(*resolve(step.get("args",[])),**resolve(step.get("kwargs",{})))
            if step.get("store"):
                values[step["store"]]=obj
            else:
                result.append({"value":json.loads(json.dumps(obj,allow_nan=False))})
        except Exception as e:
            if step.get("store"):
                return {"setup_error":type(e).__name__}
            result.append({"raised":type(e).__name__})
    return {"observations":result}
"""

_MAPPING = r"""        if name=="dict":
            return dict
"""
_ITEMS = r"""        if name=="setitem":
            def assign(obj,key,value):
                obj[key]=value
            return assign
        if name=="delitem":
            def remove(obj,key):
                del obj[key]
            return remove
"""
# A lookup, argument or JSON conversion failure is not an exception thrown
# by the call being tested. Do not let an oracle "expect" a driver error.
_LOOP = r"""    for step in steps:
        try:
            target=lookup(step["target"])
            args=resolve(step.get("args",[]))
            kwargs=resolve(step.get("kwargs",{}))
        except Exception as e:
            return {"setup_error":type(e).__name__}
        try:
            obj=target(*args,**kwargs)
        except Exception as e:
            if step.get("store"):
                return {"setup_error":type(e).__name__}
            result.append({"raised":type(e).__name__})
            continue
        if step.get("store"):
            values[step["store"]]=obj
            continue
        try:
            result.append({"value":json.loads(json.dumps(obj,allow_nan=False))})
        except Exception:
            return {"setup_error":"UnserializableValue"}
    return {"observations":result}
"""
_IDENTITY = r"""        if name=="same_object":
            return lambda left,right:left is right
        if name=="different_object":
            return lambda left,right:left is not right
"""
OBSERVE = _PRELUDE + _IDENTITY + _ITEMS + _MAPPING + _EXTENDED + _BODY + _LOOP
_PREVIOUS = (_PRELUDE + _ITEMS + _MAPPING + _EXTENDED + _BODY + _LOOP,) + tuple(
    _PRELUDE + lookup + _BODY + _LEGACY_LOOP
    for lookup in (_MAPPING + _EXTENDED, _EXTENDED, _BASIC)
)
_PROTOCOL = r"""
import contextlib,sys
sys.path.insert(0,"/workspace")
for line in sys.stdin:
    call=json.loads(line)
    with contextlib.redirect_stdout(sys.stderr):
        if call["op"]=="health":
            value=dict(protocol=1,python=list(sys.version_info[:2]))
        elif call["op"]=="observe":
            value=observe(call["steps"])
        else:
            raise ValueError("unexpected method")
    print(json.dumps({"id":call["id"],"value":value},allow_nan=False),flush=True)
"""


DRIVER = OBSERVE + _PROTOCOL
_DRIVERS = {
    hashlib.sha256((s + _PROTOCOL).encode()).hexdigest(): s + _PROTOCOL
    for s in (OBSERVE, *_PREVIOUS)
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Call(Strict):
    target: str = Field(pattern=TARGET, max_length=220)
    args: list[JsonValue] = Field(default_factory=list, max_length=32)
    kwargs: dict[str, JsonValue] = Field(default_factory=dict, max_length=32)
    store: str | None = Field(None, pattern=rf"^{NAME}$")


def validate_refs(item, names, modules):
    if isinstance(item, list):
        for child in item:
            validate_refs(child, names, modules)
    elif isinstance(item, dict):
        if set(item) == {"$ref"}:
            if not isinstance(item["$ref"], str) or item["$ref"] not in names:
                value = item["$ref"]
                label = (
                    value
                    if isinstance(value, str) and re.fullmatch(NAME, value)
                    else "无效变量名"
                )
                raise ValueError(
                    f"$ref {label} 在本用例未定义。每个用例的变量独立，请用本条较早的 store 保存，或直接传入初始值。"
                )
        elif set(item) == {"$symbol"}:
            check_target(item["$symbol"], names, modules)
        else:
            for child in item.values():
                validate_refs(child, names, modules)


def check_target(target, names, modules):
    if not isinstance(target, str) or not re.fullmatch(TARGET, target):
        raise ValueError("invalid callable")
    if target in (
        "len",
        "list",
        "tuple",
        "dict",
        "getitem",
        "setitem",
        "delitem",
        "type_name",
        "hashable",
        "same_object",
        "different_object",
    ):
        return
    module = target.rsplit(".", 1)[0]
    if module.startswith("$"):
        if module[1:] not in names:
            raise ValueError(f"未定义的对象 {module}，请先在本用例用 store 保存")
    elif module not in modules:
        raise ValueError(
            f"module not in workspace: {module}。只能使用仓库文件对应的模块，不能直接引用标准库或 builtins。"
        )


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


class Scenario(Strict):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")
    name: str = Field(min_length=1, max_length=140)
    steps: list[Call] = Field(min_length=1, max_length=32)
    expected: list[dict[str, JsonValue]] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def contract(self):
        if len([s for s in self.steps if not s.store]) != len(self.expected):
            raise ValueError("one expected result per observation")
        outputs = iter(self.expected)
        for step in self.steps:
            expected = None if step.store else next(outputs)
            if step.target not in ("same_object", "different_object"):
                continue
            if (
                step.kwargs
                or len(step.args) != 2
                or any(
                    not isinstance(arg, dict) or set(arg) != {"$ref"}
                    for arg in step.args
                )
            ):
                raise ValueError("对象身份只能比较两个已保存的引用")
            if expected is not None and type(expected.get("value")) is not bool:
                raise ValueError("对象身份的预期必须为布尔值")
        for value in self.expected:
            if set(value) == {"value"}:
                continue
            if (
                set(value) != {"raised"}
                or not isinstance(value["raised"], str)
                or not re.fullmatch(NAME, value["raised"])
            ):
                raise ValueError("expected a value or named exception")
        if len(encode(self.model_dump())) > 32768:
            raise ValueError("case too large")
        return self

    def check_modules(self, files):
        modules = {
            p[:-3].replace("/", ".").removesuffix(".__init__")
            for p in files
            if p.endswith(".py") and not p.startswith("tests/")
        }
        names = set()
        for position, step in enumerate(self.steps, 1):
            try:
                check_target(step.target, names, modules)
                validate_refs([step.args, step.kwargs], names, modules)
            except ValueError as exc:
                raise ValueError(
                    f"{self.key} 第 {position} 步调用 {step.target}: {exc}"
                ) from None
            if step.store:
                if step.store in names:
                    raise ValueError("duplicate reference")
                names.add(step.store)


class Case(Scenario):
    max: int = Field(ge=1, le=70)
    public: bool
    core: bool = False
    regression: bool = False


class Plan(Strict):
    criteria: list[Case] = Field(min_length=3, max_length=24)
    failure_cap: int | None = Field(None, ge=0, le=99)
    cap_basis: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def weights(self):
        rows = self.criteria
        total = sum(c.max for c in rows)
        if total != 70:
            weights = "+".join(str(c.max) for c in rows)
            raise ValueError(f"测试分值合计 {weights}={total}，需要 70，请调整 max。")
        if len({c.key for c in rows}) != len(rows):
            raise ValueError("测试 key 不能重复")
        if len({encode([s.model_dump() for s in c.steps]) for c in rows}) != len(rows):
            raise ValueError("不同检查必须使用不同 steps，其中有两组完全相同")
        if (
            not any(c.regression for c in rows)
            or not any(c.core and c.public for c in rows)
            or any(c.core and c.regression for c in rows)
            or not any(not c.public and not c.regression for c in rows)
        ):
            raise ValueError(
                "至少一项 public 同时为 core、一项非 public 且非 regression、一项 regression。regression 不能设 core。"
            )
        if self.failure_cap is not None and (
            not self.cap_basis.strip() or not any(c.core for c in rows)
        ):
            raise ValueError("cap requires a basis and trigger")
        return self


def _discovery_module(plan, observer=OBSERVE):
    examples = {
        c.key: ([step.model_dump() for step in c.steps], c.expected)
        for c in plan.criteria
        if c.public
    }
    return (
        '"""Published examples. Hidden results are calculated separately."""\n'
        + observer
        + "\nimport unittest\n"
        + f"EXAMPLES=json.loads({encode(examples)!r})\n"
        + "class Published(unittest.TestCase):\n"
        + "    def test_examples(self):\n"
        + "        for key,(steps,expected) in EXAMPLES.items():\n"
        + "            with self.subTest(case=key):\n"
        + "                self.assertEqual(json.dumps(observe(steps),sort_keys=True),json.dumps({'observations':expected},sort_keys=True))\n"
    )


def public_script(plan, observer=OBSERVE):
    # Direct execution from a candidate terminal must run tests too. Discovery
    # imports this module with a different name and already has the repo on sys.path.
    return _discovery_module(plan, observer) + (
        "\nif __name__ == '__main__':\n"
        "    import os, sys\n"
        "    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
        "    unittest.main()\n"
    )


def driver_for(plan, script, archived):
    if script == public_script(plan):
        return DRIVER
    if archived and not any(
        step.target in ("same_object", "different_object")
        for case in plan.criteria
        for step in case.steps
    ):
        for observer in _PREVIOUS:
            if script in (
                public_script(plan, observer),
                _discovery_module(plan, observer),
            ):
                return observer + _PROTOCOL
    raise ValueError("invalid published workspace")


def build(plan, baseline, writable, image, task_version, *, archived=False):
    driver = driver_for(plan, baseline.get(PUBLIC_PATH), archived)
    if (
        not re.fullmatch("sha256:[a-f0-9]{64}", image)
        or not 1 <= len(baseline) <= 200
        or not all(safe_path(p) and isinstance(v, str) for p, v in baseline.items())
        or not writable
        or len(set(writable)) != len(writable)
        or not set(writable) <= set(baseline)
        or PUBLIC_PATH in writable
    ):
        raise ValueError("invalid published workspace")
    for case in plan.criteria:
        case.check_modules(baseline)
    data = {
        "profile": PROFILE,
        "rule_version": PROFILE,
        "driver_sha256": hashlib.sha256(driver.encode()).hexdigest(),
        "task_version": task_version,
        "images": [image],
        "baseline": baseline,
        "writable": sorted(writable),
        "manual": [],
        **plan.model_dump(mode="json"),
    }
    return {**data, "fingerprint": datasette.rule_fingerprint(data)}


def matches(rule, expected):
    try:
        plan = Plan.model_validate(
            {k: rule[k] for k in ("criteria", "failure_cap", "cap_basis")}
        )
        actual = build(
            plan,
            rule["baseline"],
            rule["writable"],
            rule["images"][0],
            rule["task_version"],
            archived=True,
        )
        return actual == rule and rule[
            "fingerprint"
        ] == expected == datasette.rule_fingerprint(
            {k: v for k, v in rule.items() if k != "fingerprint"}
        )
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return False


def compare(channel, rule, audit=None):
    groups = []
    for case in rule["criteria"]:
        response = channel.call("observe", "case", steps=case["steps"])
        if not isinstance(response, dict) or not (
            (
                set(response) == {"setup_error"}
                and isinstance(response["setup_error"], str)
            )
            or (
                set(response) == {"observations"}
                and isinstance(response["observations"], list)
                and len(response["observations"]) == len(case["expected"])
                and all(
                    isinstance(o, dict)
                    and (
                        set(o) == {"value"}
                        or (set(o) == {"raised"} and isinstance(o["raised"], str))
                    )
                    for o in response["observations"]
                )
            )
        ):
            raise ValueError("invalid observation")
        if audit is not None:
            audit(case["key"], response)
        passed = encode(response) == encode({"observations": case["expected"]})
        groups.append(
            {
                **{k: case[k] for k in ("key", "name", "max", "core")},
                "passed": passed,
                "score": case["max"] if passed else 0,
            }
        )
    return {
        "status": "completed",
        "max": 70,
        "score": sum(g["score"] for g in groups),
        "cap": (
            rule["failure_cap"]
            if any(g["core"] and not g["passed"] for g in groups)
            else None
        ),
        "groups": groups,
        "output": "",
    }


def evaluate(files, rule, image, docker_url, *, audit=None):
    if (
        not matches(rule, rule.get("fingerprint"))
        or rule["images"] != [image]
        or len(files) != len(rule["baseline"])
    ):
        raise ValueError("unbound objective")
    return datasette.evaluate(
        files,
        rule,
        image,
        docker_url,
        runner=lambda channel: compare(channel, rule, audit),
        worker=_DRIVERS[rule["driver_sha256"]],
    )


def controls(plan, results):
    """Gate publication using three lab results from the same evaluator."""
    if len(results) != 3 or any(result["status"] != "completed" for result in results):
        raise ValueError("incomplete trial")
    keys = {c.key for c in plan.criteria}
    for result in results:
        if (
            len(result["groups"]) != len(keys)
            or {g["key"] for g in result["groups"]} != keys
        ):
            raise ValueError("incomplete observations")
        measured = {c.key: c for c in plan.criteria}
        total = 0
        for group in result["groups"]:
            case = measured[group["key"]]
            if (
                type(group.get("passed")) is not bool
                or group["max"] != case.max
                or group["core"] != case.core
                or group["score"] != (case.max if group["passed"] else 0)
            ):
                raise ValueError("inconsistent group result")
            total += group["score"]
        if result.get("score") != total or result.get("max") != 70:
            raise ValueError("inconsistent trial score")
    baseline, partial, reference = (
        {g["key"] for g in r["groups"] if g["passed"]} for r in results
    )
    regressions = {c.key for c in plan.criteria if c.regression}
    core = {c.key for c in plan.criteria if c.core and not c.regression}
    if (
        reference != keys
        or not regressions <= baseline
        or baseline == keys
        or core & baseline
        or not baseline < partial < reference
        or not (keys - partial) - regressions
    ):
        details = []
        for problem, names in (
            ("参考实现未通过", keys - reference),
            ("基线回归失败", regressions - baseline),
            ("基线已通过核心", core & baseline),
            ("部分实现破坏了已有行为", baseline - partial),
        ):
            if names:
                details.append(problem + "、".join(sorted(names)))
        if not partial - baseline:
            details.append("部分实现没有新增通过项")
        if not (keys - partial) - regressions:
            details.append("部分实现已通过全部非回归项")
        raise ValueError(
            "controls do not distinguish the implementations。" + "。".join(details)
        )
