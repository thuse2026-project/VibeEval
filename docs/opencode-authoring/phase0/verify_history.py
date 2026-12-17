"""Opt-in lab controls for fixed upstream TinyDB snapshots, never user code.

Read blobs from a bare repository without checkout. Each run receives just one
source tree, a fixed observation program, and no oracle, model or DB credentials.
Only the parent process compares observations. Not a grading endpoint.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

OLD = "00641c7f981fe63d19a05a07726c0a09eaa9e417"
FIX = "74ab5f770e819570f5071f6642a7610054868536"
PILOT = "edff96aeb2616402e9489d46e90a592c05565621"
ROOT = Path(__file__).resolve().parents[3]

# The only files sent to the sandbox are the package itself. No Git metadata,
# upstream tests, fix, or alternative implementation is mounted alongside it.
BOOT = r"""
import json, os, sys
from pathlib import Path
assert os.getuid() == 1000 and not Path('/workspace').exists()
root = Path('/tmp/input')
(root/'tinydb').mkdir(parents=True)
for name, text in json.load(sys.stdin).items():
    (root/name).write_bytes(text.encode())
sys.path.insert(0, str(root))
import tinydb
from tinydb import TinyDB
from tinydb.table import Document
from tinydb.storages import MemoryStorage
assert Path(tinydb.__file__).is_relative_to(root)
"""

HISTORY = r"""
def broken():
    yield {}
    yield {}
    raise ValueError('end')

rows = []
for kind in ('generator','duplicate','invalid','existing','single-json','batch-json'):
    if kind.endswith('json'):
        db = TinyDB('/tmp/' + kind + '.json')
        db.drop_tables()
    else:
        db = TinyDB(storage=MemoryStorage)
    t = db.table('test')
    if kind == 'existing':
        t.insert_multiple([{},{}])
    try:
        if kind == 'single-json':
            t.insert({'value': {1}})
        elif kind == 'batch-json':
            t.insert_multiple([{}, {'value': {1}}])
        elif kind == 'generator':
            t.insert_multiple(broken())
        elif kind == 'duplicate':
            t.insert_multiple([{}, Document({}, doc_id=1)])
        else:
            t.insert_multiple([{}, None])
    except (ValueError, TypeError) as exc:
        rows.append([type(exc).__name__, [d.doc_id for d in t.all()], t.insert({})])
    else:
        raise AssertionError('expected exception')
    db.close()
db = TinyDB(storage=MemoryStorage)
normal = db.insert_multiple([{}, Document({}, doc_id=8), {}])
print(json.dumps([rows, normal]))
"""

# Lab-only feature contract: preview IDs without mutating a MemoryStorage table.
# These are hand-written controls, not model patches or production extensions.
REFERENCE = """
    def preview_ids(self, batch):
        import copy
        duplicate = copy.copy(self)
        duplicate._storage = copy.deepcopy(self._storage)
        duplicate._query_cache = copy.deepcopy(self._query_cache)
        return duplicate.insert_multiple(batch)
"""
PARTIAL = """
    def preview_ids(self, batch):
        return list(range(1, len(batch) + 1))
"""
FEATURE = r"""
out = []
for seed, batch in (([], []), ([], [{},{}]), ([{}],[{}]),
                    ([], [{},Document({},doc_id=8),{}]), ([], [{},None])):
    db = TinyDB(storage=MemoryStorage)
    t = db.table('test')
    if seed: t.insert_multiple(seed)
    try:
        preview = t.preview_ids(batch)
    except (ValueError,AttributeError) as exc:
        preview = type(exc).__name__
    out.append([preview,len(t),t.insert({})])
