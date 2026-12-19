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

def _containers(args,values,returned,labels,keys):
    # Keep objects alive only during this call so that an allocator cannot
    # recycle a label. Traverse exact builtins only, never a custom iterator.
    found={}
    def walk(path,x):
        if type(x) not in (dict,list) or len(found)>=24 or len(labels)>=48:
            return
        tag=next((i for i,known in enumerate(labels,1) if known is x),None)
        if tag is None:
            labels.append(x)
            tag=len(labels)
        found[path]=tag
        if len(path)>=4:return
        for key,value in (x.items() if type(x) is dict else enumerate(x)):
            if type(key) is int or key in keys:
                walk((*path,key),value)
    roots=[("#"+str(i),x) for i,x in enumerate(args[:8],1)]
    roots.append(("@",returned))
    roots.extend(("$"+k,v) for k,v in values.items())
    for name,x in roots:
        if _snapshot(x) is not None:walk((name,),x)
    return found

def _keys(value):
    if type(value) is dict:
        for k,v in value.items():
            if len(k)<=64:yield k
            yield from _keys(v)
    if type(value) is list:
        for v in value:yield from _keys(v)
    if type(value) is str and len(value)<=64:yield value

def _capture(target,args,kwargs,values,keys,repository_call):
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
    labels=[]
    before_refs=_containers(args,values,None,labels,keys) if repository_call else {}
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
        record=[hits,effects]
        if repository_call and before_refs:
            after_refs=_containers(args,values,returned,labels,keys)
            paths=list(dict.fromkeys([*before_refs,*after_refs]))
            if any(len(p)>1 for p in paths):
                record.append([[list(p),before_refs.get(p),after_refs.get(p)] for p in paths])
        _history.append(record)
"""

_OBSERVE = scenarios.OBSERVE.replace(
    "def observe(steps):", "def _observed(steps):\n    keys=set(_keys(steps))"
).replace(
    "obj=target(*args,**kwargs)",
    'obj=_capture(target,args,kwargs,values,keys,"." in step["target"])',
)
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


def _declared(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if len(key) <= 64:
                yield key
            yield from _declared(item)
    elif isinstance(value, list):
        for item in value:
            yield from _declared(item)
    elif isinstance(value, str) and len(value) <= 64:
        yield value


def _references(records, step, names, keys):
    if not 1 <= len(records) <= 48 or "." not in step.target:
        raise ValueError("无效的引用记录")
    allowed = {"@", *names, *("#" + str(i + 1) for i in range(min(len(step.args), 8)))}
    seen = set()
    for path, before, after in records:
        if (
            not isinstance(path, list)
            or not 1 <= len(path) <= 4
            or path[0] not in allowed
            or (path[0] == "@" and before is not None)
            or before is after is None
            or any(
                n is not None and (type(n) is not int or not 1 <= n <= 48)
                for n in (before, after)
            )
            or any(
                not ((type(k) is int and 0 <= k < 64) or (type(k) is str and k in keys))
                for k in path[1:]
            )
            or tuple(path) in seen
        ):
            raise ValueError("未声明的容器路径或引用")
        seen.add(tuple(path))
    return records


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
    names = set()
    keys = set(_declared([step.model_dump() for step in case.steps]))
    for idx, (step, pair) in enumerate(zip(case.steps, visits, strict=True), 1):
        if (
            not isinstance(pair, list)
            or len(pair) not in (2, 3)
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
        row = dict(step=idx, lines=paths, arguments=args)
        if len(pair) == 3:
            row["references"] = _references(pair[2], step, names, keys)
        if paths or args or "references" in row:
            out.append(row)
        if step.store:
            names.add("$" + step.store)
    if len(scenarios.encode(out)) > 6400:
        for row in out:
            row.pop("references", None)
    if not sources.safe_material(out) or len(scenarios.encode(out)) > 6400:
        return []
    return out


def collect(checks, report, files, image, docker_url, guard, *, replays=None):
    from app.authoring import native

    witness = {}
    for case, expected, _ in verification.measured(checks, report):
        if isinstance(case, native.PythonCase):
            first = next(r for r in report["checks"] if r["key"] == case.key)
            repeat = verification.observations(
                [case], files, image, docker_url, guard=guard
            )["checks"][0]
            if scenarios.encode(first) != scenarios.encode(repeat):
                raise ValueError("原生 Python 复测结果或执行路径发生变化")
            if replays is not None:
                replays[case.key] = repeat
            witness[case.key] = repeat["visits"]
            continue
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
    "references 各条为 [路径,调用前标签,调用后标签]，#1 等为实参，$ 开头为用例变量，@ 为返回值，后续为下标。"
    "同一步同一标签表示同一容器，不同标签表示不同容器。标签只在本步有效，null 或缺失表示未采集。"
    "最终值未变不能证明没有写入。不可据此推断内部对象的复制深度。缺项须查阅源码，不得据缺项否决。"
)
