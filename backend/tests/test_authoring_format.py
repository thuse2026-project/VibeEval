"""Replay the shapes of failed drafts with synthetic questions and real validators."""

import json
import unittest
from copy import deepcopy
from unittest.mock import Mock

from test_authoring_compiler import FILES, example
from test_authoring_reliability import TOOLS, trace

from app.authoring import agent, prompts
from app.authoring.corrections import DraftParts, Parts
from app.authoring.jobs import Rejected
from app.exam_flow.types import digest


class DraftFormatTests(unittest.TestCase):
    def setUp(self):
        raw = example()
        self.data = dict(
            kind=raw["kind"],
            decision={},
            document=None,
            scope=dict(
                repository="demo",
                version="one",
                files=list(FILES),
                selected_hash="hash",
                reference=None,
                writable=[],
            ),
            proposal=dict(
                title=raw["title"], summary="整数的操作", sources=raw["sources"]
            ),
            goal="了解操作",
            conversation=[],
        )
        self.row = dict(
            title=raw["title"],
            first=raw["first"],
            fields={k: raw["fields"][k] for k in ("C3", "C5", "U1")},
            sources={},
            questions=raw["questions"],
        )
        for i, item in enumerate(self.row["questions"]):
            item["sample"] = f"结果为 {i+1}"
        self.ref = dict(path="maths.py", start=1, end=2)
        self.tools = [*TOOLS, ["read", "repository/maths.py"]]
        self.author = agent.Agent(
            Mock(), None, agent.Inputs(self.data, FILES, {}, {}, {})
        )

    def material(self, row):
        return prompts.material(self.data, FILES, {}, None, deepcopy(row))

    def ask(self, *turns):
        self.author.turn = Mock(side_effect=turns)
        return self.author.ask(
            "draft",
            "author",
            prompts.draft_prompt(self.data, None),
            self.material,
            lambda value: {r["path"] for r in value[0]["sources"].values()},
        )

    def test_only_a_closed_first_stage_header_can_be_rejoined(self):
        raw = prompts.json_text(dict(title="甲", first="阶段一"))
        row = raw + ',"fields":{"C3":true},"questions":[]}'
        self.assertEqual(
            prompts.parse(row, drafting=True), json.loads(raw[:-1] + row[len(raw) :])
        )
        with self.assertRaises(ValueError):
            prompts.parse(row)
        for bad in (
            raw + "{}",
            raw + ',"fields":{},"title":"乙"}',
            raw + ',"fields":{},"fields":{}}',
            raw + ',"fields":{}} 说明',
            raw + ',"fields":{},"x":1e500}',
            '{"title":"甲"},"fields":{}}',
            raw + ',"other":{},"fields":{}}',
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                prompts.parse(bad, drafting=True)

    def test_one_small_repair_preserves_questions_even_after_an_early_brace(self):
        self.row["fields"]["C3"]["refs"] = ["r1"]
        self.row["fields"]["r1"] = dict(value="位置", source="源码", refs=["r1"])
        self.row["questions"][1]["marks"][0]["refs"] = ["r2"]
        raw = trace(self.row, self.tools)
        raw["result"] = raw["result"].replace(', "fields":', '}, "fields":', 1)
        original = deepcopy(raw)
        fields = {k: v for k, v in self.row["fields"].items() if k != "r1"}
        patch = dict(fields=fields, sources={"r1": self.ref, "r2": self.ref})
        (document, _), receipt = self.ask(raw, trace(patch, []))
        self.assertEqual(self.author.turn.call_count, 2)
        request = self.author.turn.call_args.args[2]
        for text in ("多出 r1", "r2", "sources", "fields", "不要重写"):
            self.assertIn(text, request)
        self.assertNotIn("只重新返回完整", request)
        self.assertEqual(set(document["sources"]), {"src", "r1", "r2"})
        self.assertEqual(raw, original)
        self.assertEqual(receipt["output_hash"], digest((document, {})))
        self.assertEqual(
            [q["body"] for q in document["questions"]],
            [q["body"] for q in self.row["questions"]],
        )

    def test_false_only_at_text_question_level_needs_no_model_rewrite(self):
        before = self.material(self.row)
        for part in self.row["questions"]:
            part["evidence_required"] = False
        fixed, _ = self.ask(trace(self.row, self.tools))
        self.assertEqual(fixed, before)
        self.assertEqual(self.author.turn.call_count, 1)
        for bad in (0, None, True, "false"):
            self.row["questions"][0]["evidence_required"] = bad
            with self.assertRaises(Parts):
                self.material(self.row)
        self.row["questions"][0]["evidence_required"] = False
        self.row["questions"][0]["marks"][0]["evidence_required"] = True
        with self.assertRaises(ValueError):
            self.material(self.row)

    def test_sources_only_repair_binds_all_ids_and_cannot_replace_text_or_approved_ranges(
        self,
    ):
        for part in self.row["questions"]:
            part["evidence_required"] = False
        self.row["fields"]["C3"]["refs"] = ["r1", "r2", "r3"]
        self.row["questions"][0]["marks"][0]["refs"] = ["r4", "r5"]
        self.row["sources"] = {"r1": self.ref, "r2": {**self.ref, "end": 999}}
        with self.assertRaises(DraftParts) as exc:
            self.material(self.row)
        issue = exc.exception
        self.assertEqual(set(issue.paths), {"sources"})
        needed = {"r2", "r3", "r4", "r5"}
        self.assertEqual(set(issue.sources), needed)
        sources = {k: self.ref for k in needed}
        for wrong in (
            dict(sources=sources, questions=[]),
            dict(sources={**sources, "src": self.ref}),
            dict(sources={**sources, "r1": self.ref}),
            dict(sources={"r4": self.ref}),
            dict(sources=[]),
        ):
            with self.assertRaises(ValueError):
                issue.apply(self.row, wrong)
        with self.assertRaises(DraftParts):
            self.material(
                issue.apply(
                    self.row,
                    dict(sources={**sources, "r4": {**self.ref, "quote": "invented"}}),
                )
            )
        raw = trace(self.row, self.tools)
        completed, _ = self.ask(raw, trace(dict(sources=sources), []))
        self.assertEqual(set(completed[0]["sources"]), needed | {"src", "r1"})
        self.assertEqual(
            completed[0]["sources"]["src"], self.data["proposal"]["sources"]["src"]
        )
        self.assertEqual(self.row["sources"]["r2"]["end"], 999)
        with self.assertRaises(Rejected):
            self.ask(raw, trace(self.row, []), trace(self.row, []))

    def test_even_a_repaired_citation_needs_a_real_read(self):
        self.row["fields"]["C3"]["refs"] = ["r1"]
        with self.assertRaisesRegex(Rejected, "PROPOSAL_FORMAT"):
            self.ask(
                trace(self.row, TOOLS),
                trace(dict(sources={"r1": self.ref}), []),
                trace({"read_complete": True}, []),
            )

    def test_invalid_metadata_is_separate_from_marks(self):
        del self.row["fields"]["U1"]
        self.row["fields"]["C3"]["refs"] = []
        with self.assertRaises(DraftParts) as exc:
            self.material(self.row)
        self.assertEqual(exc.exception.fields, ("C3", "C5", "U1"))
        self.assertEqual(set(exc.exception.paths), {"fields"})
        self.assertIn("缺少 U1", str(exc.exception))
        self.assertIn("C3", str(exc.exception))
        with self.assertRaises(ValueError):
            exc.exception.apply(self.row, {"fields": self.row["fields"]})
        self.row["sources"] = {"src": self.ref}
        with self.assertRaisesRegex(ValueError, "覆盖"):
            self.material(self.row)
