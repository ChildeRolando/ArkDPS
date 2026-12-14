"""Independent scope check for the small legacy weak-reference-header patch."""
import json
from pathlib import Path
import subprocess
import pytest
ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture(scope='module')
def reports():
    script="""
const {setup}=require('./tests/event_probe_shield_total_fixture'),out={};
for(const enabled of [false,true]){
 const {f}=setup({newFlag:enabled}),s=f.unit('char_header_review',77),t=f.unit('enemy_header_review',88),m=f.modifier(s,t,9,0,1);
 const read=(p,method)=>{try{return String(p[method]())}catch{return null}};
 const klass=f.totalClasses.Modifier,meta=f.fieldTables.get(klass.toString()),sourceGetter=[];
 for(let i=0;i<meta.count;i++){
  const field=meta.table.add(i*32);
  if(field.readPointer().readCString()==='__Hotfix0_get_source'){
   const offset=field.add(24).readS32();
   sourceGetter.push({offset,value:read(klass.add(0xb8).readPointer().add(offset),'readPointer')});
  }
 }
 const before={cachedPtr:read(s.add(0x10),'readPointer'),sourceCache:read(m.add(8),'readU32'),targetCache:read(m.add(0x18),'readU32'),amount:read(m.add(0x30),'readS64')};
 f.write(s.add(0x18),78);f.write(t.add(0x18),89);
 out[enabled?"on":"off"]={before,sourceGetter,after:{sourceCache:read(m.add(8),'readU32'),targetCache:read(m.add(0x18),'readU32'),amount:read(m.add(0x30),'readS64')}};
}
process.stdout.write(JSON.stringify(out));
"""
    run=subprocess.run(['node','-e',script],cwd=ROOT,capture_output=True,text=True,encoding='utf8',timeout=30)
    assert run.returncode==0,run.stderr[-4000:]
    return json.loads(run.stdout)

def test_new_flag_headers_are_valid_inputs_without_amount_or_fresh_identity_repair(reports):
    row=reports['on']
    assert row['before']==dict(cachedPtr='0x1',sourceCache='77',targetCache='88',amount=str(9*(1<<32)))
    assert row['after']==dict(sourceCache='77',targetCache='88',amount=str(9*(1<<32)))
    assert row['sourceGetter']==[dict(offset=0xe8,value='0x0')]

def test_feature_off_keeps_the_original_raw_pointer_only_fixture_shape(reports):
    row=reports['off']
    assert row['before']==dict(cachedPtr=None,sourceCache=None,targetCache=None,amount=str(9*(1<<32)))
    assert row['after']==dict(sourceCache=None,targetCache=None,amount=str(9*(1<<32)))
    assert row['sourceGetter']==[]
