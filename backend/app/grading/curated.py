"""Archived, host-scored observations for maintained public-bank questions."""

import hashlib
from pathlib import Path
from typing import Literal

from pydantic import Field, JsonValue, model_validator

from app.authoring.images import specification
from app.grading import datasette
from app.grading.python_scenarios import Strict, encode

PROFILE = "curated_unittest_v1"
WORKER = Path(__file__).with_name("curated_worker.py").read_text(encoding="utf-8")
V1 = "210a249b37b705273670d18a6352c31ab5d6d182f4045c058f80b371a6148b7f"
DRIVERS = {hashlib.sha256(WORKER.encode()).hexdigest(): WORKER}


class Call(Strict):
    setup: str = Field(max_length=32768)
    expression: str = Field(min_length=1, max_length=8192)


class Check(Strict):
    op: Literal[
        "assertIs",
        "assertIsNone",
        "assertIsNot",
        "assertTrue",
        "assertFalse",
        "assertEqual",
        "assertNotEqual",
        "assertRaises",
    ]
    index: int
    expected: JsonValue
    other: int | None


class Probe(Strict):
    method: str = Field(pattern=r"^test_[a-z_]+$")
    calls: list[Call] = Field(min_length=1, max_length=128)
    checks: list[Check] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def coverage(self):
        indices = [i for c in self.checks for i in (c.index, c.other) if i is not None]
        if indices != list(range(len(self.calls))):
            raise ValueError("unobserved call")
        return self


class Group(Strict):
    key: str = Field(pattern=r"^[a-z_]+$")
    name: str = Field(min_length=1, max_length=200)
    public: bool
    max: Literal[10]
    probes: list[Probe] = Field(min_length=1, max_length=6)


def build(key, baseline, writable, image, private_sha256, criteria, *, driver=V1):
    spec = specification(image, baseline, writable)
    groups = [Group.model_validate(item) for item in criteria]
    public_path = (
        "tests/test_window.py" if key == "booking-window" else "tests/test_public.py"
    )
    methods = [(g.public, p.method) for g in groups for p in g.probes]
    repair = key == "booking-repair"
    if (
        driver not in DRIVERS
        or driver != V1
        or len(groups) != 7
        or len({g.key for g in groups}) != 7
        or len(set(methods)) != len(methods)
        or sum(g.public for g in groups)
        != (3 if repair else 1 if key == "booking-window" else 2)
        or any(
            len(g.probes) != (6 if repair and g.key == "existing" and g.public else 1)
            for g in groups
        )
        or len(methods) != (12 if repair else 7)
        or public_path not in baseline
        or len([p for p in writable if p.startswith("src/")]) != 1
        or {p for p in writable if not p.startswith("src/")}
        != ({"tests/test_candidate.py"} if repair else set())
        or len(private_sha256) != 64
        or len(bytes.fromhex(private_sha256)) != 32
    ):
        raise ValueError("invalid curated objective")
    data = {
        "profile": PROFILE,
        "rule_version": PROFILE,
        "question": key,
        "task_version": spec.task_version,
        "images": [image],
        "baseline": baseline,
        "writable": sorted(writable),
        "driver_sha256": driver,
        "private_sha256": private_sha256,
        "criteria": [g.model_dump(mode="json") for g in groups],
        "manual": [],
        "failure_cap": None,
    }
    return {**data, "fingerprint": datasette.rule_fingerprint(data)}


def matches(rule, expected):
    try:
        actual = build(
            rule["question"],
            rule["baseline"],
            rule["writable"],
            rule["images"][0],
            rule["private_sha256"],
            rule["criteria"],
            driver=rule["driver_sha256"],
        )
        return actual["fingerprint"] == expected and encode(actual) == encode(rule)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return False


def check_result(check, replies):
    actual = replies[check["index"]]
    op = check["op"]
    if op == "assertRaises":
        return check["expected"] in actual.get("raised", [])
    if "value" not in actual:
        return False
    value = actual["value"]
    other = check["other"]
    expected = check["expected"]
    if other is not None:
        if "value" not in replies[other]:
            return False
        expected = replies[other]["value"]
    if op == "assertIs":
        return value is expected
    if op == "assertIsNone":
        return value is None
    if op == "assertTrue":
        return value is True
    if op == "assertFalse":
        return value is False
    if op == "assertIsNot":
        return type(value) is type(expected) is int and value != expected
    if op == "assertNotEqual":
        return value != expected
    return op == "assertEqual" and value == expected


def run_probe(channel, probe):
    replies = []
    for index, call in enumerate(probe["calls"]):
        reply = channel.call("observe", "case", reset=index == 0, **call)
        if not isinstance(reply, dict) or not (
            set(reply) == {"value"}
            or (set(reply) == {"failed"} and reply["failed"] is True)
            or (
                set(reply) == {"raised"}
                and isinstance(reply["raised"], list)
                and all(e in ("ValueError", "KeyError") for e in reply["raised"])
            )
        ):
            raise ValueError("invalid observation")
        replies.append(reply)
    return all(check_result(c, replies) for c in probe["checks"])


def compare(channel, rule):
    groups = []
    for case in rule["criteria"]:
        passed = True
        for probe in case["probes"]:
            if not run_probe(channel, probe):
                passed = False
        groups.append(
            {
                "key": case["key"],
                "name": case["name"],
                "max": case["max"],
                "passed": passed,
                "score": case["max"] if passed else 0,
                "core": False,
            }
        )
    return {
        "status": "completed",
        "max": 70,
        "score": sum(g["score"] for g in groups),
        "cap": None,
        "groups": groups,
        "output": "",
    }


def evaluate(files, rule, image, docker_url):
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
        runner=lambda channel: compare(channel, rule),
        worker=DRIVERS[rule["driver_sha256"]],
    )
