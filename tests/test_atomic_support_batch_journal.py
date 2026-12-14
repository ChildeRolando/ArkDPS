"""Batch identity survives normal logging without per-callback tracing."""
import hashlib
import json
from datetime import datetime

import pytest

import desktop_bridge
from desktop_audit import DesktopCaptureJournal


def test_private_batch_startup_note_has_a_canonical_selection_and_no_authority(monkeypatch):
    from native_pc import internal_entry
    batch = dict(version=1, universe_sha256='a'*64,
                 selected_names=['Chain.first.123', 'Chain.second.456'])
    monkeypatch.setattr(internal_entry, 'atomic_support_batch', lambda root: batch)
    note = desktop_bridge._atomic_support_batch_marker()
    assert note == dict(version=1, status='support_batch_incomplete', universe_sha256='a'*64,
        selection_sha256=hashlib.sha256(b'["Chain.first.123","Chain.second.456"]').hexdigest(),
        selected_count=2, full_count=56, complete_shield_authority=False)
    monkeypatch.setattr(internal_entry, 'atomic_support_batch', lambda root: None)
    assert desktop_bridge._atomic_support_batch_marker() is None


def test_batch_startup_note_survives_debug_off_and_remains_bounded(tmp_path):
    note = dict(version=1, status='support_batch_incomplete', universe_sha256='a'*64,
        selection_sha256='b'*64, selected_count=28, full_count=56, complete_shield_authority=False,
        private_pointer='0x123456', selected_names=['unsafe arbitrary detail'])
    with DesktopCaptureJournal(tmp_path, encoder=lambda value:value, warn=pytest.fail,
            header=lambda source,**kwargs:{'kind':'log_header','data':{}}, debug_mode=lambda:False) as journal:
        journal.write('atomic_support_batch', note)
    records=[json.loads(line)for path in tmp_path.glob('*.jsonl')for line in path.read_text(encoding='utf-8').splitlines()]
    actual=next(r['data']for r in records if r['kind']=='atomic_support_batch')
    assert datetime.fromisoformat(actual.pop('utc')).utcoffset() is not None
    assert actual == {k:v for k,v in note.items()if k not in ('private_pointer','selected_names')}, actual


@pytest.mark.parametrize('selected', [5, 7, 8])
def test_hp_contact_rejects_opening_or_old_capabilities_and_works_without_debug(tmp_path, selected):
    from battle_lifecycle import BattleObservation

    mark = dict(partial_damage_version=8, atomic_hp_settlement_version=5, atomic_source_reference_ready=True)
    sample = dict(frame=534, observed_at=1796294207.94, sum_damage=1732.53)
    def observed(**changes):
        return BattleObservation('owned', 12, 2, 'sample', sample={**sample, **changes}, events={'after': mark})
    for invalid in (None, False, True, 0, -1, float('inf'), float('nan'), '1'):
        assert desktop_bridge._atomic_hp_contact(observed(sum_damage=invalid)) is None
    for capability in (4, 6, 9, 7., 8., True, None):
        mark['atomic_hp_settlement_version'] = capability
        assert desktop_bridge._atomic_hp_contact(observed()) is None
    mark['atomic_hp_settlement_version'] = selected
    note = desktop_bridge._atomic_hp_contact(observed())
    assert note == dict(frame=534, observed_at_ms=1796294207940, generation=2, capability=selected,
                        source_reference_ready=True)
    with DesktopCaptureJournal(tmp_path, encoder=lambda data:data, warn=pytest.fail, debug_mode=False) as journal:
        journal.write('atomic_hp_contact', dict(note, rows=['unrelated']))
    rows = [json.loads(line) for path in tmp_path.glob('*.jsonl') for line in path.read_text(encoding='utf-8').splitlines()]
    saved, = [row['data'] for row in rows if row['kind'] == 'atomic_hp_contact']
    assert datetime.fromisoformat(saved.pop('utc')).utcoffset() is not None
    assert saved == note
