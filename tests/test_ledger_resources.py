"""A resource journal must survive erasure of actor, type and payment fields."""
from collections import Counter
from copy import deepcopy
import json

import pytest

from atomic_hp import atomic_settlement_resolutions
from atomic_resources import replay_resources, resource_journal
from test_atomic_accumulator import node


def peel(body):
    journal = resource_journal(body)
    text = json.dumps(journal)
    for key in ('source', 'source_character_uid', 'source_instance_uid', 'damage_type',
                'nominal', 'mitigation', 'terminal', 'hp_loss', 'source_status'):
        assert f'"{key}"' not in text
    return replay_resources(journal)


@pytest.fixture(scope='module')
def observed():
    return node("""
const {run}=require('./tests/ledger_elemental_fixture');
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
const assert=require('node:assert/strict');
const samples={};
for(const [key,options] of Object.entries({
    named:{type:77,actor:true}, anonymous:{type:-17}, shield:{type:77,layers:[50]},
    ordinary:{type:1,actor:true}, elemental:{type:5}, conflict:{type:5,fault:'unit_exit'},
    late:{type:5,fault:'apply_exit'}, stale:{fault:'cached'}, plain:{type:77,fault:'no_bar'}})){
  const cfg={layers:[5,8],...options}, first=run(cfg), direct=run({...cfg,owned:false});
  assert.equal(first.mark.error,null);
  assert.equal(JSON.stringify(first.events),JSON.stringify(direct.events));
  assert.equal(first.replay.late_live_reads,0);
  assert.equal(first.ack.acknowledged,first.events.length);
  samples[key]=first.events;
}
const {f,source,spawn,apply,writeHp,enemy}=harness({main:true,hitEvidence:true,shieldExecute:true});
const victim=enemy('enemy_resource',901);
writeHp(victim,100);
f.context.atomicReadSourceReference=()=>({status:'unavailable',reason:'source_evidence_unavailable',candidate:null});
const parent=spawn(f.modifier(source,victim,30,0,1),victim);
writeHp(victim,70);apply.onLeave.call(parent);
assert.equal(f.mark().error,null);
samples.unreadable=f.context.rpc.exports.readEvents(0,f.mark().sequence).events;
console.log(JSON.stringify(samples));
""")


@pytest.mark.parametrize('case,mode,hp', [
    ('named', 'instance', 27), ('anonymous', 'explicit_null', 27), ('plain', 'explicit_null', 27),
    ('shield', 'explicit_null', 0), ('conflict', 'conflict', 27), ('late', 'conflict', 27),
    ('stale', 'conflict', 27), ('unreadable', 'unreadable', 30),
])
def test_resource_only_owners_never_supply_a_payment(observed, case, mode, hp):
    events = observed[case]
    assert atomic_settlement_resolutions(events, 8, 8) == ({}, {})
    body = events[-1]['proof']['atomic_hp_commit']
    assert not body['components'] and all(f['event_sequence'] is None for f in body['frames'])
    observation, = body['observations']
    assert observation['source_status'] == mode
    trace = peel(body)
    assert trace.withheld == {0}
    assert sum(before - after for _, _, _, before, after, _ in trace.writes) == hp
    assert sum(trace.debits.values()) == hp
    if case in ('named', 'anonymous', 'plain', 'shield'):
        assert trace.complete_shields == {observation['frame_id']}
        assert trace.absorption == {observation['frame_id']: 40 - hp}
    if case == 'late':
        assert not trace.complete_shields
        assert trace.absorption == {observation['frame_id']: 13}


def test_same_observed_amounts_across_interpreters(observed):
    for name in ('ordinary', 'elemental', 'named', 'anonymous'):
        events = observed[name]
        hp, parts = atomic_settlement_resolutions(events, 8, 8)
        trace = peel(events[-1]['proof']['atomic_hp_commit'])
        assert trace.writes == [(2, 0, 'hp', 100, 73, None)]
        assert trace.debits == {2: 27}
        assert trace.absorption == {2: 13}
        if name in ('ordinary', 'elemental'):
            assert list(hp.values()) == [27]
            assert [item.shield for item in parts.values()] == [13]
        else:
            assert not hp and not parts


