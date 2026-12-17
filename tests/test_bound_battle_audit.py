"""Synthetic dual battle journal. No files from live runs are used or rewritten."""
from copy import deepcopy
import json
import pytest

from acceptance.local_runtime import sk5_data_audit as audit
from event_capture import read_event_batch
from event_probe import verified_native_battle_start
from test_next_native_battle_start import second_run
from test_sk5_data_audit import bind_physical_read, fixture, set_settlement


def journal(count, fault=None):
    raw, ctrl, root, summary, archives, timeline, probe, limit = fixture()
    entries = list(map(json.loads, raw.splitlines()))
    by_time = {x['wall']: x['data'] for x in entries if x['kind'] != 'published'}
    sample, mark, _, observer, _ = second_run(count=0)
    dr = read_event_batch(observer, 5, baseline=True)
    # Use the same battle serial and corresponding identity as all later reads.
    first = by_time[21]['sample']
    session = first['native_session']
    sample['battle_identity'] = first['battle_identity']
    sample['native_window_guard']['battle_serial'] = first['native_window_guard']['battle_serial']
    frame = (1, 123, 424, 455)[count]
    sample.update(native_session=session, frame=frame, session=ctrl['rounds'][1]['battle_id'], observed_at=21)
    sample['battle_metadata']['stage_id'] = audit.LEVEL
    sample['battle_metadata']['source_build'] = sample['native_window_guard']['source_build'] = audit.PC_2801_BUILD_ID
    for name in ('before', 'after'):
        sample['native_window_guard'][name].update(stage_id=audit.LEVEL, frame=frame)
        sample['native_window_guard']['process_instance_' + name] = [root['pid'], root['birth_filetime']]
    for item in (dr, mark):
        item.update(native_process_pid=root['pid'], native_session=session, native_generation=2,
                    source_build=audit.PC_2801_BUILD_ID,
                    frame=frame, native_frame=frame, sequence=5+count, native_stage_id=audit.LEVEL)
        origin = item['initial_boundary']
        origin.update(native_process_pid=root['pid'], native_generation=2, native_stage_id=audit.LEVEL)
        origin['previous_terminal'].update(native_process_pid=root['pid'], native_generation=1,
                                          native_stage_id=audit.LEVEL)
    # Use the same complete, guarded mark for the destroy fence and both ACK
    # watermarks. Its epoch/scope precede the second battle's producer origin.
    for entry in entries:
        if entry['kind'] == 'lifecycle_observation' and entry['data']['generation'] == 1:
            proof = entry['data']['events']
            for point in (proof['before'], proof['after'], proof['drain']):
                point.update(epoch=98, damage_settlement_scope=3)
                point['initial_boundary'].update(epoch=90, damage_settlement_scope=3)
                point['native_publication']['epoch'] = point['epoch']
    prior = deepcopy(by_time[15]['events']['after'])
    # Preserve the final physical read, then replay its marks on an empty end drain.
    end = deepcopy(by_time[15])
    end.update(kind='end', sample=None)
    end['events']['drain'].update(events=[], after=5)
    end['events']['terminal_boundary'] = deepcopy(prior)
    index = next(i for i,r in enumerate(entries) if r['wall'] == 15 and r['kind'] == 'published')
    entries.insert(index+1, dict(kind='lifecycle_observation', wall=15, data=end))
    for field in ('event_source_final_watermark', 'native_counter_watermark'):
        by_time[17]['metadata'][field] = deepcopy(prior)
    later = by_time[22]['events']['drain']
    initial = by_time[21]
    prefix = later['events'][:count]
    for i, event in enumerate(prefix, 1):
        event.update(game_time=1 if i == count else i / count)
    later.update(after=5+count, events=later['events'][count:])
    dr.update(after=5+count, through=5+count, native_battle_start_read_through=5+count,
              native_battle_start_events=prefix)
    initial.update(sample=sample)
    initial['events'].update(sequence=5+count, after=mark, before=deepcopy(mark))
    initial['events']['drain'].update(dr)
    bind_physical_read(initial)
    # The inserted end advances the lifecycle sequence but consumes no sampling request.
    for entry in entries[index+1:]:
        if entry['kind'] == 'lifecycle_observation':
            entry['data']['sequence'] += 1
    dr = initial['events']['drain']
    published = next(row['data'] for row in entries if row['kind']=='published' and row['wall']==21)
    published.update(deepcopy(sample), rows=published['rows'], native_rows=deepcopy(sample['rows']))
    published['statistics']['game_time'] = sample['game_time']
    set_settlement(published['statistics'], 0)
    published['event_watermark'].update(sequence=5+count, frame=frame, game_time=mark['game_time'])
    assert verified_native_battle_start(sample, dr, mark)[1] == prefix
    if fault == 'first_backwards':
        later['events'][0]['game_time'] = 0.5
    if fault == 'first_missing':
        del later['events'][0]['game_time']
    if fault == 'first_bool':
        later['events'][0]['game_time'] = True
    if fault == 'first_invalid':
        later['events'][0]['game_time'] = -0.5
    if fault == 'same_frame_wrong_time':
        later['events'][0].update(frame=frame, game_time=1.5)
    if fault == 'same_frame_match':
        later['events'][0].update(frame=frame, game_time=1.0)
    if fault == 'later_frame_equal_time':
        later['events'][0]['game_time'] = 1.0
    if fault == 'later_frame_ok':
        later['events'][0]['game_time'] = 1.1
    if fault == 'following_batch':
        by_time[25]['events']['drain']['events'][0]['game_time'] = 1.1
    if fault == 'first_before_mark':
        later['events'][0].update(frame=frame-1, game_time=1.0)
    if fault == 'history_epoch':
        by_time[17]['metadata']['event_source_final_watermark']['epoch'] += 1
    if fault == 'terminal_epoch':
        end['events']['terminal_boundary']['epoch'] += 1
    if fault == 'terminal_omitted':
        del end['events']['terminal_boundary']
    if fault == 'terminal_time_omitted':
        del end['events']['terminal_boundary']['game_time']
    if fault == 'terminal_clock':
        end['events']['terminal_boundary'].update(frame=771, game_time=1024.125)
    if fault == 'terminal_roots':
        end['events']['terminal_boundary']['native_identity'] = {
            key: '0x90000' for key in prior['native_identity']}
    if fault == 'terminal_guard_roots':
        for point in (end['events']['before'], end['events']['after'],
                      end['events']['drain'], end['events']['terminal_boundary']):
            point['native_identity'] = {key: '0x90000' for key in prior['native_identity']}
    if fault == 'terminal_native_time':
        end['events']['terminal_boundary']['native_fixed_time'] = '0'
    if fault in ('terminal_no_hooks', 'terminal_no_quiet'):
        for point in (end['events']['before'], end['events']['after'],
                      end['events']['terminal_boundary']):
            point.pop('active_hooks')
        if fault == 'terminal_no_quiet':
            end['events']['drain'].pop('active_hooks')
    if fault == 'terminal_conflicting_hooks':
        end['events']['terminal_boundary']['active_hooks'] = ['OnDestroy']
    for field in ('event_source_final_watermark', 'native_counter_watermark'):
        if fault == field + '_time':
            by_time[17]['metadata'][field]['game_time'] += 1
        if fault == field + '_roots':
            by_time[17]['metadata'][field]['native_identity']['level'] = '0x90000'
    if fault == 'prior_source':
        end['events']['terminal_boundary']['source_build'] = 'replaced'
    if fault == 'prior_ack':
        by_time[17]['metadata']['terminal_ack_status'] = 'pending'
    if fault == 'other_session':
        end['events']['terminal_boundary']['native_session'] = '2:1:wrong'
    if fault == 'other_birth':
        sample['native_window_guard']['process_instance_after'][1] += 1
    if fault == 'replay':
        later['events'].insert(0, prefix[-1])
    if fault == 'previous_overlap':
        dr['native_battle_start_events'][0]['sequence'] = 5
    if fault == 'missing_ack':
        dr.pop('native_battle_start_acknowledged_sequence')
    if fault == 'missing_event':
        dr['native_battle_start_events'].pop()
    if fault == 'not_baseline':
        later.update(native_battle_start_events=[])
    if fault == 'wrong_sample':
        initial['events']['before']['sequence'] += 1
    if fault == 'cursor':
        dr['after'] += 1
    raw = bytearray()
    for entry in entries:
        shot = entry['wall']
        if entry['kind']=='archive_ready':
            archives[entry['data']['battle_id']] = deepcopy(entry['data'])
        if shot == 21 and entry['kind']=='lifecycle_observation':
            ctrl['rounds'][1]['boundary']['offset'] = len(raw)
        begin = len(raw)
        raw.extend(json.dumps(entry).encode()+b'\n')
        if entry['kind']=='published' and shot in (12, 22):
            ctrl['rounds'][int(shot == 22)]['publication'].update(offset=begin, end=len(raw))
    return [bytes(raw), ctrl, root, summary, archives, timeline, probe, limit]


