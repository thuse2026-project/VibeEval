"""Small, server-selected replacements in a single untrusted proposal.

A replacement is never an accepted proposal. The original validator (including
all cross-field invariants and required tool reads) runs again after merging.
"""

from copy import deepcopy


class Parts(ValueError):
    def __init__(self, errors, paths):
        self.paths = paths
        super().__init__(
            "。".join(f"{key}：{message}" for key, message in errors.items())
        )

    def instruction(self):
        fields = "、".join(self.paths)
        return (
            f"仅修正 {fields}。返回一个 JSON 对象，顶层键恰好为这些编号，"
            "每个值为对应部分的完整替换内容。其他字段已保留，不要重写。"
        )

    def apply(self, original, patch):
        if set(patch) != set(self.paths):
            raise ValueError("请仅返回指定的编号：" + "、".join(self.paths))
        updated = deepcopy(original)
        for key, path in self.paths.items():
            parent = updated
            for segment in path[:-1]:
                parent = parent[segment]
            parent[path[-1]] = patch[key]
        return updated


def question_parts(errors, *, field=None):
    """Address questions by displayed (1-based) number, never a model path."""
    return Parts(
        {f"q{i}": message for i, message in errors.items()},
        {
            f"q{i}": ("questions", i - 1, field) if field else ("questions", i - 1)
            for i in errors
        },
    )