@pytest.mark.parametrize('fault', ['owner', 'paid', 'claim', 'duplicate', 'scope', 'root', 'block',
                                   'alias', 'overlap', 'empty', 'fake', 'payment'])
def test_reject_mixed_or_fabricated_receipts(observed, fault):
    events = deepcopy(observed['named'])
    body = events[-1]['proof']['atomic_hp_commit']
    item, = body['observations']
    if fault == 'owner':
        item['frame_id'] = 99
    elif fault == 'paid':
        body['targets'][0]['verified'] = True
    elif fault == 'claim':
        item['nominal'] = 40
    elif fault == 'duplicate':
        body['observations'].append(item)
    elif fault == 'scope':
        item['source_status'] = 'explicit_null'
    elif fault == 'root':
        events.append({**events[-1], 'sequence': events[-1]['sequence'] + 1})
    elif fault == 'block':
        item['hit_accumulator']['blocks'][0]['return_bits'] = '0'
    elif fault == 'alias':
        body['frames'][-1]['target_uid'] = '502'
    elif fault == 'overlap':
        body['transfers'][0][0] = body['root_frame_id']
    elif fault == 'empty':
        body['observations'] = []
    elif fault == 'fake':
        item['source_status'] = 'invented'
    elif fault == 'payment':
        events = deepcopy(observed['ordinary'])
        events[-1]['proof']['atomic_hp_commit']['observations'] = [item]
    with pytest.raises(ValueError, match='atomic HP'):
        atomic_settlement_resolutions(events, 8, 8)


@pytest.fixture(scope='module')
def grid():
    return node("""
const assert=require('node:assert/strict');
const {harness}=require('./tests/event_probe_atomic_ledger_fixture');
function run({depth, pattern, close, reverse}) {
  const {f, source, explicit, apply, writeHp, enemy, spawn, hp} =
    harness({main:true, hitEvidence:true, shieldExecute:true});
  const a=enemy('enemy_balance',501), b=enemy('enemy_balance',502);
  writeHp(a,100); writeHp(b,100);
  const targets=reverse?[b,a]:[a,b], last=new Map([[a,100],[b,100]]);
  const stack=[];
  const delta=(t,n)=>{writeHp(t,last.get(t)-n); last.set(t,last.get(t)-n);};
  for(let i=0;i<depth;i++) {
    const target=targets[pattern==='same'?0:pattern==='alternate'?i%2:i?1:0];
    stack.push([spawn(f.modifier(i%2?explicit:source,target,100,0,1),target),target]);
    if(!reverse)delta(target,1);
  }
  const leaf=stack.at(-1)[1];
  if(close){
    const w={threadId:1}, d={threadId:1}, finish=f.callback('OnFinish',f.enemyClass);
    hp.onEnter.call(w,[leaf]);f.write(leaf.add(0x40),0n);f.write(leaf.add(0x158),2);
    finish.onEnter.call(d,[leaf,f.ptr(2)]);finish.onLeave.call(d);hp.onLeave.call(w);
    last.set(leaf,0);
  }
  let once=true;
  while(stack.length){
    const [call,t]=stack.pop();
    if(t!==leaf||!close)delta(t,reverse?2:1);
    else if(close==='rewrite'&&once){delta(t,0);once=false;}
    apply.onLeave.call(call);
    if(once&&stack.length&&stack.at(-1)[1]===leaf&&['parent','restore'].includes(close)){
      if(close==='restore')delta(leaf,-7);
      delta(leaf,last.get(leaf));once=false;
    }
  }
  const mark=f.mark();
  assert.equal(mark.error,null);
  const events=f.context.rpc.exports.readEvents(0,mark.sequence).events;
  assert.equal(f.context.rpc.exports.ackEvents(mark.sequence).acknowledged,mark.sequence);
  return events;
}
const grid=[];
for(const depth of [2,3,5,9])for(const pattern of ['same','alternate','other'])
  for(const close of [false,'finish','rewrite','parent','restore'])for(const reverse of [false,true]){
    if(['parent','restore'].includes(close)&&pattern==='alternate')continue;
    if(['parent','restore'].includes(close)&&pattern==='other'&&depth===2)continue;
    const cfg={depth,pattern,close,reverse};grid.push([cfg,run(cfg)]);
  }
console.log(JSON.stringify(grid));
""")


