"""Non-secret capabilities shared by the web service and the authoring worker.

Only adapters implemented and tested here may be enabled by an operator.
Routes and credentials are resolved separately on the worker.
"""

import json
import os
from dataclasses import dataclass

FLASH = "deepseek-flash"
PRO = "deepseek-v4-pro"
HELIUM = "gemini-helium"


@dataclass(frozen=True)
class Capability:
    name: str
    provider: str
    positioning: str
    efforts: tuple[str, ...]
    default: str
    context: int
    output: int


DEEPSEEK_EFFORTS = ("none", "low", "high", "max")
CAPABILITIES = {
    FLASH: Capability(
        "DeepSeek Flash",
        "deepseek",
        "经济 · 日常沟通与快速起草",
        DEEPSEEK_EFFORTS,
        "none",
        1_000_000,
        384_000,
    ),
    PRO: Capability(
        "DeepSeek Pro",
        "deepseek",
        "深入 · 复杂逻辑与边界核对",
        DEEPSEEK_EFFORTS,
        "high",
        1_000_000,
        384_000,
    ),
    HELIUM: Capability(
        "Gemini Helium",
        "aihubmix",
        "均衡 · 长材料与多步工具调用",
        ("minimal", "low", "medium"),
        "low",
        1_048_576,
        65_536,
    ),
}
NAMES = {key: spec.name for key, spec in CAPABILITIES.items()}
PROVIDERS = {"deepseek": "DeepSeek", "aihubmix": "AIHubMix / Google"}
EFFORT_NAMES = {
    "none": "关闭",
    "minimal": "极低",
    "low": "低",
    "medium": "中",
    "high": "高",
    "max": "最高",
}


def supported(model, effort, *, legacy=False):
    spec = CAPABILITIES.get(model)
    return bool(
        spec
        and (
            effort in spec.efforts
            or (legacy and spec.provider == "deepseek" and effort == "medium")
        )
    )


def offerings():
    """Only narrow adapter capabilities. Keep policy out of sealed proof checks."""
    configured = os.getenv("VIBEEVAL_AUTHORING_MODELS", f"{FLASH},{PRO}")
    enabled = {model.strip() for model in configured.split(",")}
    try:
        limits = json.loads(os.getenv("VIBEEVAL_AUTHORING_EFFORTS", "{}"))
    except (ValueError, RecursionError):
        return {}
    if not isinstance(limits, dict) or limits.keys() - CAPABILITIES.keys():
        return {}
    result = {}
    for model, spec in CAPABILITIES.items():
        if model not in enabled:
            continue
        efforts = spec.efforts
        if model in limits:
            if not isinstance(limits[model], list):
                continue
            efforts = tuple(e for e in efforts if e in limits[model])
        if efforts:
            result[model] = efforts
    return result


def allowed():
    return tuple(offerings())


def selectable(model, effort, *, legacy=False):
    if legacy and model in (FLASH, PRO) and effort == "medium":
        effort = "high"
    return effort in offerings().get(model, ())


def default_profile():
    # Existing installations may have explicitly set a separate technical reviewer.
    effort = os.getenv("VIBEEVAL_AUTHORING_REASONING_EFFORT", "none")
    reviewer = os.getenv("VIBEEVAL_AUTHORING_AUDIT_MODEL", FLASH)
    # Invalid operator values must not be returned verbatim through the menu.
    if not supported(FLASH, effort, legacy=True):
        effort = "unavailable"
    return dict(
        model=FLASH,
        effort="high" if effort == "medium" else effort,
        audit_model=reviewer if reviewer in (FLASH, PRO) else "unavailable",
    )


def permitted(profile):
    models = offerings()
    author, reviewer, effort = (profile[k] for k in ("model", "audit_model", "effort"))
    return (
        effort in models.get(author, ())
        and effort in models.get(reviewer, ())
        and CAPABILITIES[author].provider == CAPABILITIES[reviewer].provider
    )


def name_for(model, effort):
    name = NAMES.get(model, "未记录型号")
    if not effort or effort == "none":
        return name
    if effort == "medium" and model in (FLASH, PRO):
        return name + " · 思考 medium（按 high 执行）"
    return name + " · 思考 " + EFFORT_NAMES.get(effort, "未知")


def bound_receipt(evidence, receipt, *, reviewer=True):
    """A sealed version is checked against its own model, never today's menu."""
    profile = evidence.get("model_profile")
    if not profile:
        return receipt["model"] == FLASH and supported(
            FLASH, receipt.get("effort", "none"), legacy=True
        )
    expected = profile["audit_model" if reviewer else "model"]
    return (
        receipt["model"] == expected
        and receipt.get("effort", "none") == profile["effort"]
        and supported(expected, profile["effort"], legacy=True)
    )
