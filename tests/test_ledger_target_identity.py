"""One identity rule for HP movement, independent of an inner operation."""
import pytest

from test_atomic_accumulator import node
from test_atomic_hp_interval_integration import terminal_history_roundtrip
from test_ledger_operation_loss import journal


@pytest.fixture(scope='module')
def closing_target():
    return node("""
const {tree}=require('./tests/ledger_owner_roles_fixture');
const assert=require('node:assert/strict'),result={};
for(const edge of ['absent','other'])for(const order of ['first','last','alone']){
  for(const target of (order==='alone'?[0]:[0,1]))for(const move of [16,0,-9]){
    const child=[target,true,2,move];
    const plan=order==='alone'?child:order==='first'?[0,true,1,child,7]:[0,true,1,7,child];
    const read=held=>tree(plan,held,null,({f,m,t,targets,type,phase})=>{
      if(type!==2||phase!=='exit')return;
      f.write(m.add(0x10),edge==='absent'?f.ptr(0):targets[1-target]);
      return ()=>f.write(m.add(0x10),t);
    });
    const direct=read(false),captured=read(true);
    assert.equal(JSON.stringify(captured.events),JSON.stringify(direct.events));
    assert.equal(captured.replay.late_live_reads,0);
    assert(captured.replay.parent_complete.every(Boolean));
    assert.equal(captured.ack.acknowledged,captured.events.length);
    result[[edge,order,target,move].join('/')]=captured.batch;
  }
}
console.log(JSON.stringify(result));
""")


@pytest.mark.parametrize('edge', ['absent', 'other'])
@pytest.mark.parametrize('order,target', [
    ('alone', 0), ('first', 0), ('first', 1), ('last', 0), ('last', 1),
])
@pytest.mark.parametrize('move', [16, 0, -9])
def test_return_conflict_cannot_reread_the_opening_target_or_authorize_its_hit(
        closing_target, edge, order, target, move):
    raw = closing_target[f'{edge}/{order}/{target}/{move}']
    batch, body, trace = journal(raw)
    frame = body['frames'][-1]
    owner = frame['frame_id']
    before = 93 if order == 'last' and not target else 100
    assert frame['event_sequence'] is None
    assert frame['hp_endpoints'] == [before, None]
    assert not body['targets'][target]['verified']
    assert (owner, target, 'hp', before, before - move, None) in trace.writes
    assert batch.hp == ({} if order == 'alone' else {1: 7 if target else None})
    assert bool(batch.gaps) == (move > 0)
    assert raw['enemy_damage_unknown']


@pytest.fixture(scope='module')
def cases():
    return node("""
const {tree}=require('./tests/ledger_owner_roles_fixture');
const assert=require('node:assert/strict'),result={};
function both(plan,key,offset,fault) {
  function once(owned) {
    return tree(plan,owned,null,({f,m,t,type,phase,targets})=>{
      if(type!==71)return;
      if(phase==='entry'&&offset){
        const cell=m.add(offset),prior=cell.readS32();
        f.write(cell,owned?undefined:{valueOf(){throw Error('operation unavailable');}});
        return ()=>f.write(cell,prior);
      }
      const [at,field]=fault.split('-');
      if(phase!==at)return;
      if(field==='uid'){
        const old=t.add(0x18).readU32();f.write(t.add(0x18),919);
        return ()=>f.write(t.add(0x18),old);
      }
      if(field==='class'){
        const old=t.readPointer();f.write(t,f.character);
        return ()=>f.write(t,old);
      }
      if(field==='instance'){
        f.write(m.add(0x10),targets.find(other=>!other.equals(t)));
        return ()=>f.write(m.add(0x10),t);
      }
      if(field==='balance'){
        const addr=t.add(0x40),old=BigInt(addr.readS64().toString());f.write(addr,53n<<32n);
        return ()=>f.write(addr,old);
      }
      throw Error('unknown fault');
    });
  }
  const a=once(false),b=once(true);
  assert.equal(JSON.stringify(a.events),JSON.stringify(b.events),key);
  assert(b.replay.parent_complete.length&&b.replay.parent_complete.every(Boolean),key);
  assert.equal(b.replay.late_live_reads,0,key);
  for(const sample of [a,b]){
    assert.equal(sample.mark.error,null,key);
    assert.equal(sample.mark.atomic_hp_pending_frames,0,key);
    assert.equal(sample.batch.transactions_open,0,key);
    assert.equal(sample.ack.acknowledged,sample.events.length,key);
  }
  result[key]=b;
}
for(const k of [0,1]){
  const root=(step,player)=>{
    const enclosing=[k,true,1,2,[k,player,71,step],3];
    return k===0?enclosing:[0,true,1,enclosing,7];
  };
  for(const amount of [-7,0,19])for(const player of [0,1])for(const offset of [96,104])
    both(root(amount,!!player),[k,amount,player,offset].join('/'),offset,'');
  for(const fault of ['unit-uid','unit-class','exit-uid','exit-instance','exit-class','exit-balance'])
    for(const offset of [0,104])both(root(-7,false),[k,fault,offset].join('/'),offset,fault);
}
both([0,true,1,[1,false,71,-7,[1,true,1,5]],7],'opener',104,'');
console.log(JSON.stringify(result));
""")


@pytest.mark.parametrize('index', [0, 1])
@pytest.mark.parametrize('step', [-7, 0, 19])
@pytest.mark.parametrize('actor', [0, 1])
@pytest.mark.parametrize('offset', [96, 104])
def test_identified_inner_writer_does_not_need_an_operation_to_report_its_balance(
        cases, index, step, actor, offset):
    batch, body, trace = journal(cases[f'{index}/{step}/{actor}/{offset}']['batch'])
    owner, inner = body['frames'][-2:]
    assert inner['event_sequence'] is inner['damage_type'] is None
    assert inner['hp_endpoints'] == [98, 98 - step]
    assert trace.writes[1] == (inner['frame_id'], index, 'hp', 98, 98 - step, None)
    assert trace.debits[owner['frame_id']] == 5
    assert batch.hp[1] == (5 if step <= 0 else None)
    assert bool(batch.gaps) == (step > 0)
    if index:
        assert batch.hp[2] == 7
        assert len(body['intervals']) == int(step <= 0)


@pytest.mark.parametrize('index', [0, 1])
@pytest.mark.parametrize('fault', [
    'unit-uid', 'unit-class', 'exit-uid', 'exit-instance', 'exit-class', 'exit-balance',
])
@pytest.mark.parametrize('offset', [0, 104])
def test_identity_or_balance_disagreement_survives_restoration_and_an_earlier_failure(
        cases, index, fault, offset):
    batch, body, trace = journal(cases[f'{index}/{fault}/{offset}']['batch'])
    assert not body['targets'][index]['verified']
    assert trace.recoveries == {index + 2: 7}
    assert batch.hp[1] is None
    if index:
        assert batch.hp[2] == 7 and not body['intervals']


def test_unclassified_window_opener_cannot_vouch_for_a_return(cases):
    batch, body, _ = journal(cases['opener']['batch'])
    assert batch.hp == {1: None, 2: 7}
    assert body['intervals'] == []


@pytest.mark.parametrize('name,known', [('1/-7/0/104', 12), ('1/unit-uid/104', 7), ('1/19/1/96', 7)])
def test_confirmed_and_denied_amounts_survive_history(cases, tmp_path, name, known):
    saved = terminal_history_roundtrip(cases[name], tmp_path, capability=8)
    assert sum(t['amount'] for t in saved['enemy_damage']['by_uid'].values()) == known
    assert sum(row['settled_damage']['known_hp_damage'] for row in saved['rows'].values()) == known
