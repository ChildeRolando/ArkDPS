'use strict';
// Independent stock-native numerical/copy oracle. No producer, SPECS or
// successful certificate is imported. See the pinned byte provenance fixture.
const provenance=require('./fixtures/atomic/shield-native-branch-provenance.json');
const provenanceRef={domain:provenance.domain,pe_sha256:provenance.pe_sha256,metadata_sha256:provenance.metadata_sha256,
 primitives:Object.fromEntries(Object.entries(provenance.primitive_proofs).map(([name,row])=>[name,row.bytes_sha256]))};
const SCALE=1n<<32n,MIN=-(1n<<63n),MAX=(1n<<63n)-1n;
const FP_EPS=42950n; // FP.EN5 = nearest integer of (1<<32)/100000.
const copy=x=>({...x});
const raw=value=>{
 if(typeof value==='bigint')return value;
 if(typeof value==='string'&&/^(0|-?[1-9][0-9]*)$/.test(value))return BigInt(value);
 throw TypeError('Raw FP must be a canonical signed decimal string or BigInt');
};
function checked(value){if(value<MIN||value>MAX)throw RangeError('signed FP64 overflow');return value;}
function fixed(value){
 if(typeof value!=='number'||!Number.isSafeInteger(value))throw TypeError('fixed() accepts exact integer convenience inputs');
 return checked(BigInt(value)*SCALE);
}
function fpFromFloat(value){
 if(typeof value!=='number'||!Number.isFinite(value))throw TypeError('Native Blackboard number must be finite');
 // FromFloat6a5c130: mulss by2^32, then cvttss2si (truncate toward0).
 const scaled=Math.fround(Math.fround(value)*4294967296);
 if(!Number.isFinite(scaled)||scaled<Number(MIN)||scaled>=9223372036854775808)
  return MIN; // cvttss2si indefinite integer, never a valid positive authority.
 return BigInt(Math.trunc(scaled));
}
function fpAsFloat(value){
 // AsFloat6a5c040 rounds cvtsi2ss first, then a separate mulss by2^-32.
 let n=checked(raw(value)),sign=1;if(n<0n){n=-n;sign=-1;}
 let integer;
 if(n<(1n<<24n))integer=Number(n);
 else{
  const shift=BigInt(n.toString(2).length-24),half=1n<<(shift-1n);
  let mantissa=n>>shift;const rest=n&((1n<<shift)-1n);
  if(rest>half||(rest===half&&(mantissa&1n)))mantissa++;
  integer=Number(mantissa)*Math.pow(2,Number(shift));
 }
 return Math.fround(sign*integer*Math.pow(2,-32));
}
const i64=value=>BigInt.asIntN(64,value);
const add=(a,b)=>i64(a+b),sub=(a,b)=>i64(a-b);
const abs=value=>value===MIN?MAX-1n:value<0n?-value:value;
const isZero=value=>abs(value)<FP_EPS;
const leZero=value=>value<FP_EPS;
const indexInMask=(index,mask)=>((1<<(index&31))&mask)===(1<<(index&31));
function modifier(input={}){
 if(input.ignore_for_sp!==undefined&&typeof input.ignore_for_sp!=='boolean')throw TypeError('Modifier ignore_for_sp is a native boolean input');
 return {value:checked(raw(input.value_bits??input.value??fixed(40))),extra:checked(raw(input.extra_bits??input.extra??0n)),
  delta_type:input.delta_type??1,target_type:input.target_type??0,damage_type:input.damage_type??1,
  apply_way:input.apply_way??0,cancel:input.cancel??0,ignore_cancel:input.ignore_cancel??0,
  ignore_miss:input.ignore_miss??0,ignore_for_sp:input.ignore_for_sp??false,flags:input.flags??0};
}
const snapshot=value=>Object.fromEntries(Object.entries(value).map(([k,v])=>[k,typeof v==='bigint'?v.toString():v]));

