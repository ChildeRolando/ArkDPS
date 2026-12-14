"""Frozen independent typed layout works in CI without a game installation."""
import json
from pathlib import Path
import pytest

LAYOUT=json.loads((Path(__file__).parent/'fixtures/atomic/shield-native-copy-witness-layout.json').read_bytes())

@pytest.mark.parametrize('name,size,pointers',[
    ('modifier',0x98,[0,0x10,0x20,0x58]),
    ('snapshot',0x100,[0,8,0x10,0x18,0x20,0x30,0x40,0x78,0xb8,0xc0,0xc8,0xf8]),
    ('block_node',0x38,[0,8,0x20]),
])
def test_pinned_typed_lanes_cover_every_raw_byte_once_without_guessing_pointers(name,size,pointers):
    row=LAYOUT[name];assert row['size']==size
    coverage=[0]*size
    for lane in row['lanes']:
        assert 0<=lane['offset']<size and 0<lane['bytes']<=size-lane['offset']
        for off in range(lane['offset'],lane['offset']+lane['bytes']):coverage[off]+=1
    assert coverage==[1]*size
    assert [p['offset']for p in row['pointer_lanes']]==pointers
    assert all(p['bytes']==8 for p in row['pointer_lanes'])
    assert {p['offset']for p in row['pointer_lanes']}=={p['offset']for p in row['lanes']if 'type'not in p}

def test_pointer_lanes_match_pinned_boxed_metadata_and_nested_value_type_offsets():
    def raw(key):return {r['name']:r['boxed_offset']-0x10 for r in LAYOUT['metadata_fields'][key]}
    modifier=raw('modifier');snapshot=raw('snapshot');attack=raw('attack_info')
    assert [modifier[k]for k in('m_source','m_target','m_originalSource','customKeys')]==[0,0x10,0x20,0x58]
    assert snapshot['modifier']==0x20 and snapshot['atkInfo']==0xd0
    assert [snapshot[k]for k in('source','target','buff','ability','projectile','tile','mainTarget','mainBuff')]==[0,8,0x10,0x18,0xb8,0xc0,0xc8,0xf8]
    assert attack==dict(damageType=0,originAtk=8,atk=0x10,atkScale=0x18,atkAddition=0x20)
    assert LAYOUT['modifier']['closing_mutable']==[dict(offset=0x48,bytes=8,name='realDelta')]
    assert len(LAYOUT['pe_sha256'])==len(LAYOUT['metadata_sha256'])==64
    node={r['name']:r['boxed_offset']for r in LAYOUT['metadata_fields']['block_node']}
    assert node['_specifyBlockEffect']==0x20 and node['_useSource']==0x28 and node['_showShieldUI']==0x38
    assert next(r for r in LAYOUT['block_node']['lanes']if r['name']=='_useSource')['bytes']==1
    assert LAYOUT['object_header_abi']['checks'][-1]==dict(rva='0x414c35',bytes='f0480fb17e08')
