"""Check only the trusted campus fixtures, in separate temporary projects."""
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SOURCES = HERE.parents[1] / "problems/campus-r2"
# The expected failures must identify specific behaviours, not just a count.
FAILURES = {
    "library-route": set(), "course-plan": set(), "shuttle-feed": set(),
    "library-audit": {"grace", "sum"}, "course-audit": {"zero", "tie"},
    "shuttle-audit": {"count", "fifo"},
    "library-notices": {"window", "expired", "order", "zero", "empty", "isolation", "validate"},
    "course-rounds": {"rounds", "priority", "ranks", "once", "empty", "stable", "invalid"},
    "shuttle-next": {"midnight", "closure", "now", "bound", "lines", "iterators", "validation"},
    "library-transfer": {"add", "atomic", "after_failure", "reverse"},
    "course-clashes": {"weeks", "earlier", "contains", "plan"},
    "shuttle-fare": {"edge", "anchor", "repeat", "cards", "day"},
    "canteen-cart": set(),
    "meet-timer": set(),
    "press-history": set(),
    "lost-index": set(),
    "maker-cache": set(),
    "canteen-audit": {"quantity", "limit"},
    "meet-audit": {"best", "rank"},
    "press-audit": {"fill", "expiry"},
    "lost-audit": {"site", "last"},
    "maker-audit": {"ceil", "add"},
    "canteen-pickup": {"batches", "ready", "fifo", "oversized", "empty", "iteration", "capacity"},
    "meet-relay": {"eligible", "tie", "optimal", "distinct", "missing", "lexical", "inputs"},
    "press-wrap": {"spacing", "tail", "paragraphs", "exact", "unicode", "iterator", "width"},
    "lost-match": {"ratio", "eligible", "normalize", "bounds", "precision", "iterators", "limit"},
    "maker-cut": {"kerf", "ordering", "first", "saw", "invalid", "iterator", "tight"},
    "canteen-refund": {"balance", "scope", "retry", "multi"},
    "meet-result": {"cancel", "missing", "extra", "teams"},
    "press-feed": {"same_day", "last", "walk", "deleted", "duplicates"},
    "lost-bins": {"separate", "outside", "same_name", "old", "unknown"},
    "maker-power": {"machine", "reset", "repeated", "mixed"},
}

RUNNER = """
import json, sys, unittest
from pathlib import Path
root = Path.cwd()
sys.path.insert(0, str(root / 'tests'))
suite = unittest.defaultTestLoader.discover(str(root / 'tests'))
result = unittest.TestResult()
suite.run(result)
bad = {t._testMethodName.removeprefix('test_'): e.splitlines()[-1]
       for t,e in result.errors + result.failures}
print(json.dumps([result.testsRun, bad, len(result.skipped)]))
"""


def verify(key, reference=False):
    public = SOURCES / key
    private = HERE / key
    coding = (public / "tests/test_public.py").is_file()
    src = private / "reference" if reference else public / "src"
    with TemporaryDirectory() as work:
        root = Path(work)
        (root / "src").mkdir()
        (root / "tests").mkdir()
        for f in src.glob("*.py"):
            shutil.copyfile(f, root / "src" / f.name)
        if coding:
            shutil.copyfile(public / "tests/test_public.py", root / "tests/test_public.py")
        shutil.copyfile(private / "test_private.py", root / "tests/test_private.py")
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", RUNNER], cwd=root, timeout=15,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if result.returncode:
            raise RuntimeError(f"{key}: {result.stderr}")
        count, failed, skipped = json.loads(result.stdout)
        expected = set() if reference else FAILURES[key]
        total = 7 if coding else (3 if key.endswith("-audit") else 5)
        if count != total or set(failed) != expected or skipped:
            raise RuntimeError(f"{key} reference={reference} count={count} failed={failed}")
        return f"{count-len(failed)}/{count}"


if __name__ == "__main__":
    print("Python", sys.version.split()[0])
    sources = {f.parent.name for f in SOURCES.glob("*/src")}
    private = {f.parent.name for f in HERE.glob("*/test_private.py")}
    if sources != FAILURES.keys() or private != FAILURES.keys():
        raise RuntimeError("Sources, private checks and expected results must cover the same tasks")
    for key in FAILURES:
        baseline = verify(key)
        reference = verify(key, True) if FAILURES[key] else "reading"
        print(key, baseline, reference)