function executeBlock(input={}){
 if('absorbed'in input||'predicateOutcome'in input||'absorbed_bits'in input)
  throw TypeError('Native-derived results cannot be supplied to the oracle');
 const nodeKeys=new Set(['dynamic','fixed','negative','show_number','filter_damage','damage_mask','filter_apply','apply_filter']);
 if(Object.keys(input.node??{}).some(key=>!nodeKeys.has(key)))throw TypeError('Unsupported ActionNode input is outside the stock model');
 if(input.blackboard!==null&&Object.entries(input.blackboard??{}).some(([key,value])=>!['dynamic','value'].includes(key)||typeof value!=='number'||!Number.isFinite(value)))
  throw TypeError('Only declared canonical numeric Blackboard keys dynamic/value are modeled');
 const node={dynamic:true,fixed:false,negative:false,show_number:false,filter_damage:false,
  damage_mask:0,filter_apply:false,apply_filter:0,...input.node};
 const bb={...input.blackboard};
 const prefix=input.holder_prefix??'block0',outer=modifier(input.modifier),local=copy(outer);
 const steps=[],branches=[],unknown=[];let assignCopy=null,resource=null,absorbed=null;
 const out={version:1,provenance:provenanceRef,steps,branches,unknown,holder_prefix:prefix,
  initial:snapshot(outer),assign_count:0,returned:null,blackboard_before:{...bb}};
 const step=(op,holder,value={},rva=null)=>steps.push({order:steps.length+1,op,holder,...value,...(rva?{rva}:{})});
 const observe=(op,holder,value,rva)=>step(op,holder,{modifier:snapshot(value)},rva);
 const cancelled=value=>value.delta_type===0||isZero(value.value);
 const query=(holder,value,rva)=>{
  const result=cancelled(value);step('get_isCancelled',holder,{modifier:snapshot(value),returned:result},rva);return result;
 };
 const reject=(branch,rva)=>{
  branches.push(branch);step('block_return',prefix+'.snapshot',{returned:false,modifier:snapshot(outer)},rva);
  out.returned=false;return finish();
 };
 function finish(){
  out.final=out.returned===null?null:snapshot(outer);out.local=snapshot(local);out.assign_copy=assignCopy?snapshot(assignCopy):null;
  out.resource_bits=resource===null?null:resource.toString();out.absorbed_bits=absorbed===null?null:absorbed.toString();
  out.blackboard_after={...bb};out.positive_layers=absorbed!==null&&absorbed>0n?[absorbed.toString()]:[];
  out.total_candidate_bits=out.returned===null?null:outer.extra.toString();out.numeric_schedule_complete=out.returned!==null;
  out.positive_math_domain=unknown.length===0&&resource!==null&&resource>=0n&&absorbed>=0n;
  return out;
 }
 observe('block_enter',prefix+'.snapshot',outer,'0x116dba0');
 if(input.hotfixes?.length){unknown.push('hotfix');branches.push('execute_hotfix');out.returned=null;return finish();}
 if(query(prefix+'.snapshot',outer,'0x116dcf7'))return reject('cancelled_or_zero','0x116e425');
 const damage=outer.damage_type!==0&&outer.damage_type!==4&&outer.target_type===0;
 step('get_isDamage',prefix+'.snapshot',{returned:damage},'0x116dd1f');
 if(!damage)return reject('not_damage','0x116e425');
 if(node.filter_damage&&!indexInMask(outer.damage_type,node.damage_mask))return reject('damage_mask_mismatch','0x116e425');
 if(node.filter_apply&&(node.apply_filter&outer.apply_way)!==outer.apply_way)return reject('apply_way_mismatch','0x116e425');
 observe('copy_snapshot_to_local',prefix+'.local',local,'0x116ddb0');
 const reason=node.show_number?4:3;
 const ignore=indexInMask(reason,outer.ignore_cancel);
 step('CheckIgnoreCancel',prefix+'.local',{reason,returned:ignore},node.show_number?'0x116de6c':'0x116de37');
 if(ignore)return reject('ignore_block_reason','0x116e425');
 const incoming=local.value>0n?local.value:0n;
 if(node.dynamic||node.fixed){
  const key=node.dynamic?'dynamic':'value';branches.push(node.dynamic?'dynamic_numeric':'fixed_numeric');
  if(input.blackboard===null){unknown.push('null_blackboard_exception');branches.push('null_exception');return finish();}
  if(bb[key]!==undefined&&typeof bb[key]!=='number')throw TypeError('Only flat numeric Blackboard entries are modeled');
  const value=bb[key]??0;
  resource=fpFromFloat(value);absorbed=incoming<resource?incoming:resource;
  if(resource===0n)branches.push('zero_resource');if(resource<0n){branches.push('negative_resource');unknown.push('negative_resource_authority');}
  assignCopy=copy(local);out.assign_count++;
  step('assign_enter',prefix+'.assign_copy',{modifier:snapshot(assignCopy),resource_bits:resource.toString(),
   absorbed_bits:absorbed.toString()},'0x116e00f');
  const debit=node.negative?assignCopy.value:absorbed;
  const after=sub(resource,debit);if(resource-debit<MIN||resource-debit>MAX)unknown.push('arithmetic_overflow');
  bb.dynamic=fpAsFloat(after);branches.push(node.negative?'assign_debit_incoming':'assign_debit_absorbed');
  step('blackboard_assign',prefix+'.blackboard',{key:'dynamic',before:value,after:bb.dynamic,
   debit_bits:debit.toString(),remaining_bits:after.toString()},node.negative?'0x116e61c':'0x116e5b4');
  observe('assign_leave',prefix+'.assign_copy',assignCopy,'0x116e00f');
 }else{
  branches.push('no_resource');unknown.push('no_resource_authority');absorbed=incoming;
 }
 const remainder=sub(local.value,absorbed),sum=add(local.extra,absorbed);
 if(local.value-absorbed<MIN||local.value-absorbed>MAX||local.extra+absorbed<MIN||local.extra+absorbed>MAX)
  unknown.push('arithmetic_overflow');
 local.extra=sum;observe('local_add_extra',prefix+'.local',local,'0x116e06f');
 const depleted=leZero(remainder);step('MathUtil.LE',prefix+'.local',{
  lhs_bits:remainder.toString(),rhs_bits:'0',epsilon_bits:FP_EPS.toString(),returned:depleted},'0x116e09b');
 if(depleted){
  branches.push(node.show_number?'full_cancel4':'full_cancel3');
  if(input.blackboard===null||input.controller_present===false){unknown.push('null_callback_receiver_exception');branches.push('null_exception');return finish();}
  const refused=query(prefix+'.local',local,'0x951684')||indexInMask(reason,local.ignore_cancel);
  if(!refused){
   local.delta_type=0;step('set_deltaType',prefix+'.local',{value:0},'0x9516d0');
   local.cancel=reason;step('set_cancelReason',prefix+'.local',{value:reason},'0x9516dd');
   step('Cancel_return',prefix+'.local',{returned:true},node.show_number?'0x116e1e5':'0x116e13a');
   if(input.target_live!==false){
    observe('on_block_damage_enter',prefix+'.local',local,node.show_number?'0x116e228':'0x116e17d');
    // Event callback copies are distinct; callers insert independently modeled
    // subscriber action chains between these retained boundaries.
    for(const [index,event]of (input.event54??[]).entries()){
     step('event54_copy',prefix+'.event54.'+index,{modifier:snapshot(local),subscriber:event.id??String(index)},'0x6c3980');
     if(event.actions?.length)unknown.push('nested_event54_actions_not_modeled');
    }
    observe('on_block_damage_leave',prefix+'.local',local,'0x73b470');
   }
  }else{branches.push('cancel_refused');step('Cancel_return',prefix+'.local',{returned:false},'0x9516f5');}
  step('effect_dispatch',prefix+'.local',{effect:input.effect??(node.show_number?'common_buff_parry_02':'common_buff_parry_01')},'0x116e289');
  if(input.effect_override){unknown.push('effect_virtual_override');}
  else if(input.effect_target_kind!=='non_unit'){
   step('TryIgnoreEffect',prefix+'.effect_target',{},'0xb4a040');
   for(const rva of ['0xb4a0d7','0xb4a11d'])step('incidental_get_animator',prefix+'.effect_target',{},rva);
  }
  step('audio_dispatch',prefix+'.local',{name:'ON_DAMAGE_BLOCK'},'0x116e33b');
 }else branches.push('mixed_positive_remainder');
 const desired=depleted?0n:remainder;
 if((local.flags&0x10000)!==0){branches.push('value_locked');unknown.push('value_locked_authority');}
 else local.value=desired;
 step('set_value',prefix+'.local',{requested_bits:desired.toString(),modifier:snapshot(local)},'0x116e381');
 Object.assign(outer,local);observe('snapshot_writeback',prefix+'.snapshot',outer,'0x116e396');
 step('block_return',prefix+'.snapshot',{returned:true,modifier:snapshot(outer)},'0x116e425');out.returned=true;
 return finish();
}
function predicate(blackboard,key='dynamic'){
 if(!['dynamic','value'].includes(key)||Object.entries(blackboard).some(([name,value])=>!['dynamic','value'].includes(name)||typeof value!=='number'||!Number.isFinite(value)))
  throw TypeError('Unsupported predicate Blackboard domain');
 const value=typeof blackboard[key]==='number'?fpFromFloat(blackboard[key]):0n;
 const zero=isZero(value);
 return {key,value_bits:value.toString(),is_zero:zero,returned:zero};
}
function executeLayers(input={}){
 const resources=input.resources??[10,20];if(!Array.isArray(resources)||resources.length>64)throw RangeError('Bounded layer inputs');
 let current=modifier({value_bits:input.incoming_bits??fixed(100),extra_bits:input.extra_bits??0n,...input.modifier});
 const initial=snapshot(current);let closed=true;
 const layers=[];
 for(const [index,resource]of resources.entries()){
  const result=executeBlock({modifier:snapshot(current),blackboard:{dynamic:resource},node:input.nodes?.[index]??{},holder_prefix:'block'+index});
  layers.push(result);if(result.final===null){closed=false;break;}
  // A separate Buff takes a fresh Snapshot of the original Modifier after the
  // previous Buff's own returned Snapshot has actually copied back to it.
  current=modifier(Object.fromEntries(Object.entries(result.final).map(([key,value])=>[key==='value'?'value_bits':key==='extra'?'extra_bits':key,value])));
 }
 return {initial,layers,final:closed?snapshot(current):null,
  absorbed_bits:closed?layers.reduce((n,row)=>n+BigInt(row.absorbed_bits??0),0n).toString():null,
  all_numeric_schedules_closed:closed};
}
module.exports={SCALE,FP_EPS,fixed,raw,fpFromFloat,fpAsFloat,isZero,leZero,modifier,snapshot,executeBlock,predicate,executeLayers};