def test_nested_order_and_lifetime_use_the_same_owner_rule(grid):
    assert len(grid) == 100
    for cfg, events in grid:
        hp, _ = atomic_settlement_resolutions(events, 8, 8)
        body = events[-1]['proof']['atomic_hp_commit']
        assert len(body['frames']) == cfg['depth']
        trace = peel(body)
        denied = cfg['close'] in ('rewrite', 'parent', 'restore')
        leaf = body['frames'][-1]['target_index']
        assert trace.withheld == ({leaf} if denied else set()), cfg
        assert set(trace.breaks) == trace.withheld, cfg
        spans = trace.interrupted_spans()
        assert set(spans) == trace.withheld, cfg
        if denied:
            span = spans[leaf]
            cut = trace.breaks[leaf][0]
            assert span['cursor'] == cut and span['cause'] == trace.breaks[leaf][1]
            assert span['before'] == [i for i in range(cut) if trace.writes[i][1] == leaf]
            assert span['after'] == [i for i in range(cut, len(trace.writes)) if trace.writes[i][1] == leaf]
            at, reason = trace.breaks[leaf]
            assert reason == 'post_finish_hp_setter'
            assert trace.writes[at - 1][2] == 'finish'
            assert trace.writes[at][3:5] == (0, 7 if cfg['close'] == 'restore' else 0)
        totals = Counter()
        for owner, _, kind, before, after, _ in trace.writes:
            if after < before and kind != 'rebase':
                totals[owner] += before - after
        assert trace.debits == totals
        assert len(hp) == cfg['depth']
        for frame in body['frames']:
            amount = None if frame['target_index'] in trace.withheld else totals[frame['frame_id']]
            assert hp[frame['event_sequence']] == amount, cfg


@pytest.mark.parametrize('fault', ['target', 'origin', 'offset', 'cause', 'repeat', 'paid'])
def test_lifecycle_interruptions_cannot_authorize_or_cross_targets(grid, fault):
    events = deepcopy(next(events for cfg, events in grid if cfg['close'] == 'parent'
                           and cfg['pattern'] == 'other'))
    body = events[-1]['proof']['atomic_hp_commit']
    item, = body['interruptions']
    if fault == 'target':
        item[0] = 0
    elif fault == 'origin':
        item[1] = -1
    elif fault == 'offset':
        item[2] = item[1]
    elif fault == 'cause':
        item[3] = 'unsupported'
    elif fault == 'repeat':
        body['interruptions'].append(item)
    elif fault == 'paid':
        body['targets'][item[0]]['verified'] = True
    with pytest.raises(ValueError):
        atomic_settlement_resolutions(events, 8, 8)


@pytest.mark.parametrize('version', [7, 8])
def test_historical_components_keep_their_source_contract(observed, version):
    events = deepcopy(observed['elemental' if version == 8 else 'ordinary'])
    original = atomic_settlement_resolutions(events, 8, 8)
    fact, = events[-1]['proof']['atomic_hp_commit']['components']
    assert fact['version'] == 9 and 'source_mode' not in fact
    fact['version'] = version
    if version == 8:
        fact['source_mode'] = 'explicit_null'
    assert atomic_settlement_resolutions(events, 8, 8) == original
    fact['source_mode'] = 'instance'
    with pytest.raises(ValueError):
        atomic_settlement_resolutions(events, 8, 8)


def test_explicit_null_requires_a_present_reference_and_unit(observed):
    events = deepcopy(observed['elemental'])
    fact, = events[-1]['proof']['atomic_hp_commit']['components']
    assert fact.pop('source_instance_uid') is None
    with pytest.raises(ValueError):
        atomic_settlement_resolutions(events, 8, 8)


def _writer_sequence(events, claims):
    body = events[-1]['proof']['atomic_hp_commit']
    (target, origin, cursor, _), = body['interruptions']
    owner, _, _, _, sequence = body['transfers'][origin]
    body['write_windows'] = [dict(version=1, target=target, origin=origin, sequence=sequence,
                                  owner=owner, cut=False,
                                  edges=[[tag, cursor, claim, None]
                                         for tag, claim in zip((1, -1, 0), claims)])]


