"""Usage receipts and read-only statements for a task or a single question.

A receipt belongs to a network attempt, not an event, a publication proof
or an OpenCode turn. Sealed legacy trial reports are only read as a fallback.
"""

import time
from collections import defaultdict
from decimal import Decimal, localcontext

from app.authoring import catalog, pricing
from app.exam_flow.types import digest


def _count(value):
    return value if type(value) is int and 0 <= value < 2**53 else None


def normalize(raw):
    """Whitelist counters. Never persist a vendor payload, content or thought.

    Both supported Chat Completions routes include cached reads in prompt
    tokens and reasoning in completion tokens. Native Gemini usageMetadata
    instead reports visible candidates and thoughts separately.
    """
    if not isinstance(raw, dict):
        return {}

    bad = set()

    def number(*paths):
        values = set()
        for path in paths:
            value = raw
            for key in path.split("."):
                value = value.get(key) if isinstance(value, dict) else None
            if value is not None:
                values.add(_count(value))
        if None in values or len(values) > 1:
            bad.add(paths[0])
            return None
        return values.pop() if values else None

    incoming = number("prompt_tokens", "input_tokens", "promptTokenCount")
    cached = number(
        "prompt_cache_hit_tokens",
        "prompt_tokens_details.cached_tokens",
        "input_tokens_details.cached_tokens",
        "cachedContentTokenCount",
    )
    miss = number("prompt_cache_miss_tokens")
    reasoning = number(
        "completion_tokens_details.reasoning_tokens",
        "output_tokens_details.reasoning_tokens",
        "reasoning_tokens",
        "thoughtsTokenCount",
    )
    outgoing = number("completion_tokens", "output_tokens")
    total = number("total_tokens", "totalTokenCount")
    if "candidatesTokenCount" in raw:
        candidates = number("candidatesTokenCount")
        if candidates is not None and (
            reasoning is not None
            or (incoming is not None and total == incoming + candidates)
        ):
            outgoing = candidates + (reasoning or 0)
    if incoming is not None:
        if {"prompt_cache_hit_tokens", "prompt_cache_miss_tokens"} & bad:
            cached = miss = None
        if cached is None and miss is not None and 0 <= miss <= incoming:
            cached = incoming - miss
        if cached is not None and (
            cached > incoming or (miss is not None and cached + miss != incoming)
        ):
            cached = None
        miss = incoming - cached if cached is not None else None
    if outgoing is not None and (
        {
            "total_tokens",
            "completion_tokens_details.reasoning_tokens",
            "completion_tokens",
        }
        & bad
        or (reasoning is not None and reasoning > outgoing)
        or (incoming is not None and total is not None and incoming + outgoing != total)
    ):
        outgoing = None
    counters = dict(
        prompt_tokens=incoming,
        completion_tokens=outgoing,
        prompt_cache_hit_tokens=cached,
        prompt_cache_miss_tokens=miss,
        reasoning_tokens=reasoning,
    )
    return {k: v for k, v in counters.items() if v is not None}


PHASES = {
    "plan": "需求沟通",
    "draft": "起草",
    "verify": "验证",
    "review": "独立审核",
    "revise": "修订",
    "discuss": "出稿后交流",
    "trial": "隔离试考 · 答卷评分",
    "process": "隔离试考 · 过程评分",
    "other": "其他",
}


REVISION_MARKERS = (
    "question",
    "questions",
    "continue_review",
    "feedback_for_revision",
    "revising",
)


def stage(action, step, checkpoint):
    role = (step or "").partition("_repair")[0]
    if role in ("preliminary", "final", "reconcile") or role.startswith("audit"):
        return "review"
    if action == "validate" or role in ("solve", "blind"):
        return "verify"
    if action == "draft" and (
        any(checkpoint.get(key) for key in REVISION_MARKERS)
        or (checkpoint.get("cycle") or 0) > 1
    ):
        return "revise"
    return action if action in PHASES else "other"


def calls_for(jobs):
    """Reconnect legacy trial attempts by submission, across resume/approval copies."""
    seen, trials = set(), {}
    for job in jobs:
        for index, call in enumerate(job.calls):
            key = call.get("id") or (job.id, index)
            if key in seen:
                continue
            seen.add(key)
            row = dict(call, item=job.item_key, revision=job.revision)
            if row.get("mismatch"):
                # A requested model is not evidence of a returned one.
                row.update(rate=None, model=None, effort=None)
            if not row.get("phase"):
                row["phase"] = stage(
                    job.action, call.get("role"), getattr(job, "checkpoint", {})
                )
            if row.get("submission"):
                trials[(job.item_key, row["submission"])] = None
            if "closed_at" not in row and not row.get("actual"):
                row["pending"] = job.status == "running" and job.attempts == row.get(
                    "attempt"
                )
            yield row
        if job.action == "release":
            reports = (
                job.trials if hasattr(job, "trials") else job.checkpoint.get("trials")
            )
            for report in reports or []:
                sid = report.get("submission_id") or report.get("receipt")
                if sid:
                    trials.setdefault((job.item_key, sid), (job.revision, report))
    for (item, _), data in trials.items():
        if data is None:
            continue
        revision, report = data
        for attempt in report.get("attempts") or []:
            yield dict(
                item=item,
                revision=revision,
                phase="trial",
                actual=normalize(attempt),
                legacy=True,
            )
        if report.get("process") is not None:
            # This proves a score existed, but no number of HTTP attempts.
            yield dict(item=item, revision=revision, phase="process", legacy_gap=True)