@pytest.mark.parametrize('count', [0, 1, 2, 3])
def test_audit_follows_retained_prefix_once(count):
    rows = audit.check_stream(*journal(count))
    assert [(r['sequence_first'], r['sequence_last'], r['damage']) for r in rows] == [(1,5,153),(6,11,306)]
    assert rows[1]['hit_frames'] == [769,804]
    assert rows[1]['retained_source_prefix'] == dict(version=2, read_after=5,
        read_through=5+count, first_sample_frame=(1, 123, 424, 455)[count], count=count)
    assert rows[0]['retained_source_prefix']['version'] == 1


@pytest.mark.parametrize('fault', [
    'history_epoch','terminal_epoch','terminal_omitted','prior_source','prior_ack',
    'other_session','other_birth','replay','previous_overlap','missing_ack',
    'missing_event','not_baseline','wrong_sample','cursor'])
def test_refuse_prefix_without_an_exact_predecessor(fault):
    case = journal(3, fault)
    with pytest.raises(audit.Refused):
        audit.check_stream(*case)


@pytest.mark.parametrize('count', [0, 1, 2, 3])
@pytest.mark.parametrize('fault', ['terminal_time_omitted', 'terminal_clock', 'terminal_roots',
                                   'terminal_guard_roots', 'terminal_native_time',
                                   'terminal_no_quiet', 'terminal_conflicting_hooks'])
