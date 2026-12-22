"""Dispatch only previously verified, immutable objective formats."""

from . import datasette, python_scenarios


def matches_archived_rule(rule, expected, *, stage, spec):
    if (
        not isinstance(rule, dict)
        or not isinstance(stage, dict)
        or not isinstance(spec, dict)
    ):
        return False
    if rule.get("profile") == python_scenarios.PROFILE:
        from app.authoring.images import specification

        if not python_scenarios.matches(rule, expected):
            return False
        try:
            actual = specification(
                rule["images"][0], rule["baseline"], rule["writable"]
            )
        except (TypeError, ValueError, AttributeError):
            return False
        return (
            stage.get("public_test_profile") == python_scenarios.PROFILE
            and rule.get("task_version")
            == stage.get("task_version")
            == spec.get("task_version")
            and rule.get("images") == [spec.get("image_ref")]
            and actual.model_dump(mode="json") == spec
        )
    return (
        "profile" not in rule
        and stage.get("public_test_profile") != python_scenarios.PROFILE
        and datasette.matches_archived_rule(rule, expected)
    )


def evaluate(files, rule, image, docker_url):
    if rule.get("profile") == python_scenarios.PROFILE:
        return python_scenarios.evaluate(files, rule, image, docker_url)
    if "profile" in rule:
        raise ValueError("unsupported evaluator")
    return datasette.evaluate(files, rule, image, docker_url)
