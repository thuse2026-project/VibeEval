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


class NumberedSection(Parts):
    """One missing object, keyed exclusively by platform question IDs."""

    def apply(self, original, patch):
        if (
            set(self.paths) in ({"outline"}, {"coverage"})
            and patch
            and set(patch) <= {"q1", "q2", "q3", "q4", "q5"}
        ):
            patch = {next(iter(self.paths)): patch}
        return super().apply(original, patch)


class PlanParts(NumberedSection):
    """Only unwrap a single, unambiguous source table. Never rewrite siblings."""

    def __init__(self, errors, *, invalid=()):
        self.invalid = set(invalid)
        super().__init__(errors, {key: (key,) for key in errors})

    def instruction(self):
        prompt = super().instruction()
        if self.invalid:
            prompt += (
                " sources 中只需返回 "
                + "、".join(sorted(self.invalid))
                + "，其他引用已保留。"
            )
        return prompt

    def apply(self, original, patch):
        if (
            set(self.paths) == {"run_python"}
            and isinstance(patch, dict)
            and len(patch) == 1
            and next(iter(patch)) in {"q1", "q2", "q3", "q4", "q5"}
        ):
            # Unambiguous tool payload. Plan.validate still checks the target
            # against the actual executable outline and runs the program.
            patch = {"run_python": patch}
        if (
            set(self.paths) == {"sources"}
            and patch
            and "sources" not in patch
            and not (patch.keys() & (original.keys() - {"sources"}))
            and all(
                isinstance(value, dict) and "path" in value for value in patch.values()
            )
        ):
            patch = {"sources": patch}
        updated = super().apply(original, patch)
        if self.invalid:
            before = original["sources"]
            table = updated["sources"]
            if not isinstance(table, dict) or not (
                set(table) == self.invalid
                or (
                    table.keys() == before.keys()
                    and all(
                        table[key] == before[key]
                        for key in before.keys() - self.invalid
                    )
                )
            ):
                raise ValueError("只允许更正已指出的源码引用")
            updated["sources"] = {**before, **{key: table[key] for key in self.invalid}}
        return updated


class RevisionParts(Parts):
    """Keep accepted sibling fields of a structurally valid editorial patch."""

    def instruction(self):
        keys = "、".join(self.paths)
        return (
            f"只返回顶层键为 {keys} 的 JSON。上次修改已暂存，每问仅写仍需改动的字段及其完整新值。"
            "未提交字段将保留上轮修改。改评分项时返回完整 marks，不要重发 checks。"
            "切勿删减实测输入或输出。确需换用例，必须同时重交本问题面、答案、试答、评分及 examples。"
        )

    def apply(self, original, patch):
        updated = super().apply(original, patch)
        for key in self.paths:
            before, edit = original.get(key), updated[key]
            if not isinstance(edit, dict) or not isinstance(before, dict):
                continue
            if "keep" in before or "keep" in edit or "examples" in edit:
                continue
            if "refs" in edit and "marks" in before:
                raise ValueError("上轮已改动评分表，请在完整 marks 中一起更新引用")
            base = deepcopy(before)
            if "marks" in edit:
                base.pop("refs", None)
            updated[key] = {**base, **edit}
        return updated


class TitlePart(Parts):
    """Do not silently attach an unfamiliar top-level title to a question."""

    def __init__(self, proposal, key):
        self.proposal = proposal
        self.key = key
        super().__init__(
            {key: "标题写到了小问外，需单独确认该问题名"},
            {key: (key, "title")},
        )

    def instruction(self):
        return (
            f'只返回 {{"{self.key}":"本问最终标题"}}。'
            "若不需改标题，请填本问原标题。其他修改已保留，勿重发。"
        )

    def apply(self, original, patch):
        if not isinstance(patch.get(self.key), str):
            raise ValueError("只提交题号对应的标题字符串")
        return super().apply(original, patch)


class DraftParts(Parts):
    """Keep the entire draft, except the exact unverified metadata slots."""

    def __init__(self, errors, *, fields=(), sources=()):
        self.fields = tuple(fields)
        self.sources = tuple(sources)
        super().__init__(errors, {key: (key,) for key in errors})

    def instruction(self):
        request = super().instruction()
        if self.fields:
            request += (
                " fields 只含 "
                + "、".join(self.fields)
                + "，每项有 value、source、refs，不要在这里定义源码位置。"
            )
        if self.sources:
            request += (
                " sources 只含 "
                + "、".join(self.sources)
                + '。每项为 {"path":"已读相对路径","start":起始行号,"end":结束行号}，用整数，每段 1 至 80 行。'
                "请逐项核对原文，直接引用实现。不要重发已有证据、题文、评分或检查。"
            )
        return request

    def apply(self, original, patch):
        for name, keys in (("fields", self.fields), ("sources", self.sources)):
            # Allow the contents without the wrapper only if every requested
            # slot and no sibling appears, and exactly one section is due.
            if keys and set(self.paths) == {name} and set(patch) == set(keys):
                patch = {name: patch}
            if keys and (
                not isinstance(patch.get(name), dict) or set(patch[name]) != set(keys)
            ):
                raise ValueError(f"请仅在 {name} 提交指定的编号：" + "、".join(keys))
        updated = super().apply(original, patch)
        if self.sources:
            # Never trust the model to re-send the other verified citations.
            updated["sources"] = {**original.get("sources", {}), **patch["sources"]}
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
