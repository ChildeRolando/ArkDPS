"""A secondary target closes on a held return and its own observed writes."""
from copy import deepcopy

import pytest

from atomic_hp import atomic_settlement_resolutions
from atomic_resources import replay_resources, resource_journal
from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import ROOT_CID, terminal_history_roundtrip


@pytest.fixture(scope='module')
def windows():
    return node("""
const assert=require('node:assert/strict');
const {tree}=require('./tests/ledger_owner_roles_fixture');
const hit=[1,true,1,10],primary=[0,true,1,10],gain=[1,false,4,-3];
const plans={
  same:[0,false,4,[0,false,4,-3],primary,-25],
  siblings:[0,false,4,gain,hit,-25],
  repeated:[0,false,4,gain,gain,gain,hit,-25],
  later:[0,false,4,hit,gain,-25],
  nested:[0,true,1,[1,false,4,hit,-3],10],
  before:[0,true,1,10,[1,false,4,-3,hit]],
  unknown:[0,true,1,[1,false,71,-3,hit],10],
  held:[0,true,1,[1,false,71,hit],10],
  actor:[0,true,1,10,[1,true,4,-3],hit],
  stationary:[0,true,1,10,[1,false,71,0],hit],
  last:[0,true,1,10,[1,false,71,-3,0],hit],
  cross:[0,true,1,10,[1,false,71,-3,primary,hit]],
  other_only:[0,true,1,10,[1,false,71,primary],hit],
  charge:[0,true,1,10,[1,false,71,2],hit],
  mixed:[0,true,1,10,[1,false,71,-3,2],hit],
  split:[0,true,1,3,[0,false,4,-25],7],
  remote:[0,false,1,25,hit], local:[0,false,1,primary,25],
  early:[0,false,4,-25,primary], late:[0,false,4,primary,-25],
};
const samples={};
function exercise(key,plan,mutate){
  const held=tree(plan,true,mutate),direct=tree(plan,false,mutate);
  assert.equal(JSON.stringify(held.events),JSON.stringify(direct.events),key);
  assert.equal(held.mark.error,null,key);
  assert.equal(held.replay.late_live_reads,0,key);
  assert.equal(held.ack.acknowledged,held.events.length,key);
  assert.equal(held.batch.transactions_open,0,key);
  samples[key]=held;
}
for(const [key,plan] of Object.entries(plans))exercise(key,plan);
for(const key of ['uid','instance','operation','resource','balance']){
  exercise(key,plans.nested,({f,m,t,targets,player})=>{
    if(player)return;
    if(key==='uid')f.write(t.add(0x18),901);
    if(key==='instance')f.write(m.add(0x10),targets[0]);
    if(key==='operation')f.write(m.add(0x68),72);
    if(key==='resource')f.write(m.add(0x60),5);
    if(key==='balance')f.write(t.add(0x40),94n<<32n);
  });
}
console.log(JSON.stringify(samples));
""")


def resolve(sample):
    events = sample['events']
    hp, _ = atomic_settlement_resolutions(events, 8, 8, baseline_sequence=0)
    body = events[-1]['proof']['atomic_hp_commit']
    journal = resource_journal(body)
    assert all('damage_type' not in frame and 'source' not in frame for frame in journal['frames'])
    return body, hp, replay_resources(journal)


@pytest.mark.parametrize('case,count', [
    ('early', 1), ('late', 1), ('remote', 1), ('same', 1), ('split', 1),
    ('siblings', 1), ('repeated', 1), ('later', 1), ('nested', 2), ('before', 2),
    ('unknown', 2), ('actor', 2), ('held', 2), ('stationary', 2), ('last', 2), ('cross', 3),
])
def test_only_the_writing_hit_can_receive_its_debit(windows, case, count):
    body, hp, trace = resolve(windows[case])
    assert list(hp.values()) == [10] * count
    assert not trace.breaks
    assert trace.withheld == ({0} if case == 'remote' else set())
    assert windows[case]['batch']['ledger_coverage']['orphan_hp'] == (25 if case == 'remote' else 0)
    for window in body['intervals']:
        if window['version'] == 6:
            closing = window['exit_witness']
            assert closing['target_uid'] == '802'
            assert closing['target_instance'] == body['targets'][1]['target_instance']
            assert trace.writes[closing['last_write']][1] == 1
            assert window['frame_id'] not in trace.debits


