"""Shared live inactive proofs must neither poison cleanup nor omit unknown combat."""
import json
from pathlib import Path
import subprocess

import pytest


@pytest.fixture(scope='module')
def reports():
    result = subprocess.run(
        ['node', str(Path(__file__).with_name('shared_inactive_cleanup_fixture.js'))],
        capture_output=True, text=True, encoding='utf-8', timeout=30, check=True,
    )
    return json.loads(result.stdout)


def callback_report(reports, platform, kind):
    return next(row for row in reports['callbacks'] if row['platform'] == platform and row['kind'] == kind)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('kind', ['prepare_empty', 'clear_nested', 'after_clear'])
def test_independently_inactive_cleanup_does_not_allocate_sequence(reports, platform, kind):
    report = callback_report(reports, platform, kind)
    assert report['sequence'] == 0
    assert report['records'] == []
    assert report['active'] == 0
    assert report['enemy_state_unknown'] is False


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_real_combat_zero_clock_finish_remains_a_combat_fact(reports, platform):
    report = callback_report(reports, platform, 'combat_zero')
    assert report['sequence'] == 1
    event, = report['records']
    assert event == dict(sequence=1, kind='enemy_finish', frame=0, game_time=0, status='available', phase=4)
    assert report['active'] == 0
    assert report['enemy_state_unknown'] is False


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_missing_combat_members_are_unknown_and_cannot_authorize_omission(reports, platform):
    report = callback_report(reports, platform, 'combat_unknown')
    assert report['sequence'] == 1
    event, = report['records']
    assert event['kind'] == 'enemy_finish'
    assert event['status'] == 'unknown'
    assert 'phase' not in event
    assert report['enemy_state_unknown'] is True
    assert report['active'] == 0


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('fault', [None, 'generation', 'mode', 'clock'])
def test_permission_is_private_and_bound_to_exact_current_point(reports, platform, fault):
    report = next(row for row in reports['permissions'] if row['platform'] == platform and row['fault'] == fault)
    assert report['issued'] is True
    assert report['copied'] is False
    assert report['after'] is (fault is None)


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
def test_failed_probe_releases_reentry_guard_and_next_real_proof_recovers(reports, platform):
    report = next(row for row in reports['recovery'] if row['platform'] == platform)
    assert report['recursive'] is False
    assert report['failed'] is False
    assert report['released'] is True
    assert report['recovered'] is True


@pytest.mark.parametrize('platform', ['native_pc', 'mumu'])
@pytest.mark.parametrize('field', ['phase', 'round'])
def test_crossed_same_clock_header_cannot_be_laundered_by_a_fresh_inactive_header(reports, platform, field):
    report = next(row for row in reports['crossed_headers']
                  if row['platform'] == platform and row['field'] == field)
    assert report['reads'] == 2
    assert report['permitted'] is False
    assert report['sequence'] == 1
    assert report['active'] == 0
    assert report['enemy_state_unknown'] is True
    event, = report['records']
    assert event == dict(kind='enemy_finish', frame=0, game_time=0, status='unknown')
