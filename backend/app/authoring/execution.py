"""Bounded corroboration of actual calls inside the ordinary gVisor sandbox.

The plain oracle is authoritative. A separate run contributes execution
locations and list/dict argument effects only if *all* typed outputs match.
No repr(), locals, source text, values or object IDs cross the boundary.
"""

from app.authoring import sources, verification
from app.authoring.opencode import RunError
from app.grading import datasette
from app.grading import python_scenarios as scenarios

# Exactly the same resolver and invocation protocol as the plain observation.
# The wrapper starts after imports and argument resolution, one trace per call.
_RECORD = r"""
import os,sys
_prefix="/workspace"+os.sep
_history=[]
def _snapshot(value):
    left=128
    def basic(x,depth):
        nonlocal left
        left-=1
        if depth>6 or left<0:return False
        if type(x) is list:
            return len(x)<=64 and all(basic(item,depth+1) for item in x)
        if type(x) is dict:
            return len(x)<=64 and all(type(k) is str and len(k)<=200 and basic(v,depth+1) for k,v in x.items())
        return ((type(x) is str and len(x)<=200)
                or type(x) is int and x.bit_length()<=256
                or type(x) is float or type(x) is bool or x is None)
    if (type(value) is list or type(value) is dict) and basic(value,0):
        try:
            return json.dumps(value,allow_nan=False)
        except (TypeError,ValueError,OverflowError):pass
    return None

def _capture(target,args,kwargs):
    seen=set()
    hits=[]
    remaining=1024
    def visit(frame,event,arg):
        nonlocal remaining
        remaining-=1
        if remaining<0 or len(hits)>=64:
            sys.settrace(None)
            return None
        path=frame.f_code.co_filename
        if not path.startswith(_prefix) or len(path)>260:
            return None
        if event=="line":
            key=(path.removeprefix(_prefix),frame.f_lineno)
            if key not in seen:
                hits.append(key)
                seen.add(key)
        return visit
    initial=[_snapshot(x) for x in args[:8]]
    returned=None
    sys.settrace(visit)
    try:
        returned=target(*args,**kwargs)
        return returned
    finally:
        sys.settrace(None)
        effects=[]
        for index,(before,obj) in enumerate(zip(initial,args),1):
            if before is None:continue
            after=_snapshot(obj)
            if after is not None:
                effects.append([index,before!=after,returned is obj])
        _history.append([hits,effects])
"""

_OBSERVE = scenarios.OBSERVE.replace(
    "def observe(steps):", "def _observed(steps):"
).replace("obj=target(*args,**kwargs)", "obj=_capture(target,args,kwargs)")
DRIVER = (
    _RECORD
    + _OBSERVE
    + r"""
def observe(steps):
    _history.clear()
    return {"plain":_observed(steps),"visits":_history}
"""
    + scenarios.DRIVER.removeprefix(scenarios.OBSERVE)
)


def checked(case, files, report, expected):
    if not isinstance(report, dict) or set(report) != {"plain", "visits"}:
        raise ValueError("缺少执行记录")
    if scenarios.encode(report["plain"]) != scenarios.encode(
        {"observations": expected}
    ):
        raise RunError("UNSTABLE_CHECK")
    visits = report["visits"]
    if not isinstance(visits, list) or len(visits) != len(case.steps):
        raise ValueError("调用与执行记录不一致")
    out = []
    for idx, (step, pair) in enumerate(zip(case.steps, visits, strict=True), 1):
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(s, list) for s in pair)
            or len(pair[0]) > 64
            or len(pair[1]) > 8
        ):
            raise ValueError("超出采集范围")
        paths = {}
        for path, lineno in pair[0]:
            if (
                not isinstance(path, str)
                or path not in files
                or type(lineno) is not int
                or not 1 <= lineno <= len(files[path].splitlines())
            ):
                raise ValueError("无法定位到已授权源码")
            lines = paths.setdefault(path, [])
            if lineno in lines:
                raise ValueError("重复的源码位置")
            lines.append(lineno)
        args = {}
        for i, changed, returned in pair[1]:
            if (
                type(i) is not int
                or not 1 <= i <= min(len(step.args), 8)
                or str(i) in args
                or type(changed) is not bool
                or type(returned) is not bool
            ):
                raise ValueError("无效的参数记录")
            args[str(i)] = dict(changed=changed, returned=returned)
        if paths or args:
            out.append(dict(step=idx, lines=paths, arguments=args))
    if not sources.safe_material(out) or len(scenarios.encode(out)) > 6400:
        return []
    return out


def collect(checks, report, files, image, docker_url, guard):
    witness = {}
    for case, expected, _ in verification.measured(checks, report):
        guard()
        case.check_modules(files)
        steps = [step.model_dump() for step in case.steps]
        raw = datasette.evaluate(
            [dict(path=k, content=v) for k, v in files.items()],
            {"baseline": files, "writable": []},
            image,
            docker_url,
            runner=lambda channel: channel.call("observe", "claim", steps=steps),
            worker=DRIVER,
        )
        try:
            rows = checked(case, files, raw, expected)
        except (ValueError, TypeError, RecursionError, OverflowError):
            # Missing corroboration is not proof of either branch.
            continue
        if rows:
            witness[case.key] = rows
    return witness


GUIDE = (
    "execution 是同输入第二次隔离运行且全部输出与实测相同的辅助证据。"
    "step 从 1 计，包含赋值。lines 只列出该次调用在授权源码内首次到达的行，每文件按首次到达排序；不代表执行次数或所有分支。"
    "arguments 按位置从 1 计，限可追踪的列表、字典；changed 表示调用前后序列化值有变化，returned 表示返回了同一对象。"
    "最终值未变不能证明没有写入。不可据此推断内部对象的复制深度。缺项须查阅源码，不得据缺项否决。"
)
