"""Read the public file list and questions of the TinyDB pilot release."""

import re

from app.exam_flow.types import PublicQuestion

REPORT_FIELDS = ("location", "trigger", "actual", "expected", "cause")


def repository_files(release, folder):
    prefix = folder + "/repository/"
    return {
        path.removeprefix(folder + "/"): sha
        for path, sha in release["files"].items()
        if path.startswith(prefix)
    }


def text_question(key, title, body):
    return PublicQuestion(
        id=key,
        title=title,
        body=body,
        answer_schema={"type": "string", "maxLength": 1500},
    )


def understanding_questions(source):
    questions = [
        text_question("q" + number, title, body.strip())
        for number, title, body in re.findall(
            r"^## Q(\d+)：(.*?)（20 分）\n(.*?)(?=^## |\Z)", source, re.M | re.S
        )
    ]
    if [q.id for q in questions] != [f"q{i}" for i in range(1, 6)]:
        raise ValueError("invalid TinyDB question package")
    return questions


def review_question(source):
    return PublicQuestion(
        id="findings",
        title="独立代码审阅",
        body=source.replace("在 FINDINGS.md", "在审阅报告中"),
        answer_schema={
            "type": "object",
            "properties": {
                "conclusion": {"enum": ["found", "none", "undecided"]},
                "reports": {
                    "type": "array",
                    "maxItems": 5,
                    "items": {
                        "type": "object",
                        "properties": {k: {"type": "string"} for k in REPORT_FIELDS},
                        "required": list(REPORT_FIELDS),
                        "additionalProperties": False,
                    },
                    "x-maxCharactersPerReport": 1200,
                },
            },
            "required": ["conclusion", "reports"],
            "additionalProperties": False,
        },
    )
