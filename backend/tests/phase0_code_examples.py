"""Private trial inputs for the Python observation evaluator.

Exercises two different contracts. No application code imports these fixtures.
"""

import os
import sys
from pathlib import Path

from app.authoring.images import create_image, specification
from app.grading import python_scenarios as scoring

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "docs/opencode-authoring/phase0"))
import verify_history as history  # noqa: E402


def call(target, *args, store=None, **kwargs):
    return {"target": target, "args": list(args), "store": store, "kwargs": kwargs}


def value(v):
    return {"value": v}


def ref(name):
    return {"$ref": name}


def table(name=None):
    if name:
        init = [
            call("tinydb.TinyDB", "/tmp/" + name + ".json", store="db"),
            call("$db.drop_tables", store="unused"),
            call("tinydb.storages.MemoryStorage", store="bad"),
        ]
    else:
        init = [
            call(
                "tinydb.TinyDB",
                storage={"$symbol": "tinydb.storages.MemoryStorage"},
                store="db",
            )
        ]
    return [*init, call("$db.table", "orders", store="t")]


def case(key, name, weight, steps, expected, **flags):
    return scoring.Case(
        key=key,
        name=name,
        max=weight,
        steps=steps,
        expected=expected,
        public=flags.pop("public", False),
        **flags,
    )


def extension():
    def preview(key, name, weight, batch, expected, initial=False, extra=(), **flags):
        setup = table()
        if initial:
            setup.append(call("$t.insert", {}, store="seed"))
        return case(
            key,
            name,
            weight,
            [
                *setup,
                *extra,
                call("$t.preview_ids", batch),
                call("len", ref("t")),
                call("$t.insert", {}),
            ],
            [expected, value(int(initial)), value(2 if initial else 1)],
            **flags,
        )

    return scoring.Plan(
        criteria=[
            preview(
                "basic",
                "新表批量预览",
                15,
                [{}, {}],
                value([1, 2]),
                public=True,
                core=True,
            ),
            preview("empty", "空批次", 5, [], value([])),
            preview(
                "next", "沿用已有编号且不消耗", 15, [{}], value([2]), True, core=True
            ),
            preview(
                "explicit",
                "混合显式编号",
                15,
                [{}, ref("eight"), {}],
                value([1, 8, 9]),
                extra=[call("tinydb.table.Document", {}, doc_id=8, store="eight")],
            ),
            preview(
                "invalid", "非法输入无副作用", 10, [{}, None], {"raised": "ValueError"}
            ),
            case(
                "existing",
                "正常批次与单条写入",
                10,
                [*table(), call("$t.insert_multiple", [{}, {}]), call("$t.insert", {})],
                [value([1, 2]), value(3)],
                regression=True,
            ),
        ]
    )


def bug():
    def invalid(key, name, weight, seed=0, **flags):
        setup = table()
        if seed:
            setup.append(call("$t.insert_multiple", [{}] * seed, store="seed"))
        return case(
            key,
            name,
            weight,
            [
                *setup,
                call("$t.insert_multiple", [{}, None]),
                call("len", ref("t")),
                call("$t.insert", {}),
            ],
            [{"raised": "ValueError"}, value(seed), value(seed + 1)],
            **flags,
        )

    def bad_json(key, name, batch):
        invalid_item = {"value": ref("bad")}
        action = (
            call("$t.insert_multiple", [{}, invalid_item])
            if batch
            else call("$t.insert", invalid_item)
        )
        return case(
            key,
            name,
            15,
            [*table(key), action, call("len", ref("t")), call("$t.insert", {})],
            [{"raised": "TypeError"}, value(0), value(1)],
            core=True,
        )

    return scoring.Plan(
        criteria=[
            invalid("fresh", "首批输入异常后编号", 15, public=True, core=True),
            invalid("existing", "已有记录后继续插入", 15, seed=2),
            bad_json("single_json", "单条序列化失败后编号", False),
            bad_json("many_json", "批量序列化失败后编号", True),
            case(
                "normal",
                "原有显式与自动编号混合写入",
                10,
                [
                    *table(),
                    call("tinydb.table.Document", {}, doc_id=8, store="eight"),
                    call("$t.insert_multiple", [{}, ref("eight"), {}]),
                ],
                [value([1, 8, 9])],
                regression=True,
            ),
        ],
        cap_basis="本手工试考无外部成绩约束。依据本题对照标准，仅按实际通过项给客观分。",
    )


def inputs(repository, kind):
    is_bug = kind == "bug_fix"
    version = history.OLD if is_bug else history.PILOT
    source = history.source(repository, version)
    path = "tinydb/table.py"
    entry = "    def insert_multiple("
    if is_bug:
        plan = bug()
        reference = history.source(repository, history.FIX)[path]
        incomplete = source[path].replace(
            entry,
            """    def insert_multiple(self, documents):
        try:
            return self._batch(documents)
        except ValueError:
            self._next_id = None
            raise

    def _batch(""",
        )
    else:
        plan = extension()
        reference = source[path].replace(entry, history.REFERENCE + "\n" + entry)
        incomplete = source[path].replace(entry, history.PARTIAL + "\n" + entry)
    return version, source, path, plan, incomplete, reference


def bundle(engine, base, repository, kind):
    version, source, path, plan, partial, reference = inputs(repository, kind)
    files = {**source, scoring.PUBLIC_PATH: scoring.public_script(plan)}
    image = create_image(engine, base, files, [path])
    spec = specification(image, files, [path])
    rule = scoring.build(plan, files, [path], image, spec.task_version)
    return version, plan, rule, spec, path, partial, reference


def evaluate(rule, files):
    return scoring.evaluate(
        [dict(path=k, content=v) for k, v in files.items()],
        rule,
        rule["images"][0],
        os.environ["SANDBOX_DOCKER_URL"],
    )


def check(plan, rule, path, partial, reference):
    results = []
    for content in (rule["baseline"][path], partial, reference):
        result = evaluate(rule, {**rule["baseline"], path: content})
        print(
            "measured",
            result["status"],
            result["score"],
            [g["key"] for g in result["groups"] if g["passed"]],
            flush=True,
        )
        results.append(result)
    scoring.controls(plan, results)
    return results


if __name__ == "__main__":
    import argparse
    from contextlib import closing

    import docker

    parser = argparse.ArgumentParser()
    parser.add_argument("--git-dir", type=Path, required=True)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    if os.getenv("VIBEEVAL_PHASE0_LIVE") != "1" or not os.environ.get(
        "SANDBOX_DOCKER_URL", ""
    ).startswith("unix:///"):
        sys.exit("isolated local Docker required")
    with closing(
        docker.DockerClient(base_url=os.environ["SANDBOX_DOCKER_URL"])
    ) as engine:
        for kind in ("feature_extension", "bug_fix"):
            version, plan, rule, spec, path, partial, reference = bundle(
                engine, args.image, args.git_dir, kind
            )
            print(kind, version, spec.image_ref, rule["fingerprint"], flush=True)
            check(plan, rule, path, partial, reference)
