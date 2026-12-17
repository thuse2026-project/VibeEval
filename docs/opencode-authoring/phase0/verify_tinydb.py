"""Check concrete claims in both probes against the bundled TinyDB source only."""

import hashlib
import json
import sys
from pathlib import Path


def check():
    root = Path(__file__).resolve().parents[3]
    release = json.loads(
        (root / "maintainer/tinydb-pilot/package-manifest-v1.json").read_bytes()
    )
    assert release["source_commit"] == "edff96aeb2616402e9489d46e90a592c05565621"
    package = root / "problems/tinydb-pilot-v1"
    for name, sha in release["files"].items():
        if name.startswith("01-explore/repository/"):
            data = (package / name).read_bytes().replace(b"\r\n", b"\n")
            assert hashlib.sha256(data).hexdigest() == sha, name
    repo = package / "01-explore/repository"
    sys.path.insert(0, str(repo))
    import tinydb
    from tinydb import Query, TinyDB
    from tinydb.storages import MemoryStorage
    from tinydb.table import Document

    assert Path(tinydb.__file__).resolve().is_relative_to(repo)
    db = TinyDB(storage=MemoryStorage)
    table = db.table("identifiers")
    assert [table.insert({}), table.insert({}), table._next_id] == [1, 2, 3]
    table.remove(doc_ids=[2])
    assert table.insert({}) == 3
    assert table.insert(Document({}, doc_id=8)) == 8 and table._next_id is None
    assert table.insert({}) == 9
    try:
        table.insert(Document({"new": True}, doc_id=8))
    except ValueError:
        assert table._next_id is None and table.get(doc_id=8) == {}
    else:
        raise AssertionError("duplicate accepted")
    assert set(db.storage.read()["identifiers"]) == {"1", "3", "8", "9"}
    table.truncate()
    assert table._next_id is None and table.insert({}) == 1
    print("IDs, removal, explicit insert, duplicate rejection, truncate passed")

    class CountingStorage(MemoryStorage):
        writes = 0

        def write(self, data):
            self.writes += 1
            super().write(data)

    # Each scenario uses a new database. A retry, however, must be on the
    # same instance: _next_id can advance even if the storage write did not.
    for batch, ids, next_id in (
        ([{}, {}, {}], [1, 2, 3], 4),
        ([{}, Document({}, doc_id=8), {}], [1, 8, 9], 10),
    ):
        fresh = TinyDB(storage=CountingStorage)
        target = fresh.table("test")
        assert target.insert_multiple(batch) == ids
        assert target._next_id == next_id and fresh.storage.writes == 1
        assert fresh.storage.read() == {"test": {str(i): {} for i in ids}}
    for batch, message, next_id, retry in (
        ([{}, None], "Document is not a Mapping", 2, 2),
        (
            [Document({}, doc_id=8), Document({}, doc_id=8)],
            "Document with ID 8 already exists",
            None,
            1,
        ),
    ):
        fresh = TinyDB(storage=CountingStorage)
        target = fresh.table("test")
        try:
            target.insert_multiple(batch)
        except ValueError as error:
            assert str(error) == message
        else:
            raise AssertionError("invalid batch accepted")
        assert fresh.storage.writes == 0 and fresh.storage.read() is None
        assert target._next_id == next_id
        assert target.insert_multiple([{}]) == [retry]
        assert fresh.storage.writes == 1
        assert fresh.storage.read() == {"test": {str(retry): {}}}
        print(message, "no write, next", next_id, "same-table retry", retry)

    def condition(doc):
        calls.append(1)
        return True

    table = db.table("aliases")
    table.insert({"tags": []})
    for allowed in (True, False):
        table.clear_cache()
        calls = []
        if not allowed:
            condition.is_cacheable = lambda: False
        first, second = table.search(condition), table.search(condition)
        assert len(calls) == (1 if allowed else 2)
        assert first is not second and (first[0] is second[0]) == allowed

    query = Query().tags.exists()
    first = table.search(query)
    doc, first[0] = first[0], None
    second = table.search(query)
    doc["tags"].append("changed")
    third = table.search(query)
    assert first[0] is None and second[0] is doc is third[0]
    assert third[0]["tags"] == ["changed"]
    table.insert({"unrelated": True})
    assert len(table._query_cache) == 0
    print("Cacheability, shallow copies and invalidation passed")

    table = db.table("lru", cache_size=2)
    queries = {key: Query().key == key for key in "ABC"}
    names = {v: k for k, v in queries.items()}
    hits, states = [], []
    for index, key in enumerate("ABACBA", start=1):
        if queries[key] in table._query_cache:
            hits.append(index)
        table.search(queries[key])
        states.append("".join(names[q] for q in table._query_cache.lru))
    assert hits == [3] and states == ["A", "AB", "BA", "AC", "CB", "BA"]
    print("ABACBA hits", hits, "oldest to newest", states)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions to run the probe")
    check()