def test_destroy_fence_must_match_the_guarded_final_mark(count, fault):
    with pytest.raises(audit.Refused, match='invalid_terminal_boundary'):
        audit.check_stream(*journal(count, fault))


@pytest.mark.parametrize('count', [0, 1, 2, 3])
def test_raw_destroy_fence_uses_explicit_drain_hook_quiescence(count):
    rows = audit.check_stream(*journal(count, 'terminal_no_hooks'))
    assert rows[1]['retained_source_prefix']['version'] == 2
    assert [r['damage'] for r in rows] == [153, 306]


@pytest.mark.parametrize('field', ['event_source_final_watermark', 'native_counter_watermark'])
@pytest.mark.parametrize('fault', ['time', 'roots'])
def test_ack_watermarks_must_match_the_verified_destroy_endpoint(field, fault):
    with pytest.raises(audit.Refused, match='wrong_previous_terminal'):
        audit.check_stream(*journal(3, field + '_' + fault))



@pytest.mark.parametrize('count', [0, 1, 2, 3])
@pytest.mark.parametrize('fault', ['first_backwards', 'first_missing', 'first_bool',
                                   'first_invalid', 'following_batch'])
def test_event_clock_across_the_first_read_and_after_it(count, fault):
    with pytest.raises(audit.Refused, match="event_clock"):
        audit.check_stream(*journal(count, fault))


@pytest.mark.parametrize('count', [0, 1, 2])
@pytest.mark.parametrize('fault', ['same_frame_wrong_time', 'first_before_mark'])
def test_event_order_against_the_first_sample(count, fault):
    with pytest.raises(audit.Refused, match="event_clock|event_order"):
        audit.check_stream(*journal(count, fault))


@pytest.mark.parametrize('count', [0, 1, 2])
@pytest.mark.parametrize('fault', ['same_frame_match', 'later_frame_equal_time', 'later_frame_ok'])
def test_same_clock_and_distinct_frames_are_allowed(count, fault):
    records = audit.check_stream(*journal(count, fault))
    assert [r['damage'] for r in records] == [153, 306]
    assert [r['sequence_first'] for r in records] == [1, 6]