print(json.dumps(out))
"""


def source(repo, commit):
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-replace-objects", "--git-dir", str(repo), *args]
        )

    if git("rev-parse", FIX + "^").decode().strip() != OLD:
        raise ValueError("history does not match the recorded parent")
    tree = {}
    for item in git("ls-tree", "-r", commit, "tinydb/").decode().splitlines():
        meta, name = item.split("\t")
        mode, kind, blob = meta.split()
        if (
            mode != "100644"
            or kind != "blob"
            or not re.fullmatch(r"tinydb/(?:[a-z_]+\.py|py\.typed)", name)
        ):
            raise ValueError("unrecognized snapshot entry")
        tree[name] = git("cat-file", "blob", blob).decode()
    if not tree:
        raise ValueError("empty snapshot")
    return tree


def run(image, tree, script, label):
    payload = json.dumps(tree, sort_keys=True).encode()
    # No bind mounts or inherited environment. The Docker socket remains host-side.
    cmd = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--runtime=runsc",
        "--network=none",
        "--read-only",
        "--user=1000:1000",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--tmpfs=/tmp:rw,noexec,nosuid,size=64m",
        "--pids-limit=64",
        "--memory=512m",
        "--cpus=0.5",
        image,
        "python",
        "-I",
        "-B",
        "-c",
        BOOT + script,
    ]
    raw = subprocess.run(
        cmd, input=payload, stdout=subprocess.PIPE, timeout=45, check=True
    ).stdout
    if len(raw) > 8192:
        raise ValueError("unexpected output size")
    result = json.loads(raw)
    print(label, hashlib.sha256(payload).hexdigest(), result, flush=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--git-dir", type=Path, required=True)
    parser.add_argument(
        "--image", required=True, help="Pinned, source-free Python 3.12 image"
    )
    args = parser.parse_args()
    if (
        not __debug__
        or os.getenv("VIBEEVAL_PHASE0_LIVE") != "1"
        or not re.fullmatch("sha256:[0-9a-f]{64}", args.image)
    ):
        sys.exit("requires isolated Docker, a pinned image and enabled assertions")
    old = source(args.git_dir, OLD)
    fixed = source(args.git_dir, FIX)
    pilot = source(args.git_dir, PILOT)
    package = ROOT / "problems/tinydb-pilot-v1/01-explore/repository"
    assert all(
        (package / path).read_bytes().replace(b"\r\n", b"\n") == data.encode()
        for path, data in pilot.items()
    )
    assert set(old) == set(fixed)
    assert [p for p in old if old[p] != fixed[p]] == ["tinydb/table.py"]
    # A deliberately incomplete control only handles failures in insert_multiple.
    partial = dict(old)
    entry = "    def insert_multiple("
    assert partial["tinydb/table.py"].count(entry) == 1
    partial["tinydb/table.py"] = partial["tinydb/table.py"].replace(
        entry,
        """
    def insert_multiple(self, documents):
        try:
            return self._batch(documents)
        except ValueError:
            self._next_id = None
            raise

    def _batch(""",
    )
    for label, tree, expected in (
        ("parent", old, [3, 2, 2, 4, 2, 3]),
        ("partial", partial, [1, 1, 1, 3, 2, 3]),
        ("fixed", fixed, [1, 1, 1, 3, 1, 1]),
    ):
        rows, normal = run(args.image, tree, HISTORY, label)
        assert normal == [1, 8, 9]
        assert rows == [
            ["ValueError" if i < 4 else "TypeError", [1, 2] if i == 3 else [], value]
            for i, value in enumerate(expected)
        ]
    wanted = [
        [[], 0, 1],
        [[1, 2], 0, 1],
        [[2], 1, 2],
        [[1, 8, 9], 0, 1],
        ["ValueError", 0, 1],
    ]
    for label, patch, matches in (
        ("baseline", "", [False] * 5),
        ("naive", PARTIAL, [True, True, False, False, False]),
        ("reference", REFERENCE, [True] * 5),
    ):
        tree = dict(pilot)
        assert tree["tinydb/table.py"].count(entry) == 1
        if patch:
            tree["tinydb/table.py"] = tree["tinydb/table.py"].replace(
                entry, patch + "\n" + entry
            )
        out = run(args.image, tree, FEATURE, label)
        assert [a == b for a, b in zip(out, wanted, strict=True)] == matches
    print("Independent behavior controls passed")


if __name__ == "__main__":
    main()
