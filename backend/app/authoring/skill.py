"""One platform-owned Skill, shared with the legacy ZIP download."""

import hashlib
from pathlib import Path

from app.exam_flow.types import digest

SKILL = (
    Path(__file__).resolve().parents[3] / ".agents/skills/vibeeval-question-authoring"
)
KIT_FILES = (
    "SKILL.md",
    "assets/QUESTION.md",
    "references/required-information.md",
    "references/authoring-task.md",
    "scripts/pack_question.py",
)


def skill_files():
    return {
        name: (SKILL / name).read_bytes().replace(b"\r\n", b"\n") for name in KIT_FILES
    }


def skill_digest():
    return digest(
        {name: hashlib.sha256(data).hexdigest() for name, data in skill_files().items()}
    )
