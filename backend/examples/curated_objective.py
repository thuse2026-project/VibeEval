"""Read exact objective-test groups from the maintained release materials."""

import ast
import hashlib
import re
from collections import Counter
from dataclasses import dataclass

ROWS = re.compile(r"^\| (公开|私有) \| (test_\w+) \| ([^|]+?) \| (\d+) \|$", re.M)


@dataclass(frozen=True)
class TestGroup:
    key: str
    public: bool
    name: str
    points: int
    methods: tuple[str, ...]


@dataclass(frozen=True)
class ObjectiveInputs:
    public_path: str
    private_module: str
    private_suite: str | None
    public_sha256: str
    private_sha256: str
    groups: tuple[TestGroup, ...]


def _source_hash(content):
    return hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()


def test_methods(source, suite=None):
    classes = [
        node for node in ast.parse(source).body if isinstance(node, ast.ClassDef)
    ]
    return tuple(
        method.name
        for node in classes
        if suite is None or node.name == suite
        for method in node.body
        if isinstance(method, ast.FunctionDef) and method.name.startswith("test_")
    )


def campus_groups(document, public, private):
    groups = tuple(
        TestGroup(
            method.removeprefix("test_"), scope == "公开", name, int(points), (method,)
        )
        for scope, method, name, points in ROWS.findall(document)
    )
    _check_groups(groups, test_methods(public), test_methods(private))
    return ObjectiveInputs(
        "tests/test_public.py",
        "test_private.py",
        None,
        _source_hash(public),
        _source_hash(private),
        groups,
    )


def booking_groups(key, public, private):
    if key == "booking-window":
        suite = "WindowPrivate"
        published = (("crossing", "交叉时段及右端接触", ("test_crossing",)),)
        hidden = (
            ("edges", "左右接触及完整覆盖"),
            ("room", "房号标准化与大小写"),
            ("cancelled", "取消过滤及空集"),
            ("order", "乱序写入后排序"),
            ("copy", "无副作用与新列表"),
            ("validation", "参数校验"),
        )
    else:
        suite = "RepairPrivate"
        published = (
            ("adjacent", "正向相邻", ("test_adjacent_reservations_allowed",)),
            ("cancel", "取消释放", ("test_cancel_releases_room",)),
            (
                "existing",
                "其余六项公开检查",
                (
                    "test_valid_reservation",
                    "test_overlapping_reservation_rejected",
                    "test_different_rooms_independent",
                    "test_invalid_input_rejected",
                    "test_unknown_booking_cancel_rejected",
                    "test_repeated_cancel_is_idempotent",
                ),
            ),
        )
        hidden = (
            ("reverse", "反向相邻"),
            ("overlap", "部分重叠与双向包含"),
            ("rooms", "跨房间和标准化"),
            ("mixed", "取消与其他有效记录并存"),
        )
    groups = tuple(
        TestGroup(group, True, label, 10, methods)
        for group, label, methods in published
    ) + tuple(
        TestGroup(group, False, label, 10, ("test_" + group,))
        for group, label in hidden
    )
    _check_groups(groups, test_methods(public), test_methods(private, suite))
    return ObjectiveInputs(
        "tests/test_window.py" if key == "booking-window" else "tests/test_public.py",
        "checks.py",
        suite,
        _source_hash(public),
        _source_hash(private),
        groups,
    )


def _check_groups(groups, public, private):
    if (
        len(groups) != 7
        or len({group.key for group in groups}) != 7
        or any(group.points != 10 for group in groups)
    ):
        raise ValueError("客观评分须覆盖七组，每组 10 分")
    for visibility, expected in ((True, public), (False, private)):
        actual = Counter(
            method
            for group in groups
            if group.public == visibility
            for method in group.methods
        )
        if (
            not expected
            or len(set(expected)) != len(expected)
            or actual != Counter(expected)
        ):
            raise ValueError("客观评分分组与原始测试方法不一致")
