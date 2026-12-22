"""Conservative file-level guidance before authorizing a model or runtime.

This pass never imports or builds the repository. Dependency hints do not
substitute for the three executable controls or a real trial.
"""

import re
import sys
from pathlib import PurePosixPath
from typing import Literal

from pydantic import Field

from app.authoring.draft import Strict
from app.exam_flow.types import QuestionKind
from app.grading.python_scenarios import PROFILE, PUBLIC_PATH

IMPORT = re.compile(r"^[ \t]*(?:from|import)[ \t]+([A-Za-z][A-Za-z0-9_]*)", re.M)
PYTHON_PACKAGING = {
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "poetry.lock",
    "uv.lock",
    "pipfile.lock",
}
SERVICES = {
    "docker-compose.yml",
    "compose.yaml",
    "compose.yml",
    "dockerfile",
    "docker-compose.yaml",
}


class ScopeCheck(Strict):
    kind: QuestionKind | Literal["auto"]
    files: list[str] = Field(min_length=1, max_length=200)
    writable: list[str] = Field(default_factory=list, max_length=30)


def editable(path):
    return path.endswith(".py") and not path.startswith("tests/")


def assess(kind, files, writable):
    python = sorted(p for p in files if editable(p))
    manifests = sorted(
        p for p in files if PurePosixPath(p).name.lower() in PYTHON_PACKAGING
    )
    services = sorted(p for p in files if PurePosixPath(p).name.lower() in SERVICES)
    coding = kind in ("feature_extension", "bug_fix")
    modules = {p.split("/")[0].removesuffix(".py") for p in python}
    hints = set()
    for path in python:
        hints.update(IMPORT.findall(files[path]))
    external = sorted(hints - modules - sys.stdlib_module_names)
    notes = []
    level = "supported"
    if coding:
        if not python:
            level = "draft"
            notes.append(
                "当前编程模板只支持 Python 函数或方法调用。请补充可运行的 Python 项目，或保留方案在本地继续。"
            )
        if python and not writable:
            level = "needs_input"
            notes.append("请在考生可读文件中勾选允许编辑的 Python 源文件。")
        if not set(writable) <= set(python) or len(set(writable)) != len(writable):
            level = "needs_input"
            notes.append("只有已选且非 tests/ 下的 Python 源文件可编辑。")
        if len(files) >= 200 or PUBLIC_PATH in files:
            level = "needs_input"
            notes.append("需为平台生成的 tests/test_public.py 预留路径与一个文件名额。")
        if any(p in files for p in ("tests", "unittest.py", "json.py", "importlib.py")):
            level = "needs_input"
            notes.append("已有文件可能与公开测试或标准库冲突，请缩小选择范围。")
        if external:
            if level == "supported":
                level = "needs_input"
            notes.append(
                "可能缺少模块 "
                + "、".join(external[:10])
                + "。请补选本地模块，或确认运行目标不依赖这些导入。"
            )
        if manifests or services:
            if level == "supported":
                level = "needs_input"
            notes.append(
                "发现依赖或服务配置。隔离环境不会安装依赖、拉起外部服务或连接外网。"
            )
        notes.append(
            "Python 3.12，使用 python 命令。公开测试由平台生成。私有检查在独立沙箱调用函数或方法。"
        )
    elif kind == "auto":
        notes.append(
            "可先分析只读源码。若建议编程题，还需确认可编辑文件和隔离测试条件。"
        )
    else:
        notes.append(
            "考试以只读文件为准。可运行的行为检查限无需安装第三方依赖的 Python 模块。"
        )
    return dict(
        level=level,
        template=PROFILE if coding else "read_only",
        notes=notes,
        python_files=len(python),
        dependencies=external[:24],
        manifests=manifests[:20],
        services=services[:20],
    )
