"""Occurrence identity and durable context across rescans, rotations and restarts."""
import json
import sqlite3

import pytest

from test_log_triage import db, keeper_mod, rules_mod, tailer_mod, part_name, store, write_lines, _old_schema_db


def capture_error(value):
    return {"kind": "capture_error", "data": {"reason": str(value)}}


def reader(store, roots, before=200, after=40):
    return tailer_mod.Tailer(roots, store, sink=keeper_mod.RuleSink(
        store, rules_mod.load_rules(), before=before, after=after))


def positions(store):
    return [tuple(r) for r in store.connection.execute(
        "SELECT part, line_no, seed FROM kept ORDER BY part,line_no")]


def test_equal_bytes_have_independent_occurrences_even_in_same_named_builds(tmp_path, store):
    roots = [tmp_path / site / "Build" / "collector/runtime/captures" for site in ("one", "two")]
    for root in roots:
        root.mkdir(parents=True)
        write_lines(root, 1, [capture_error("same"), capture_error("same")])
    reader(store, roots).read_new()
    assert len(positions(store)) == 4
    assert len({p for p, _, _ in positions(store)}) == 2
    assert all(seed for _, _, seed in positions(store))
    first = store.episode(store.seeds()['items'][0]['id'], before=20, after=20, table='kept')
    assert len({row['part'] for row in first['records']}) == 1
    reader(store, roots[::-1]).read_new(rescan=True)
    assert store.counter("errors_found") == 4


def test_each_hit_keeps_its_whole_window(tmp_path, store):
    rows = [{"kind": "normal", "i": n} for n in range(141)]
    rows[0], rows[100] = capture_error(0), capture_error(100)
    write_lines(tmp_path, 1, rows)
    reader(store, tmp_path).read_new()
    assert [n for _, n, seed in positions(store) if seed] == [0, 100]
    assert len(positions(store)) == 141
    seed = store.seeds()['items'][0]['id']
    assert [r['line_no'] for r in store.episode(seed, before=1, after=1, table='kept')['records']] == [99, 100, 101]


def test_following_context_survives_restart_raw_expiry_and_rotation(tmp_path):
    path = tmp_path / "store.db"
    write_lines(tmp_path, 1, [capture_error(1)])
    with db.TriageDB(path, raw_seconds=0) as database:
        reader(database, tmp_path, before=0, after=2).read_new()
        database.expire_raw()
    write_lines(tmp_path, 2, [{"kind":"next"}, {"kind":"next"}, {"kind":"later"}])
    with db.TriageDB(path) as database:
        reader(database, tmp_path, before=0, after=2).read_new()
        assert len(positions(database)) == 3
        records = database.kept_context(1, before=0, after=2)["records"]
        assert [row["kind"] for row in records] == ["capture_error", "next", "next"]


def test_raw_search_and_oversized_complete_line(tmp_path, store, monkeypatch):
    monkeypatch.setattr(tailer_mod, "MAX_LINE_BYTES", 80)
    part = tmp_path / part_name(1)
    part.write_bytes(b'{"huge":"' + b'x' * 160)
    tail = reader(store, tmp_path)
    assert tail.read_new() == (0, 0)
    with part.open("ab") as stream:
        stream.write(b'"}\n' + json.dumps(capture_error("after")).encode() + b'\n')
    tail.read_new()
    assert store.search("after", table="raw")[0]["line_no"] == 1


def test_legacy_migration_and_rescan_restore_collapsed_occurrence(tmp_path):
    path = tmp_path / "old.db"
    _old_schema_db(path)
    body = json.dumps(capture_error("same")).encode()
    key = tmp_path.parents[2].name + "/" + part_name(1)
    write_lines(tmp_path, 1, [capture_error("same"), capture_error("same")])
    with sqlite3.connect(path) as old:
        old.execute("UPDATE kept SET sha=?,run=?,part=?,line_no=0,body=?,raw_bytes=?,signal=?,"
                    "kind='capture_error',rule='capture-error-any',resolved=1",
                    (db.line_sha(body), part_name(1).split("-part-")[0], key, db.compress(body), len(body), "same"))
        for n in range(2):
            old.execute("INSERT INTO raw(sha,run,part,line_no,signal,ingested,raw_bytes,body)"
                        " SELECT sha,run,part,?,signal,0,raw_bytes,body FROM kept", (n,))
    for _ in range(2):
        with db.TriageDB(path) as database:
            reader(database, tmp_path).read_new(rescan=True)
            assert len(positions(database)) == 2
            assert all(seed for _, _, seed in positions(database))
            assert database.seed(1)["resolved"] == 1
            assert len(database.search("same")) == 2
            assert len(database.search('same', table='raw')) == 2


def test_ingestion_failure_rolls_back_and_retries_same_position(tmp_path, store):
    write_lines(tmp_path, 1, [capture_error('retry')])
    tail = reader(store, tmp_path)
    real_sink = tail.sink

    def fail_after_keep(rows):
        real_sink(rows)
        raise RuntimeError('interrupted before cursor save')

    tail.sink = fail_after_keep
    with pytest.raises(RuntimeError, match='interrupted'):
        tail.read_new()
    assert store.budget()['raw_records'] == store.budget()['kept_records'] == 0
    assert not tail.offsets
    tail.sink = real_sink
    tail.read_new()
    assert store.budget()['kept_records'] == store.counter('errors_found') == 1
