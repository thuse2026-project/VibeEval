"""Compare trusted upstream, repair and window fixtures in separate processes."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1] / "problems/python-debug-01"
ORIGINAL = PROJECT / "src/booking.py"
REFERENCE = HERE.parent / "python-debug-01/reference/booking.py"


def verify(kind, fixed, expected_total, expected_failures):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "src").mkdir()
        (root / "tests").mkdir()
        module = root / "src/booking.py"
        if kind == "window":
            public = HERE / "window_public.py"
            if fixed:
                shutil.copy(ORIGINAL, root / "src/base_booking.py")
                reference = (HERE / "window_reference.py").read_text(encoding="utf-8")
                module.write_text(
                    reference.replace("from booking import", "from base_booking import"),
                    encoding="utf-8",
                )
            else:
                shutil.copy(ORIGINAL, module)
        else:
            public = PROJECT / "tests/test_public.py"
            shutil.copy(REFERENCE if fixed else ORIGINAL, module)
        shutil.copy(public, root / "tests/test_public.py")
        shutil.copy(HERE / "checks.py", root / "tests/checks.py")
        suite = "WindowPrivate" if kind == "window" else "RepairPrivate"
        result = subprocess.run(
            [sys.executable, "-m", "unittest", "-v", "test_public", "checks." + suite],
            cwd=root / "tests",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "PYTHONUTF8": "1"},
            timeout=30,
        )
        log = result.stderr
        count = log.count(" ... FAIL") + log.count(" ... ERROR")
        if (f"Ran {expected_total} tests" not in log or count != expected_failures
                or result.returncode != int(bool(expected_failures))):
            raise RuntimeError(log)
        print(kind, "reference" if fixed else "baseline", expected_total - count, "/", expected_total)


if __name__ == "__main__":
    verify("window", False, 7, 7)
    verify("window", True, 7, 0)
    verify("repair", False, 12, 4)
    verify("repair", True, 12, 0)