def terminal_journal(count, fault=None, *, tail=False, next_prefix=True):
    """Derive destroy evidence without rewriting the independent final read."""
    case = journal(count)
    entries = list(map(json.loads, case[0].splitlines()))
    index = next(i for i, row in enumerate(entries) if row['kind'] == 'lifecycle_observation'
                 and row['data'].get('kind') == 'end')
    end = entries[index]['data']
    physical = next(row['data'] for row in reversed(entries[:index])
                    if row['kind'] == 'lifecycle_observation')
    publication = next(row['data'] for row in reversed(entries[:index]) if row['kind'] == 'published')
    evidence = end['events']
    if tail:
        physical['kind'] = 'terminal'
        physical['sample']['state'] = physical['lifecycle']['state'] = publication['state'] = 3
        publication.update(lifecycle_state='finalizing', event_status='finished')
        publication['statistics']['ended'] = True
        anchor = physical['events']['after']
        final = deepcopy(evidence['after'])
        final.pop('initial_boundary', None)
        publication['event_watermark'] = deepcopy(anchor)
        archive = next(row['data'] for row in entries if row['kind'] == 'archive_ready'
                       and row['data']['generation'] == end['generation'])
        physical['sample']['session'] = archive['battle_id']
        archive['last_sample'] = deepcopy(physical['sample'])
        publication.update(game_time=physical['sample']['game_time'],
                           native_rows=deepcopy(physical['sample']['rows']))
        archive['metadata']['terminal_read_version'] = 1
        archive['metadata'].update(native_counter_watermark=deepcopy(anchor),
                                   event_source_final_watermark=deepcopy(final))
        evidence.update(terminal_tail_version=1, read_after=anchor['sequence'],
                        before=deepcopy(final), after=deepcopy(final), terminal_boundary=deepcopy(final),
                        terminal_raw_mark=dict(terminal_read_version=1, sequence=final['sequence'],
                            epoch=final['epoch'], active=0, active_hooks=[], terminal_boundary=deepcopy(final),
                            damage_unknown=False, engagement_unknown=False, shield_unknown=False, skill_unknown=False),
                        probe_contract=audit.NATIVE_PC_CONTRACT.describe(),
                        terminal_diagnostic=dict(status='verified', reason='guarded_clock_terminal_tail',
                            terminal_only=True, anchor_sequence=anchor['sequence'], anchor_epoch=anchor['epoch']))
        evidence['drain'].update(terminal_read_version=1, terminal_only=True,
                                 damage_settlement_failure_samples_version=1,
                                 terminal_boundary=deepcopy(final))
    if fault == 'mitigation_not_ready':
        evidence['drain']['mitigation_ready'] = False
    if fault == 'epoch_regression':
        for point in (physical['events']['before'], physical['events']['after'], physical['events']['drain']):
            point['epoch'] = 99
            point['native_publication']['epoch'] = point['epoch']
    if fault in ('scope_conflict', 'root_conflict'):
        for point in (physical['events']['before'], physical['events']['after'], physical['events']['drain']):
            if fault == 'scope_conflict':
                point['damage_settlement_scope'] = 2
            else:
                point['native_identity']['level'] = '0x90000'
    if fault == 'active_drain':
        evidence['drain']['active'] = 1
    if fault == 'missing_active':
        evidence['drain'].pop('active')
    if fault == 'raw_clock':
        evidence.setdefault('terminal_raw_mark', dict(active=0, active_hooks=[],
            terminal_boundary=deepcopy(evidence['terminal_boundary'])))['terminal_boundary']['game_time'] += 1
    if fault == 'raw_active':
        evidence['terminal_raw_mark']['active'] = 1
    if fault == 'raw_outer_clock':
        evidence['terminal_raw_mark']['game_time'] = 999
    if fault == 'drain_boundary':
        evidence['drain']['terminal_boundary']['game_time'] += 1
    if fault == 'diagnostic_anchor':
        evidence['terminal_diagnostic']['anchor_epoch'] -= 1
    if fault == 'read_after':
        evidence['read_after'] -= 1
    if fault == 'tail_version':
        evidence['terminal_tail_version'] = True
    if fault == 'missing_boundary':
        evidence.pop('terminal_boundary')
    if fault == 'missing_raw':
        evidence.pop('terminal_raw_mark')
    if fault == 'unpublished_final':
        publication['state'] = 2
    physical_protocol = fault in ('physical_protocol', 'premature_finish') or (
        fault and fault.startswith(('physical_version:', 'partial_terminal:')))
    if (fault in ('finalizing_publication', 'lost_tail_and_metadata')
            or (physical_protocol and fault != 'premature_finish')):
        publication.update(state=2, event_status='recording')
        publication['statistics']['ended'] = False
    if fault == 'top_clock':
        publication['game_time'] += 1
    if fault == 'top_rows':
        publication['native_rows'] = [dict(unverified=True)]
    if fault == 'no_rows':
        del publication['native_rows']
    if fault == 'lost_tail':
        end['events'] = None
    if fault == 'lost_tail_and_metadata':
        for part in ('before', 'after', 'drain'):
            physical['events'][part]['terminal_read_version'] = 1
        end['events'] = {}
        archive['metadata'].pop('terminal_read_version')
    if fault == 'invalid_archive_version':
        archive['metadata']['terminal_read_version'] = True
    if fault == 'no_archive_version':
        archive['metadata'].pop('terminal_read_version')
    if fault and fault.startswith('archive_sample:'):
        _, key, change = fault.split(':')
        if change == 'missing':
            archive['last_sample'].pop(key)
        elif key == 'rows':
            archive['last_sample'][key] = []
        elif key == 'native_session':
            archive['last_sample'][key] += ':foreign'
        else:
            archive['last_sample'][key] += 1
    if physical_protocol:
        for part in ('before', 'after', 'drain'):
            physical['events'][part]['terminal_read_version'] = 1
        if fault.startswith('physical_version:'):
            _, part, change = fault.split(':')
            point = physical['events'][part]
            if change == 'missing':
                point.pop('terminal_read_version')
            else:
                point['terminal_read_version'] = json.loads(change)
        elif fault.startswith('partial_terminal:'):
            mask = int(fault.split(':')[1])
            for index, part in enumerate(('before', 'after', 'drain')):
                if not mask & (1 << index):
                    physical['events'][part].pop('terminal_read_version')
            end['events'] = {}
            archive['metadata'].pop('terminal_read_version')
        archive['metadata']['native_counter_watermark'] = deepcopy(physical['events']['after'])
    if fault == 'only_drain_boundary':
        archive['metadata'].pop('terminal_read_version')
        for k in ('terminal_tail_version', 'terminal_diagnostic', 'terminal_raw_mark'):
            evidence.pop(k)
        for k in ('terminal_only', 'terminal_binding', 'terminal_read_version'):
            evidence['drain'].pop(k, None)
        evidence['drain']['terminal_boundary']['epoch'] += 1
    if fault == 'publication_clock':
        publication['event_watermark']['game_time'] += 1
    if fault == 'publication_clock_missing':
        publication['event_watermark'].pop('game_time')
    if fault and fault.startswith('archive:'):
        _, field, key = fault.split(':')
        marker = archive['metadata'][field]
        if key == 'native_identity':
            marker[key]['level'] = '0x90000'
        elif key == 'native_fixed_time':
            marker[key] = str(int(marker[key]) + 1)
        else:
            marker[key] += 1
    if fault in ('missing_version', 'missing_version_conflict'):
        evidence.pop('terminal_tail_version')
        if fault == 'missing_version_conflict':
            evidence['drain']['terminal_boundary']['epoch'] += 1
    if fault and fault.startswith('legacy_with:'):
        carrier = fault.split(':')[1]
        if carrier == 'terminal_diagnostic':
            evidence[carrier] = dict(terminal_only=True)
        else:
            evidence.setdefault(carrier, dict(active=0, active_hooks=[],
                terminal_boundary=deepcopy(evidence['terminal_boundary'])))['terminal_read_version'] = 1
    if not next_prefix:
        assert count == 0
        initial = next(row['data']['events']['drain'] for row in entries
                       if row['kind'] == 'lifecycle_observation' and row['wall'] == 21)
        for key in list(initial):
            if key.startswith('native_battle_start_'):
                initial.pop(key)
    # Ordinary reads advertise terminal-read capability without being tails.
    for row in entries:
        if row['kind'] == 'lifecycle_observation' and row['data']['kind'] == 'sample':
            row['data']['events']['drain']['terminal_read_version'] = 1
    if publication['statistics']['ended']:
        set_settlement(publication['statistics'], 1)
    # Earlier byte offsets must be recalculated after changing the envelope.
    raw = bytearray()
    for row in entries:
        begin = len(raw)
        raw.extend(json.dumps(row).encode() + b'\n')
        if row['wall'] == 21 and row['kind'] == 'lifecycle_observation':
            case[1]['rounds'][1]['boundary']['offset'] = begin
        if row['kind'] == 'published' and row['wall'] in (12, 22):
            case[1]['rounds'][int(row['wall'] == 22)]['publication'].update(offset=begin, end=len(raw))
        if row['kind'] == 'archive_ready':
            case[4][row['data']['battle_id']] = deepcopy(row['data'])
    case[0] = bytes(raw)
    return case


