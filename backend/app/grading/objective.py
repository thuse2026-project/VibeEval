"""Dispatch only previously verified, immutable objective formats."""

from . import curated, datasette, python_scenarios


def matches_archived_rule(rule, expected, *, stage, spec):
    if (
        not isinstance(rule, dict)
        or not isinstance(stage, dict)
        or not isinstance(spec, dict)
    ):
        return False
    if rule.get("profile") in (python_scenarios.PROFILE, curated.PROFILE):
        from app.authoring.images import specification

        evaluator = curated if rule["profile"] == curated.PROFILE else python_scenarios
        if evaluator is curated and rule.get("question") != stage.get("key"):
            return False
        if not evaluator.matches(rule, expected):
            return False
        try:
            actual = specification(
                rule["images"][0], rule["baseline"], rule["writable"]
            )
        except (TypeError, ValueError, AttributeError):
            return False
        return (
            stage.get("public_test_profile") == evaluator.PROFILE
            and rule.get("task_version")
            == stage.get("task_version")
            == spec.get("task_version")
            and rule.get("images") == [spec.get("image_ref")]
            and actual.model_dump(mode="json") == spec
        )
    return (
        "profile" not in rule
        and stage.get("public_test_profile")
        not in (python_scenarios.PROFILE, curated.PROFILE)
        and datasette.matches_archived_rule(rule, expected)
    )


def evaluate(files, rule, image, docker_url):
    if rule.get("profile") == curated.PROFILE:
        return curated.evaluate(files, rule, image, docker_url)
    if rule.get("profile") == python_scenarios.PROFILE:
        return python_scenarios.evaluate(files, rule, image, docker_url)
    if "profile" in rule:
        raise ValueError("unsupported evaluator")
    return datasette.evaluate(files, rule, image, docker_url)
