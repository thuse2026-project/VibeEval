"""Per-request rate snapshots. Money is decimal text all the way to the UI.

The upstream amount is an estimate from published token prices, never an
account statement. Neither it nor the margin is part of the browser payload.
"""

import os
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.authoring import catalog

DEFAULT = Path(__file__).with_name("reference_rates.json")
BEIJING = timezone(timedelta(hours=8))
Number = Annotated[Decimal, Field(ge=0, max_digits=15, decimal_places=10)]
Currency = Annotated[str, Field(pattern="^[A-Z]{3}$")]


class Price(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    input: Number
    cached: Number
    output: Number


class Tariff(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: Currency
    standard: Price
    peak: Price | None = None


class RateCard(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    version: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,60}$")
    currency: Currency
    markup: Number
    exchange: dict[Currency, Number]
    peak_calendar: dict[str, list[str]]
    models: dict[str, Tariff]

    @model_validator(mode="after")
    def validate_card(self):
        if self.exchange.get(self.currency) != 1 or any(
            not fx for fx in self.exchange.values()
        ):
            raise ValueError("invalid exchange rates")
        for year, holidays in self.peak_calendar.items():
            for holiday in holidays:
                date.fromisoformat(f"{year}-{holiday}")
        return self


@lru_cache(maxsize=4)
def _load(path, modified_ns):
    return RateCard.model_validate_json(path.read_bytes())


def rates():
    # A malformed or missing tariff must not break authoring, invent a zero
    # price or silently revert to old commercial assumptions.
    try:
        path = Path(os.getenv("VIBEEVAL_AUTHORING_RATE_FILE") or DEFAULT)
        return _load(path, path.stat().st_mtime_ns)
    except (OSError, ValueError):
        return None


def decimal_text(value):
    number = format(value, "f")
    return number.rstrip("0").rstrip(".") if "." in number else number


def period_for(card, tariff, at):
    if tariff.peak is None:
        return "standard"
    now = datetime.fromtimestamp(at, BEIJING)
    if now.weekday() >= 5 or not (9 <= now.hour < 12 or 14 <= now.hour < 18):
        return "off_peak"
    holidays = card.peak_calendar.get(str(now.year))
    if holidays is None:
        return None
    return "off_peak" if now.strftime("%m-%d") in holidays else "peak"


def snapshot(model, at, card):
    tariff = card and card.models.get(model)
    if not tariff:
        return None
    period = period_for(card, tariff, at)
    if not period:
        return None
    base = tariff.peak if period == "peak" else tariff.standard
    fx = card.exchange.get(tariff.currency)
    with localcontext() as ctx:
        ctx.prec = 64
        platform = (
            {
                k: decimal_text(price * fx * (1 + card.markup))
                for k, price in base.model_dump().items()
            }
            if fx
            else None
        )
    return dict(
        version=card.version,
        period=period,
        at=at,
        upstream_currency=tariff.currency,
        upstream=base.model_dump(mode="json"),
        exchange=str(fx) if fx else None,
        markup=str(card.markup),
        currency=card.currency,
        platform=platform,
    )


def public_rate(rate):
    if not rate or not rate["platform"]:
        return None
    return {k: rate[k] for k in ("currency", "period", "version", "platform")}


def menu(at=None):
    at = int(time.time()) if at is None else at
    card = rates()
    options = []
    for model, efforts in catalog.offerings().items():
        spec = catalog.CAPABILITIES[model]
        options.append(
            dict(
                model=model,
                name=spec.name,
                provider=spec.provider,
                channel=catalog.PROVIDERS[spec.provider],
                positioning=spec.positioning,
                default_effort=spec.default if spec.default in efforts else efforts[0],
                efforts=[dict(id=v, label=catalog.EFFORT_NAMES[v]) for v in efforts],
                rate=public_rate(snapshot(model, at, card)),
            )
        )
    grader = os.getenv("LLM_MODEL")
    effort = os.getenv("VIBEEVAL_GRADING_REASONING_EFFORT", "high")
    return dict(
        options=options,
        at=at,
        currency=card.currency if card else None,
        grader=(
            dict(
                model=grader,
                name=catalog.NAMES[grader],
                effort=effort,
                rate=public_rate(snapshot(grader, at, card)),
            )
            if grader in catalog.NAMES and catalog.supported(grader, effort)
            else None
        ),
    )


def amount(actual, unit):
    """Never charge the reservation. Cache and reasoning are subsets."""
    if not unit or not actual:
        return None
    incoming = actual.get("prompt_tokens")
    outgoing = actual.get("completion_tokens")
    cached = actual.get("prompt_cache_hit_tokens")
    if incoming is None or outgoing is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 64
        full, hit, output = (Decimal(unit[k]) for k in ("input", "cached", "output"))
        if cached is None:
            if full != hit and incoming:
                return None
            cached = 0
        if not 0 <= cached <= incoming or outgoing < 0:
            return None
        return (
            (incoming - cached) * full + cached * hit + outgoing * output
        ) / 1_000_000


def quote(actual, unit):
    """One reference figure. Missing cache data never becomes a reported hit.

    Inputs and outputs must be observed. Use the more expensive input price
    only if the cache split is absent and the two unit prices actually differ.
    Platform snapshots already include exchange and markup.
    """
    exact = amount(actual, unit)
    if exact is not None:
        return exact, False
    if not unit or not actual or actual.get("prompt_cache_hit_tokens") is not None:
        return None, False
    if not actual.get("prompt_tokens") or actual.get("completion_tokens") is None:
        return None, False
    higher = max(Decimal(unit["input"]), Decimal(unit["cached"]))
    conservative = dict(unit, input=higher, cached=higher)
    return amount(actual, conservative), True


def costs(call):
    """Conservative upstream and platform estimates, in their own currencies."""
    if call.get("mismatch"):
        return None, None
    rate = call.get("rate") or {}
    return (
        quote(call.get("actual"), rate.get("upstream"))[0],
        quote(call.get("actual"), rate.get("platform"))[0],
    )