@pytest.mark.parametrize('tail', [False, True])
def test_drain_quality_includes_independent_end(tail):
    with pytest.raises(audit.Refused, match='event_diagnostic'):
        audit.check_stream(*terminal_journal(0, 'mitigation_not_ready', tail=tail))


@pytest.mark.parametrize('count', [0, 3])
@pytest.mark.parametrize('tail', [False, True])
@pytest.mark.parametrize('fault', ['epoch_regression', 'scope_conflict', 'root_conflict',
                                   'active_drain', 'missing_active', 'raw_clock'])
def test_destroy_cannot_ack_or_certify_next_battle_with_conflicting_source(count, tail, fault):
    with pytest.raises(audit.Refused):
        audit.check_stream(*terminal_journal(count, fault, tail=tail))


@pytest.mark.parametrize('fault', ['raw_active', 'raw_outer_clock', 'drain_boundary', 'diagnostic_anchor',
                                   'read_after', 'tail_version', 'missing_boundary', 'missing_raw',
                                   'unpublished_final'])
def test_terminal_tail_requires_the_canonical_published_source_contract(fault):
    with pytest.raises(audit.Refused):
        audit.check_stream(*terminal_journal(3, fault, tail=True))


@pytest.mark.parametrize('tail,fault', [(False, None), (True, None), (True, 'finalizing_publication')])
@pytest.mark.parametrize('next_prefix', [False, True])
def test_compatible_destroy_formats_retain_ack_and_next_battle_prefix(tail, fault, next_prefix):
    rows = audit.check_stream(*terminal_journal(3 if next_prefix else 0, fault, tail=tail, next_prefix=next_prefix))
    assert all(row['terminal_ack'] for row in rows)
    assert all(row['final_counter_verified'] for row in rows)
    assert (rows[1]['retained_source_prefix']['version'] == 2 if next_prefix
            else rows[1]['retained_source_prefix'] is None)
    assert [row['damage'] for row in rows] == [153, 306]