@pytest.mark.parametrize('pattern', ['same', 'alternate', 'other'])
@pytest.mark.parametrize('reverse', [False, True])
def test_active_inner_frame_shields_its_ancestor_at_the_same_cursor(grid, pattern, reverse):
    events = deepcopy(next(stream for cfg, stream in grid if cfg == dict(
        depth=5, pattern=pattern, close='rewrite', reverse=reverse)))
    body = events[-1]['proof']['atomic_hp_commit']
    target = body['frames'][-1]['target_index']
    parent, child = [frame['frame_id'] for frame in body['frames'] if frame['target_index'] == target][-2:]
    path = peel(body).interrupted_spans()[target]['owner_path']
    assert path == [child]
    # The parent span contains the position, but the child owns both
    # surrounding transfers. A missing observation cannot expose the parent.
    _writer_sequence(events, [None, parent, None])
    with pytest.raises(ValueError, match='impossible writer order'):
        peel(body)
    with pytest.raises(ValueError, match='impossible writer order'):
        atomic_settlement_resolutions(events, 8, 8)


@pytest.mark.parametrize('depth,pattern', [(2, 'same'), (3, 'other'), (9, 'same')])
@pytest.mark.parametrize('reverse', [False, True])
def test_return_to_parent_at_same_transfer_cursor_is_one_way(grid, depth, pattern, reverse):
    events = deepcopy(next(stream for cfg, stream in grid if cfg == dict(
        depth=depth, pattern=pattern, close='parent', reverse=reverse)))
    body = events[-1]['proof']['atomic_hp_commit']
    target = body['frames'][-1]['target_index']
    parent, child = [frame['frame_id'] for frame in body['frames'] if frame['target_index'] == target][-2:]
    original, _ = atomic_settlement_resolutions(events, 8, 8)
    assert peel(body).interrupted_spans()[target]['owner_path'] == [child, parent]
    for order in ([child, parent, parent], [child, None, parent], [child, child, child], [None] * 3):
        _writer_sequence(events, order)
        assert peel(body).withheld == {target}
        assert atomic_settlement_resolutions(events, 8, 8)[0] == original
    for order in ([parent, None, child], [child, parent, child], [parent, child, parent]):
        _writer_sequence(events, order)
        with pytest.raises(ValueError, match='impossible writer order'):
            peel(body)
        with pytest.raises(ValueError, match='impossible writer order'):
            atomic_settlement_resolutions(events, 8, 8)


def test_empty_sibling_spans_can_restore_the_parent_but_not_a_closed_sibling():
    # No hit labels or reported amounts. All transitions are at cursor 1.
    def frame(owner, parent, start, end, before):
        return dict(frame_id=owner, parent_frame_id=parent, target_index=0, target_uid='1',
                    event_sequence=None, hp_span=[start, end], hp_endpoints=[before, 0])

    body = dict(root_frame_id=7, frames=[frame(7, 0, 0, 2, 5), frame(19, 7, 1, 1, 0),
                                        frame(31, 7, 1, 1, 0)],
                targets=[dict(target_uid='1', target_instance='a', verified=False, hp_before=5, hp_after=0,
                              total_hp_debit=5, total_hp_heal=0, total_maxhp_rebase=0)],
                transfers=[[7, 'finish', 5, 0, 1], [7, 'hp', 0, 0, None]], intervals=[], components=[],
                interruptions=[[0, 0, 1, 'post_finish_hp_setter']])
    window = dict(version=1, target=0, origin=0, sequence=1, owner=7, cut=False)
    body['write_windows'] = [window]
    for valid, order in ((True, [7, 19, 7]), (True, [19, 7, 31]), (True, [19, None, 31]),
                         (False, [31, None, 19]), (False, [19, 7, 19])):
        window['edges'] = [[tag, 1, owner, None] for tag, owner in zip((1, -1, 0), order)]
        if valid:
            trace = replay_resources(body)
            assert trace.interrupted_spans()[0]['owner_path'] == [7, 19, 7, 31, 7]
            assert trace.withheld == {0}
        else:
            with pytest.raises(ValueError, match='impossible writer order'):
                replay_resources(body)
