"""Pure pricing and historical receipt replays. No credentials or upstream access."""

import csv
import json
import os
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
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
            self.assertIsNone(pricing.amount(actual, rate["platform"]))
            fee, estimated = pricing.quote(actual, rate["platform"])
            if {"prompt_tokens", "completion_tokens"} <= actual.keys():
                self.assertTrue(estimated)
                self.assertGreater(fee, 0)
            else:
                self.assertEqual((fee, estimated), (None, False))
        self.assertEqual(
            pricing.amount(
                dict(prompt_tokens=10, completion_tokens=5),
                dict(input="1", cached="1", output="4"),
            ),
            Decimal("0.00003"),
        )

    def test_missing_cache_prices_the_observed_input_once_at_the_higher_rate(self):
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
            pricing.costs(row), (Decimal("0.00016995"), Decimal("0.001308615"))
        )
        summary = metering.summary([row])
        self.assertEqual(summary["amounts"], {"CNY": "0.001308615"})
        self.assertNotIn("ranges", summary)
        self.assertEqual(
            (summary["estimated"], summary["priced"], summary["unknown"]), (1, 1, 0)
        )
        self.assertEqual(summary["missing_cache"], 1)
        self.assertEqual(
            pricing.quote(used, dict(input="1", cached="3", output="10")),
            (Decimal("0.000244"), True),
        )
        self.assertEqual(
            pricing.quote(used, dict(input="1", cached="1", output="10")),
            (Decimal("0.000168"), False),
        )
        mixed = metering.summary(
            [
                row,
                dict(actual=dict(used, prompt_cache_hit_tokens=0), rate=rate),
                dict(closed_at=1),
            ]
        )
        self.assertEqual(mixed["amounts"], {"CNY": "0.00261723"})
        self.assertEqual(
            (mixed["unknown"], mixed["estimated"], mixed["priced"]), (1, 1, 2)
        )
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

    def test_model_subtotals_cross_phases_without_pricing_a_mismatched_model(self):
        rate = pricing.snapshot(catalog.FLASH, self.at, self.card)
        known = dict(
            model=catalog.FLASH,
            rate=rate,
            actual=dict(
                prompt_tokens=100, completion_tokens=5, prompt_cache_hit_tokens=10
            ),
        )
        other = dict(
            known,
            model=catalog.PRO,
            rate=pricing.snapshot(catalog.PRO, self.at, self.card),
        )
        unverified = dict(other, mismatch=True)
        result = metering.statement(
            [
                job("a", [known, other]),
                job("b", [known], "validate"),
                job("c", [known, unverified], item="q2"),
            ]
        )
        models = {m["model"]: m for m in result["total"]["by_model"]}
        self.assertEqual(models["DeepSeek Flash"]["requests"], 3)
        self.assertEqual(models["DeepSeek Pro"]["requests"], 1)
        self.assertEqual(models["型号未确认"]["unknown"], 1)
        self.assertEqual(models["型号未确认"]["amounts"], {})
        self.assertEqual(pricing.costs(unverified), (None, None))
        self.assertEqual(result["items"]["q1"]["by_model"][0]["requests"], 2)
        self.assertEqual(
            result["total"]["amounts"],
            metering.summary([known] * 3 + [other])["amounts"],
        )

    def test_reservation_after_interruption_covers_only_missing_authoring_counts(self):
        receipt = dict(
            prompt_tokens=99, completion_tokens=77, actual=dict(prompt_tokens=32)
        )
        result = metering.summary([receipt, dict(receipt, submission="trial")])
        self.assertEqual(result["input"], 64)
        self.assertEqual(result["unknown"], 2)
        self.assertEqual(
            (result["unresolved_input"], result["unresolved_output"]), (0, 77)
        )
        self.assertEqual((result["reserved_input"], result["reserved_output"]), (0, 0))
        self.assertFalse(result["amounts"])

    def test_two_item_receipts_match_the_independent_off_peak_replay(self):
        # Only usage counters from the synthetic ticket repository. No prompts,
        # private material, accounts, request IDs or vendor responses.
        path = Path(__file__).parent / "fixtures/authoring-usage-2026-12-21.csv"
        with path.open(encoding="ascii", newline="") as source:
            receipts = list(csv.DictReader(source))
        jobs = []
        for index, row in enumerate(receipts):
            actual = dict(
                prompt_tokens=int(row["input"]), completion_tokens=int(row["output"])
            )
            if row["cache_hit"]:
                actual["prompt_cache_hit_tokens"] = int(row["cache_hit"])
            if row["reasoning"]:
                actual["reasoning_tokens"] = int(row["reasoning"])
            rate = pricing.snapshot(row["model"], self.at, self.card)
            self.assertEqual(row["upstream_currency"], rate["upstream_currency"])
            call = dict(
                id=str(index),
                model=row["model"],
                effort=row["effort"],
                phase=row["phase"],
                actual=metering.normalize(actual),
                rate=rate,
            )
            self.assertEqual(
                pricing.costs(call),
                (
                    Decimal(row["upstream_estimate"]),
                    Decimal(row["platform_cny_estimate"]),
                ),
            )
            record = job(str(index), [call], item=row["item"])
            record.revision = int(row["revision"])
            jobs.append(record)
        task = metering.statement(jobs)
        total = task["total"]
        self.assertEqual(
            [total[k] for k in ("requests", "input", "output", "cached", "reasoning")],
            [16, 139576, 19002, 32568, 11769],
        )
        self.assertEqual(
            (total["estimated"], total["priced"], total["unknown"]), (5, 16, 0)
        )
        self.assertEqual(total["amounts"], {"CNY": "1.523897375"})
        self.assertEqual(task["items"]["q1"]["amounts"], {"CNY": "1.24163039"})
        self.assertEqual(task["items"]["q2"]["amounts"], {"CNY": "0.282266985"})
        self.assertNotIn("ranges", json.dumps(task))
        self.assertEqual([x["requests"] for x in total["by_model"]], [9, 1, 6])
        self.assertEqual(task["items"]["q1"]["requests"], 15)
        self.assertEqual(task["items"]["q2"]["requests"], 1)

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