@pytest.mark.parametrize('fault', ['publication_clock', 'publication_clock_missing'])
def test_terminal_publication_clock_must_match_independent_guarded_anchor(fault):
    with pytest.raises(audit.Refused, match='invalid_terminal_boundary'):
        audit.check_stream(*terminal_journal(3, fault, tail=True))


@pytest.mark.parametrize('field', ['event_source_final_watermark', 'native_counter_watermark'])
@pytest.mark.parametrize('key', ['epoch', 'game_time', 'native_fixed_time', 'native_identity'])
def test_terminal_archive_checks_complete_source_and_counter_watermarks(field, key):
    # Both the journal and history agree on the wrong value. The independently
    # verified source and counter marks must still reject it before granting ACK.
    case = terminal_journal(0, f'archive:{field}:{key}', tail=True, next_prefix=False)
    with pytest.raises(audit.Refused, match='invalid_terminal_archive'):
        audit.check_stream(*case)


@pytest.mark.parametrize('fault', ['missing_version', 'missing_version_conflict'])
def test_new_terminal_reads_cannot_fall_back_to_legacy_without_version(fault):
    with pytest.raises(audit.Refused, match='invalid_terminal_boundary'):
        audit.check_stream(*terminal_journal(3, fault, tail=True))


@pytest.mark.parametrize('carrier', ['terminal_raw_mark', 'drain', 'terminal_diagnostic'])
def test_each_v1_carrier_requires_the_outer_terminal_declaration(carrier):
    with pytest.raises(audit.Refused, match='invalid_terminal_boundary'):
        audit.check_stream(*terminal_journal(3, f'legacy_with:{carrier}'))