def test_event_cursor_is_not_a_write_or_a_clock_advance(windows):
    body, _, trace = resolve(windows['repeated'])
    assert [w['version'] for w in body['intervals']] == [6, 6, 6, 4]
    a, b, c, hit = body['intervals']
    assert all(w['entry_sequence'] == w['exit_sequence'] == 0 for w in (a, b, c))
    assert [w['exit_witness']['last_write'] for w in (a, b, c)] == [0, 1, 2]
    assert hit['entry_sequence'] == 0 and hit['exit_sequence'] == 1
    assert trace.recoveries == {2: 3, 3: 3, 4: 3, 1: 25}
    assert trace.debits == {5: 10}


@pytest.mark.parametrize('case', ['other_only', 'charge', 'mixed', 'uid', 'instance',
                                  'operation', 'resource', 'balance'])
def test_rejected_window_does_not_contaminate_the_other_instance(windows, case):
    body, hp, trace = resolve(windows[case])
    assert trace.withheld == {1} and not body['intervals']
    assert hp == ({1: 10, 2: None, 3: 10} if case == 'other_only' else {1: None, 2: 10})
    assert windows[case]['batch']['ledger_coverage']['orphan_hp'] == (2 if case in ('mixed', 'charge') else 0)


def alter(sample):
    records = deepcopy(sample['events'])
    body = records[-1]['proof']['atomic_hp_commit']
    window = body['intervals'][0]
    return records, body, window, window['exit_witness']


@pytest.mark.parametrize('attribute,value', [
    ('target_uid', '801'), ('target_instance', '0xdeadbeef'), ('target_cid', 'enemy_other'),
    ('last_write', 0), ('last_write', True), ('last_write', 2), ('frames_seen', 2),
    ('frames_seen', 4), ('frames_seen', 3.0), ('unexpected', 0),
])
def test_resource_exit_binds_the_last_write_and_call_order(windows, attribute, value):
    events, body, _, end = alter(windows['nested'])
    end[attribute] = value
    with pytest.raises(ValueError, match='atomic HP'):
        atomic_settlement_resolutions(events, 8, 8)
    with pytest.raises(ValueError, match='atomic HP'):
        replay_resources(resource_journal(body))


@pytest.mark.parametrize('fault', ['old', 'missing', 'future', 'previous', 'rewind', 'closing',
                                   'payable', 'zero', 'swapped', 'entry', 'secondary'])
def test_no_borrowing_or_version_promotion(windows, fault):
    events, body, window, end = alter(windows['last'])
    if fault == 'old':
        window['version'] = 5
    elif fault == 'missing':
        del window['exit_witness']
    elif fault == 'future':
        window['exit_sequence'] = 1
    elif fault == 'previous':
        end['last_write'] = 0
    elif fault == 'rewind':
        events, body, window, end = alter(windows['cross'])
        window['exit_sequence'] = 1
    elif fault == 'closing':
        window['hp_after'] += 1
    elif fault == 'payable':
        body['frames'][1]['event_sequence'] = 1
    elif fault == 'zero':
        # A stationary call counts. Discarding it must break the last-writer receipt.
        del body['transfers'][2]
        for node in body['frames']:
            node['hp_span'] = [n - int(n > 2) for n in node['hp_span']]
    elif fault == 'swapped':
        events, body, window, end = alter(windows['repeated'])
        body['intervals'][0], body['intervals'][1] = body['intervals'][1], body['intervals'][0]
    elif fault == 'entry':
        window['entry_sequence'] = True
    elif fault == 'secondary':
        window['target_cid'] = 'enemy_other'
        end['target_cid'] = 'enemy_other'
    with pytest.raises(ValueError, match='atomic HP'):
        atomic_settlement_resolutions(events, 8, 8)


@pytest.mark.parametrize('case,total', [('siblings', 10), ('nested', 20), ('cross', 30), ('mixed', 10)])
def test_only_verified_owners_reach_the_final_archive(windows, tmp_path, case, total):
    stats = terminal_history_roundtrip(windows[case], tmp_path, capability=8)
    row = stats['rows'][ROOT_CID]['settled_damage']
    assert row['known_hp_damage'] == total
