"""Pure pricing and historical receipt replays. No credentials or upstream access."""

import json
import os
import unittest
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from app.authoring import catalog, metering, pricing


def stamp(day, hour):
    return int(datetime.fromisoformat(f"{day}T{hour}:00+08:00").timestamp())


def job(jid, calls, action="plan", item="q1", **checkpoint):
    return SimpleNamespace(
        id=jid,
        calls=calls,
        action=action,
        item_key=item,
        checkpoint=checkpoint,
        revision=9,
        status="done",
    )


class PriceTests(unittest.TestCase):
    def setUp(self):
        self.card = pricing.RateCard.model_validate_json(pricing.DEFAULT.read_bytes())
        self.at = stamp("2026-12-21", "18:00")

    def test_official_windows_and_expiry(self):
        for day, hours in (
            ("2026-12-21", ["09:00", "11:59", "14:00", "17:59"]),
            ("2027-02-16", ["10:10"]),
        ):
            for hour in hours:
                rate = pricing.snapshot(catalog.PRO, stamp(day, hour), self.card)
                self.assertEqual(rate["period"], "peak")
                self.assertEqual(rate["platform"]["output"], "29.7")
        for day, hour in (
            ("2026-12-21", "08:59"),
            ("2026-12-21", "18:00"),
            ("2026-12-21", "12:00"),
            ("2026-12-21", "13:59"),
            ("2027-02-08", "14:00"),
            ("2026-12-20", "11:00"),
        ):
            self.assertEqual(
                pricing.snapshot(catalog.FLASH, stamp(day, hour), self.card)["period"],
                "off_peak",
            )
        self.assertIsNone(
            pricing.snapshot(catalog.FLASH, stamp("2028-01-04", "15:00"), self.card)
        )
        self.assertIsNone(pricing.snapshot("unknown", self.at, self.card))

    def test_handoff_jmespath_separate_costs_and_approval_is_not_a_second_exam(self):
        self.card.models[catalog.FLASH].standard = pricing.Price(
            input="2", cached=".5", output="8"
        )
        rate = pricing.snapshot(catalog.FLASH, self.at, self.card)
        # Partition the published totals to exercise exact aggregation of 19 requests.
        calls = [
            dict(
                id=str(i),
                model=catalog.FLASH,
                effort="none",
                rate=rate,
                actual=metering.normalize(
                    dict(
                        prompt_tokens=1, completion_tokens=1, prompt_cache_hit_tokens=0
                    )
                ),
            )
            for i in range(18)
        ]
        calls.append(
            dict(
                id="last",
                model=catalog.FLASH,
                effort="none",
                rate=rate,
                actual=metering.normalize(
                    dict(
                        prompt_tokens=712192 - 18,
                        completion_tokens=32741 - 18,
                        prompt_cache_hit_tokens=236032,
                    )
                ),
            )
        )
        attempts = [
            dict(submission_id=sid, attempts=[dict(input_tokens=i, output_tokens=o)])
            for sid, i, o in (("a", 8714, 1029), ("b", 8717, 1456))
        ]
        self.assertEqual(sum(pricing.costs(x)[0] for x in calls), Decimal("1.332264"))
        tasks = [
            job("risk", [], "release", trials=attempts),
            job("plan", calls),
            job("confirm", [], "release", trials=attempts),
        ]
        report = metering.statement(tasks)
        total = report["total"]
        self.assertEqual(
            (total["requests"], total["input"], total["output"], total["cached"]),
            (21, 729623, 35226, 236032),
        )
        self.assertEqual(total["amounts"], {"CNY": "1.4654904"})
        self.assertEqual(
            (total["priced"], total["unpriced"], total["missing_cache"]), (19, 2, 2)
        )
        self.assertEqual(report["details"][1]["amounts"], {})
        for hidden in (
            "upstream",
            "markup",
            "exchange",
            "submission_id",
            "confirmation",
        ):
            self.assertNotIn(hidden, json.dumps(report))

    def test_currency_price_changes_and_tiny_amounts(self):
        used = metering.normalize(
            dict(
                prompt_tokens=1,
                completion_tokens=0,
                prompt_tokens_details={"cached_tokens": 1},
            )
        )
        first = pricing.snapshot(catalog.HELIUM, self.at, self.card)
        self.card.currency = "USD"
        self.card.exchange = {"USD": Decimal(1)}
        self.card.markup = Decimal("0.2")
        second = pricing.snapshot(catalog.HELIUM, self.at + 1, self.card)
        missing_fx = pricing.snapshot(catalog.FLASH, self.at, self.card)
        self.assertIsNone(pricing.public_rate(missing_fx))
        self.assertEqual(
            pricing.costs(dict(actual=used, rate=missing_fx)),
            (Decimal("0.00000002"), None),
        )
        rows = [dict(actual=used, rate=first), dict(actual=used, rate=second)]
        self.assertEqual(
            metering.summary(rows)["amounts"],
            {"CNY": "0.00000063525", "USD": "0.000000099"},
        )
        self.assertEqual(first["platform"]["cached"], "0.63525")
        self.assertEqual(second["platform"]["cached"], "0.099")

    def test_partial_or_inconsistent_usage_never_fills_zero(self):
        rate = pricing.snapshot(catalog.FLASH, self.at, self.card)
        for raw in (
            None,
            {},
            dict(prompt_tokens=10, completion_tokens=2),
            dict(prompt_tokens=10, completion_tokens=True, prompt_cache_hit_tokens=6),
            dict(prompt_tokens=10, completion_tokens=0, prompt_cache_hit_tokens=15),
            dict(
                prompt_tokens=10,
                completion_tokens=0,
                prompt_cache_hit_tokens=5,
                prompt_cache_miss_tokens=2,
            ),
            dict(
                prompt_tokens=10,
                completion_tokens=6,
                prompt_cache_hit_tokens=0,
                total_tokens=20,
            ),
            dict(
                prompt_tokens=10,
                completion_tokens=6,
                prompt_cache_hit_tokens=0,
                completion_tokens_details={"reasoning_tokens": 7},
            ),
        ):
            actual = metering.normalize(raw)
            self.assertEqual(
                pricing.costs(dict(rate=rate, actual=actual)), (None, None)
            )
        self.assertEqual(
            pricing.amount(
                dict(prompt_tokens=10, completion_tokens=5),
                dict(input="1", cached="1", output="4"),
            ),
            Decimal("0.00003"),
        )

    def test_missing_cache_gives_only_a_range_over_actual_usage(self):
        rate = pricing.snapshot(catalog.HELIUM, self.at, self.card)
        used = metering.normalize(
            dict(
                prompt_tokens=38,
                completion_tokens=13,
                total_tokens=51,
                completion_tokens_details={"reasoning_tokens": 11},
            )
        )
        row = dict(actual=used, rate=rate, prompt_tokens=20000, completion_tokens=8192)
        self.assertEqual(
            pricing.cache_bounds(used, rate["upstream"]),
            (Decimal("0.000110385"), Decimal("0.00016995")),
        )
        self.assertIsNone(pricing.costs(row)[0])
        summary = metering.summary([row])
        self.assertEqual(summary["amounts"], {})
        self.assertEqual(
            summary["ranges"], {"CNY": {"low": "0.0008499645", "high": "0.001308615"}}
        )
        self.assertEqual((summary["bounded"], summary["unknown"]), (1, 1))
        mixed = metering.summary(
            [
                row,
                dict(actual=dict(used, prompt_cache_hit_tokens=0), rate=rate),
                dict(closed_at=1),
            ]
        )
        self.assertEqual(mixed["amounts"], {"CNY": "0.001308615"})
        self.assertEqual(
            mixed["ranges"], {"CNY": {"low": "0.0021585795", "high": "0.00261723"}}
        )
        self.assertEqual((mixed["unknown"], mixed["bounded"]), (2, 1))
        for extra in [
            dict(
                prompt_tokens_details={"cached_tokens": 7},
                prompt_cache_hit_tokens=3,
                prompt_cache_miss_tokens=15,
            ),
            dict(prompt_cache_hit_tokens=0, prompt_cache_miss_tokens=-1),
        ]:
            inconsistent = metering.normalize(
                dict(prompt_tokens=18, completion_tokens=15, **extra)
            )
            self.assertNotIn("prompt_cache_hit_tokens", inconsistent)
            self.assertIsNone(pricing.amount(inconsistent, rate["platform"]))

    def test_reasoning_and_cache_are_subsets_in_chat_completions(self):
        values = [
            dict(
                prompt_tokens=100,
                completion_tokens=30,
                prompt_cache_miss_tokens=40,
                completion_tokens_details=dict(reasoning_tokens=10),
                private_text="secret",
            ),
            dict(
                input_tokens=100,
                output_tokens=30,
                input_tokens_details=dict(cached_tokens=60),
                output_tokens_details=dict(reasoning_tokens=10),
            ),
            dict(
                promptTokenCount=100,
                candidatesTokenCount=20,
                thoughtsTokenCount=10,
                cachedContentTokenCount=60,
                totalTokenCount=130,
            ),
        ]
        expected = dict(
            prompt_tokens=100,
            completion_tokens=30,
            prompt_cache_hit_tokens=60,
            prompt_cache_miss_tokens=40,
            reasoning_tokens=10,
        )
        for raw in values:
            self.assertEqual(metering.normalize(raw), expected)
        rate = pricing.snapshot(catalog.HELIUM, self.at, self.card)
        self.assertEqual(
            pricing.costs(dict(actual=expected, rate=rate))[0], Decimal("0.00031845")
        )

    def test_pending_failure_retry_multi_item_and_legacy_gaps(self):
        trial = dict(
            id="c",
            submission="s",
            phase="trial",
            model=catalog.FLASH,
            effort="none",
            rate=pricing.snapshot(catalog.FLASH, self.at, self.card),
            actual=dict(
                prompt_tokens=5, completion_tokens=3, prompt_cache_hit_tokens=2
            ),
        )
        live = job(
            "a", [dict(id="a", attempt=1, prompt_tokens=60000, completion_tokens=8192)]
        )
        live.status, live.attempts = "running", 1
        saved = [
            dict(submission_id="s", attempts=[dict(input_tokens=5, output_tokens=3)])
        ]
        rows = [
            live,
            job("b", [dict(id="b", closed_at=1)], item="q2"),
            job("release", [trial, trial], "release", trials=saved),
            job(
                "old",
                [],
                "release",
                trials=saved + [dict(submission_id="other", process=5)],
            ),
        ]
        result = metering.statement(rows)
        total = result["total"]
        self.assertEqual(
            (
                total["requests"],
                total["input"],
                total["pending"],
                total["unknown"],
                total["gaps"],
                total["reserved_input"],
            ),
            (3, 5, 1, 1, 1, 60000),
        )
        self.assertEqual(result["items"]["q2"]["amounts"], {})
        self.assertEqual(result["items"]["q1"]["priced"], 1)
        self.assertEqual(result["items"]["q1"]["amounts"], {"CNY": "0.000016544"})
        self.assertEqual(
            metering.stage("draft", "draft_repair", dict(cycle=2)), "revise"
        )
        self.assertEqual(metering.stage("draft", "preliminary", {}), "review")
        self.assertEqual(metering.stage("validate", "blind", {}), "verify")

    def test_legacy_revision_markers_and_version_breakdown(self):
        call = dict(
            role="draft",
            model=catalog.FLASH,
            actual=dict(prompt_tokens=800, completion_tokens=45),
        )
        first = job("a", [call], "draft", question=4)
        second = job("b", [call, call], "draft", feedback_for_revision="private")
        second.revision += 1
        result = metering.statement([second, first])
        self.assertEqual(len(result["details"]), 1)
        detail = result["details"][0]
        self.assertEqual(detail["phase"], "revise")
        self.assertEqual(
            [(v["revision"], v["requests"], v["input"]) for v in detail["revisions"]],
            [(9, 1, 800), (10, 2, 1600)],
        )
        self.assertEqual(result["total"]["input"], 2400)
        self.assertNotIn("private", json.dumps(result))

    def test_allowlist_and_missing_card(self):
        with patch.dict(
            os.environ,
            {
                "VIBEEVAL_AUTHORING_MODELS": "deepseek-flash,unknown,gemini-helium",
                "VIBEEVAL_AUTHORING_RATE_FILE": "missing-test-file",
            },
        ):
            menu = pricing.menu(self.at)
            self.assertEqual(
                [row["model"] for row in menu["options"]],
                [catalog.FLASH, catalog.HELIUM],
            )
            self.assertTrue(all(row["rate"] is None for row in menu["options"]))
            self.assertNotIn("medium", {o["id"] for o in menu["options"][0]["efforts"]})
            self.assertNotIn("none", {o["id"] for o in menu["options"][1]["efforts"]})
            self.assertFalse(
                catalog.permitted(
                    dict(model=catalog.PRO, audit_model=catalog.PRO, effort="low")
                )
            )
