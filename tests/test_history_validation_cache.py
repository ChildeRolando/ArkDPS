"""Retention avoids repeated validation without trusting timestamps or mutable DTOs."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace

import pytest

import battle_history
from battle_history import BattleHistory, BattleRecord
from test_battle_history import record


def test_retention_and_browser_use_authenticated_index_without_decoding_ledgers(tmp_path, monkeypatch):
    from battle_share import record_display
    from test_multiplayer_native_history import native_record

    history = BattleHistory(tmp_path)
    original = BattleRecord.from_dict(native_record(previous=True))
    raw = original.to_dict()
    raw['future_field'] = {'proof': [None, 0, False, '保留']}
    original = BattleRecord.from_dict(raw)
    history.save(original)
    before = history.path_for(original.battle_id).read_bytes()
    assert before == json.dumps(raw, ensure_ascii=False, allow_nan=False,
                                sort_keys=True, separators=(',', ':')).encode('utf8')
    result = history.list_recent()
    cached, = result.records
    assert not result.diagnostics
    assert cached._payload is None
    assert record_display(cached) == record_display(original)
    assert cached.display_units() == original.display_units()
    assert cached.operator_names == original.operator_names
    assert cached._payload is None
    # A resource update must resolve current labels from the same row inputs.
    with monkeypatch.context() as assets:
        assets.setattr(battle_history, 'row_unit', lambda owner, row:
                       SimpleNamespace(native_id=row.get('cid'), name='reloaded', portrait_id=owner))
        assert cached.operator_names == original.operator_names == ('reloaded',)
    assert cached._payload is None
    cached.metadata.clear()
    cached.display_units().clear()
    # Even if the file changes later, every holder owns the exact revision
    # handed off before the change, and each materializes an independent view.
    history.path_for(original.battle_id).write_bytes(b'{')
    assert history.list_recent().diagnostics
    with ThreadPoolExecutor(max_workers=4) as pool:
        views = list(pool.map(lambda i: cached.to_dict(), range(8)))
    assert all(value == raw for value in views)
    views[0]['future_field']['proof'].clear()
    assert cached.to_dict() == raw and deepcopy(cached).statistics == original.statistics
    assert cached._encoded is None


def test_history_index_and_ledger_share_the_original_byte_limit(tmp_path, monkeypatch):
    history = BattleHistory(tmp_path)
    value = record(1)
    history.save(value)
    path = history.path_for(value.battle_id)
    _, raw, index = history._validated_reads[path]
    assert index and history._validated_read_bytes == len(raw) + len(index)
    monkeypatch.setattr(battle_history, 'VALIDATED_HISTORY_CACHE_BYTES', len(raw))
    limited = BattleHistory(tmp_path)
    assert limited.get(value.battle_id).records[0].to_dict() == value.to_dict()
    assert limited._validated_read_bytes == len(raw)
    assert limited.get(value.battle_id).records[0].to_dict() == value.to_dict()
    path.write_bytes(b'{')
    assert limited.list_recent().diagnostics and limited._validated_read_bytes == 0


def test_identical_history_bytes_reuse_validation_and_readers_are_independent(tmp_path, monkeypatch):
    history = BattleHistory(tmp_path)
    expected = record(1)
    history.save(expected)
    first = history.get(expected.battle_id).records[0]
    first._data['statistics']['rows']['a']['damage'] = 999999
    def no_revalidation(*args):
        raise AssertionError('unchanged validated file was validated again')
    monkeypatch.setattr(BattleRecord, 'from_dict', no_revalidation)
    assert history.get(expected.battle_id).records[0].to_dict() == expected.to_dict()
    assert history.list_recent().records[0].to_dict() == expected.to_dict()


@pytest.mark.parametrize('valid', [True, False])
def test_same_length_same_mtime_changed_bytes_always_revalidate(tmp_path, valid):
    history = BattleHistory(tmp_path)
    expected = record(1, stage_id='stageA')
    history.save(expected)
    path = history.path_for(expected.battle_id)
    old_stat, before = path.stat(), path.read_bytes()
    after = before.replace(b'stageA', b'stageB') if valid else before.replace(b'"generation":1', b'"generation":0')
    assert after != before and len(after) == len(before)
    path.write_bytes(after)
    os.utime(path, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))
    result = history.get(expected.battle_id)
    if valid:
        assert result.records[0].metadata['stage_id'] == 'stageB'
    else:
        assert not result.records and result.diagnostics[0].code == 'invalid_record'
    assert path.read_bytes() == after


@pytest.mark.parametrize('bad_bytes', [b'{', b'\xff', b'\xef\xbb\xbf{}', b'{"x":1,"x":2}'])
def test_changed_malformed_file_cannot_fall_back_to_cached_record(tmp_path, bad_bytes):
    history = BattleHistory(tmp_path)
    value = record(1)
    history.save(value)
    history.path_for(value.battle_id).write_bytes(bad_bytes)
    result = history.list_recent()
    assert not result.records and result.diagnostics[0].code == 'invalid_record'
    assert history.path_for(value.battle_id).read_bytes() == bad_bytes


def test_validation_cache_is_bound_to_filename_and_detects_repaired_files(tmp_path):
    history = BattleHistory(tmp_path)
    value = record(1)
    history.save(value)
    data = history.path_for(value.battle_id).read_bytes()
    wrong_path = history.path_for('other-id')
    wrong_path.write_bytes(data)
    result = history.list_recent()
    assert len(result.records) == 1 and len(result.diagnostics) == 1
    wrong_path.unlink()
    path = history.path_for(value.battle_id)
    path.write_bytes(b'{')
    assert not history.get(value.battle_id).records
    path.write_bytes(data)
    assert history.get(value.battle_id).records[0].to_dict() == value.to_dict()


def test_cache_preserves_readable_legacy_escaped_unicode_without_encoding_loss(tmp_path):
    history = BattleHistory(tmp_path)
    value = record(1).to_dict()
    value['metadata']['evidence'] = 'legacy-\ud800'
    history.path_for(value['battle_id']).write_text(json.dumps(value), encoding='utf-8')
    assert history.get(value['battle_id']).records[0].to_dict() == value
    assert history.get(value['battle_id']).records[0].to_dict() == value


def test_validation_cache_evicts_under_entry_and_byte_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(battle_history, 'VALIDATED_HISTORY_CACHE_LIMIT', 2)
    monkeypatch.setattr(battle_history, 'VALIDATED_HISTORY_CACHE_BYTES', 100000)
    history = BattleHistory(tmp_path)
    for index in range(3):
        value = record(index)
        history.path_for(value.battle_id).write_text(json.dumps(value.to_dict()), encoding='utf-8')
        assert history.get(value.battle_id).records
    assert len(history._validated_reads) == 2
    monkeypatch.setattr(battle_history, 'VALIDATED_HISTORY_CACHE_BYTES', 1)
    uncached = BattleHistory(tmp_path)
    assert uncached.get('battle:0').records
    assert not uncached._validated_reads and uncached._validated_read_bytes == 0


def test_archive_save_detaches_every_layer_and_revalidates_exact_records(tmp_path):
    from test_battle_history import archive

    source = archive()
    source['future'] = {'items': ([None, False, 0, '原样'],)}
    item = BattleRecord.from_archive(source)
    source['future']['items'][0].clear()
    assert 'schema_version' not in source
    expected = item.to_dict()
    assert expected['future'] == {'items': [[None, False, 0, '原样']]}
    history = BattleHistory(tmp_path)
    saved = history.save(item)
    item._raw_data['future']['items'].clear()
    item._raw_data['generation'] = 0
    with pytest.raises(battle_history.HistoryError, match='invalid generation'):
        history.save(item)
    assert saved.records[0].to_dict() == expected
    assert history.get(item.battle_id).records[0].to_dict() == expected

    class Derived(BattleRecord):
        def to_dict(self):
            return dict(super().to_dict(), generation=0)

    with pytest.raises(battle_history.HistoryError, match='invalid generation'):
        history.save(Derived.from_dict(expected))


@pytest.mark.parametrize('token', ['NaN', 'Infinity', '-Infinity', '1e999', '-1e999'])
def test_nonfinite_unknown_field_rejected_before_cache_admission(tmp_path, token):
    history = BattleHistory(tmp_path)
    value = record(1)
    data = dict(value.to_dict(), future=[{'amount': 'token'}])
    path = history.path_for(value.battle_id)
    path.write_text(json.dumps(data).replace('"token"', token), encoding='utf8')
    for _ in range(2):
        result = history.get(value.battle_id)
        assert not result.records and result.diagnostics[0].code == 'invalid_record'
        assert path not in history._validated_reads


def test_limit_overflow_does_not_cycle_full_validation_or_trust_changed_file(tmp_path, monkeypatch):
    history = BattleHistory(tmp_path)
    paths = []
    for i in range(5):
        value = record(i, stage_id='stageA')
        path = history.path_for(value.battle_id)
        payload = dict(value.to_dict(), future=['补充' * 12000, -0.0, 1.5e-32, None])
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf8')
        paths.append(path)
    limit = 2 * max(p.stat().st_size for p in paths)
    monkeypatch.setattr(battle_history, 'VALIDATED_HISTORY_CACHE_BYTES', limit)
    assert not history.list_recent().diagnostics
    assert 0 < history._validated_read_bytes <= limit
    assert len(history._validated_reads) == len(paths)
    evicted = next(p for p, (_, raw, index) in history._validated_reads.items() if not raw and index)
    before, when = evicted.read_bytes(), evicted.stat()
    with monkeypatch.context() as patch:
        def forbidden(*args):
            raise AssertionError('unchanged file parsed for validation')

        patch.setattr(battle_history, '_unique_keys', forbidden)
        for _ in range(2):
            result = history.list_recent()
            assert len(result.records) == len(paths) and not result.diagnostics
        saved = next(r for r in result.records if history.path_for(r.battle_id) == evicted)
    evicted.write_bytes(before.replace(b'stageA', b'stageB'))
    os.utime(evicted, ns=(when.st_atime_ns, when.st_mtime_ns))
    assert history.get(saved.battle_id).records[0].metadata['stage_id'] == 'stageB'
    assert saved.to_dict() == json.loads(before)
    invalid = before.replace(b'"generation": 1', b'"generation": 0')
    assert invalid != before
    evicted.write_bytes(invalid)
    assert history.get(saved.battle_id).diagnostics
    assert evicted not in history._validated_reads
    assert history._validated_read_bytes == sum(
        len(raw) + len(index) for _, raw, index in history._validated_reads.values())


def test_first_catalog_discards_full_trees_but_pins_each_verified_revision(tmp_path):
    from battle_share import record_display

    history = BattleHistory(tmp_path)
    values = {item.battle_id: item for item in (record(i) for i in range(4))}
    for item in values.values():
        path = history.path_for(item.battle_id)
        path.write_text(json.dumps(item.to_dict(), ensure_ascii=False, indent=1), encoding='utf8')
    result = history.list_recent()
    assert not result.diagnostics and len(result.records) == len(values)
    for item in result.records:
        source = values[item.battle_id]
        path = history.path_for(item.battle_id)
        assert record_display(item) == record_display(source)
        assert item.display_units() == source.display_units()
        assert item._payload is None and item._encoded == path.read_bytes()
        path.write_bytes(b'{')
        assert item.to_dict() == source.to_dict()
    assert not history.list_recent().records
    assert history._validated_read_bytes == 0