def summary(rows):
    totals = defaultdict(Decimal)
    counters = dict(
        requests=0,
        input=0,
        output=0,
        cached=0,
        reasoning=0,
        missing_input=0,
        missing_output=0,
        missing_cache=0,
        missing_reasoning=0,
        pending=0,
        unknown=0,
        estimated=0,
        unpriced=0,
        priced=0,
        gaps=0,
        reserved_input=0,
        reserved_output=0,
        unresolved_input=0,
        unresolved_output=0,
    )
    with localcontext() as ctx:
        ctx.prec = 64
        for row in rows:
            if row.get("legacy_gap"):
                counters["gaps"] += 1
                continue
            counters["requests"] += 1
            used = row.get("actual") or {}
            counters["input"] += used.get("prompt_tokens", 0)
            counters["output"] += used.get("completion_tokens", 0)
            counters["cached"] += used.get("prompt_cache_hit_tokens", 0)
            counters["reasoning"] += used.get("reasoning_tokens", 0)
            if row.get("pending"):
                counters["pending"] += 1
                counters["reserved_input"] += row.get("prompt_tokens", 0)
                counters["reserved_output"] += row.get("completion_tokens", 0)
                continue
            # The existing authoring safety limit still holds a missing
            # counter at its maximum after an interrupted or failed call.
            # Trial requests have separate limits. Neither is money spent.
            if not row.get("submission"):
                if "prompt_tokens" not in used:
                    counters["unresolved_input"] += row.get("prompt_tokens", 0)
                if "completion_tokens" not in used:
                    counters["unresolved_output"] += row.get("completion_tokens", 0)
            counters["missing_input"] += int("prompt_tokens" not in used)
            counters["missing_output"] += int("completion_tokens" not in used)
            if "prompt_cache_hit_tokens" not in used:
                counters["missing_cache"] += 1
            if "reasoning_tokens" not in used and row.get("effort") != "none":
                counters["missing_reasoning"] += 1
            if row.get("mismatch"):
                counters["unknown"] += 1
                continue
            rate = row.get("rate") or {}
            fee, estimated = pricing.quote(used, rate.get("platform"))
            if fee is not None:
                totals[rate["currency"]] += fee
                counters["priced"] += 1
                counters["estimated"] += int(estimated)
            elif (
                not rate.get("platform")
                and "prompt_tokens" in used
                and "completion_tokens" in used
            ):
                counters["unpriced"] += 1
            else:
                counters["unknown"] += 1
    return dict(
        **counters,
        amounts={k: pricing.decimal_text(v) for k, v in sorted(totals.items())},
    )


def overview(rows):
    """One independent aggregation per model, including every task phase."""
    models = defaultdict(list)
    for row in rows:
        name = catalog.NAMES.get(row.get("model"), "型号未确认")
        models[name].append(row)
    return dict(
        **summary(rows),
        by_model=[
            dict(model=name, **summary(group)) for name, group in sorted(models.items())
        ],
    )


def statement(jobs):
    rows = list(calls_for(jobs))
    per_item, groups = defaultdict(list), defaultdict(list)
    for row in rows:
        per_item[row["item"]].append(row)
        rate = pricing.public_rate(row.get("rate"))
        model, effort = row.get("model"), row.get("effort")
        key = (row["item"], row["phase"], model, effort, digest(rate))
        groups[key].append(row)
    details = []
    for (item, phase, model, effort, _), group in groups.items():
        versions = defaultdict(list)
        for call in group:
            versions[call["revision"]].append(call)
        details.append(
            dict(
                item=item,
                phase=phase,
                label=PHASES[phase],
                model=catalog.NAMES.get(model, "型号未确认"),
                effort=(
                    "高"
                    if effort == "medium" and model in (catalog.FLASH, catalog.PRO)
                    else catalog.EFFORT_NAMES.get(effort)
                ),
                first_at=min((c["at"] for c in group if c.get("at")), default=None),
                rate=pricing.public_rate(group[0].get("rate")),
                revisions=[
                    dict(revision=version, **summary(calls))
                    for version, calls in sorted(versions.items())
                ],
                **summary(group),
            )
        )
    details.sort(key=lambda d: (d["item"], list(PHASES).index(d["phase"]), d["model"]))
    return dict(
        # A cancelled stream can still deliver its terminal usage fragment.
        settling=any(
            row.get("id")
            and not row.get("closed_at")
            and row.get("at", 0) > time.time() - 180
            for row in rows
        ),
        total=overview(rows),
        items={k: overview(v) for k, v in per_item.items()},
        details=details,
    )