@pytest.mark.parametrize('next_prefix', [True, False])
@pytest.mark.parametrize('fault', ['top_clock', 'top_rows', 'no_rows', 'lost_tail',
                                   'lost_tail_and_metadata', 'invalid_archive_version',
                                   'no_archive_version', 'only_drain_boundary'])
def test_terminal_ack_requires_the_complete_guarded_publication_and_tail(next_prefix, fault):
    case = terminal_journal(0, fault, tail=True, next_prefix=next_prefix)
    with pytest.raises(audit.Refused, match='terminal'):
        audit.check_stream(*case)


@pytest.mark.parametrize('key', ['frame', 'game_time', 'native_session', 'rows'])
@pytest.mark.parametrize('change', ['conflict', 'missing'])
def test_archive_last_sample_must_match_independent_physical_read(key, change):
    # The archive and disk history agree; neither may replace the physical read.
    case = terminal_journal(0, f'archive_sample:{key}:{change}', tail=True, next_prefix=False)
    with pytest.raises(audit.Refused, match='invalid_terminal_archive'):
        audit.check_stream(*case)


@pytest.mark.parametrize('part', ['before', 'after', 'drain'])
@pytest.mark.parametrize('change', ['missing', 'true', 'null', '2', '"1"'])
def test_terminal_physical_protocol_declarations_must_be_complete_and_consistent(part, change):
    case = terminal_journal(0, f'physical_version:{part}:{change}', tail=True, next_prefix=False)
    with pytest.raises(audit.Refused, match='invalid_terminal_version'):
        audit.check_stream(*case)


@pytest.mark.parametrize('mask', range(1, 8))
def test_any_physical_terminal_version_requires_tail_and_archive(mask):
    case = terminal_journal(0, f'partial_terminal:{mask}', tail=True, next_prefix=False)
    with pytest.raises(audit.Refused, match='terminal'):
        audit.check_stream(*case)


def test_complete_physical_terminal_protocol_retains_confirmation():
    rows = audit.check_stream(*terminal_journal(0, 'physical_protocol', tail=True, next_prefix=False))
    assert all(row['terminal_ack'] and row['final_counter_verified'] for row in rows)
    assert [row['damage'] for row in rows] == [153, 306]


def test_publication_lifecycle_cannot_finish_before_the_required_tail():
    with pytest.raises(audit.Refused, match='publication_lifecycle'):
        audit.check_stream(*terminal_journal(0, 'premature_finish', tail=True, next_prefix=False))


@pytest.mark.parametrize('key', ['frame', 'game_time', 'native_session', 'rows'])
def test_history_last_sample_types_must_match_the_verified_archive(key):
    case = terminal_journal(0, tail=True, next_prefix=False)
    sample = case[4]['case:1']['last_sample']
    # Only the disk readback changes. The journal and guarded read stay intact.
    if key == 'rows':
        assert type(sample['rows'][0]['healing']) is int
        assert sample['rows'][0]['healing'] == 0
        sample['rows'][0]['healing'] = False
    elif key == 'frame':
        sample[key] = float(sample[key])
    elif key == 'game_time':
        sample[key] = str(sample[key])
    else:
        sample[key] = False
    with pytest.raises(audit.Refused, match='archive_readback_mismatch'):
        audit.check_stream(*case)


@pytest.mark.parametrize('tail', [False, True])
@pytest.mark.parametrize('count', [0, 3])
def test_unchanged_history_readback_retains_archive_ack_and_final_counter(tail, count):
    rows = audit.check_stream(*terminal_journal(count, tail=tail))
    assert all(row['archive_readback'] and row['terminal_ack']
               and row['final_counter_verified'] for row in rows)
    assert [row['damage'] for row in rows] == [153, 306]
