// ArkDPS legacy settlement writer. Loaded by the public and pre-C8 profiles only.
// Shared observations, storage and the canonical ledger remain in event_probe_runtime.js.
// Function declarations only. Loading this module never installs a callback.

// The old HP and overkill calculations consult frame totals. Create these
// maps before the first possible scope reset, only in assemblies using them.
function createLegacyShieldFrames(){
 return {amounts:new Map(),unknown:new Map(),clear(){this.amounts.clear();this.unknown.clear();}};
}
function noteLegacyShieldUnknown(frame,targetId){
 const frames=legacyShieldFrames.unknown;
 let set=frames.get(frame);
 if(!set){
  set=new Set();frames.set(frame,set);
  if(frames.size>300)for(const old of frames.keys())if(old<frame-300)frames.delete(old);
 }
 set.add(targetId??'*');
}
function shieldContextUnknown(frame,target,ownerScope=damageSettlementScope){
 if(ownerScope!==damageSettlementScope)return true;
 const set=legacyShieldFrames.unknown.get(frame);
 return !!set&&(set.has('*')||(!!target&&!target.isNull()&&set.has(target.toString())));
}
function noteShield(frame,target,amount,ownerScope=damageSettlementScope){
 if(ownerScope!==damageSettlementScope||!target||target.isNull())return;
 const frames=legacyShieldFrames.amounts;
 let map=frames.get(frame);
 if(!map){map=new Map();frames.set(frame,map);}
 const key=target.toString();map.set(key,(map.get(key)||0)+amount);
 if(frames.size>300)for(const old of frames.keys())if(old<frame-300)frames.delete(old);
}
function shieldTotal(frame,target,ownerScope=damageSettlementScope){
 if(ownerScope!==damageSettlementScope)return 0;
 const map=legacyShieldFrames.amounts.get(frame);
 return map&&target?(map.get(target.toString())||0):0;
}

function captureSettlementFailureSample(scope,when,reason,evidence={}){
 // Diagnostic copies only: never read native memory or authorize a settlement.
 if(!scope||!when||when.settlementScope!==damageSettlementScope)return;
 const anchor=scope.settlementAnchor,point=scope.settlementFailureCheckpoint??{},
  hp=scope.settlementObservedHp??scope.targetSettlementEvidence??scope.settlement?.evidence??{},
  identity=anchor?.identity??evidence,stamp=when.native_autochess_scope;
 const source=typeof scope.source==='string'?scope.source:null,
  sourceUid=Number.isSafeInteger(scope.sourceCharacterUid)?scope.sourceCharacterUid:null,
  target=typeof identity?.target==='string'?identity.target:null,
  targetUid=typeof identity?.target_uid==='string'?identity.target_uid:null,
  targetInstance=typeof identity?.target_instance==='string'?identity.target_instance:null;
 const text=value=>typeof value==='string'?value.slice(0,200):null,
  number=value=>Number.isFinite(value)?value:null;
 const key=JSON.stringify([damageSettlementScope,stamp?.scope_key??null,source,sourceUid,target,targetUid,reason]);
 if(damageSettlementFailureSamples.has(key)||damageSettlementFailureSamples.size>=DAMAGE_SETTLEMENT_FAILURE_SAMPLE_LIMIT)return;
 damageSettlementFailureSamples.set(key,{sequence,frame:when.frame,game_time:when.game_time,
  damage_settlement_scope:damageSettlementScope,reason:text(reason),method:text(scope.name),
  source,source_character_uid:sourceUid,target,target_uid:targetUid,target_instance:targetInstance,
  native_autochess_scope:stamp?{...stamp}:null,
  hp_before:number(point.hpBefore??hp.hp_before??scope.targetHit?.hpBefore??scope.hpBefore),
  hp_after:number(point.hpAfter??hp.hp_after),
  native_signed_delta:number(hp.real_delta??point.real??scope.outputSettlement?.real??scope.real),
  native_amount:number(point.nativeAmount??scope.outputSettlement?.amount??scope.amount),
  shield_absorbed:number(point.absorbed??scope.numericShield),shield_unknown:scope.numericShieldUnknown===true,
  cancel_reason:Number.isSafeInteger(point.cancel)?point.cancel:null,
  nested:point.nested===true||scope.targetSettlementNested===true||!!scope.nestedParentSettlementProof||!!scope.nestedElementalChainProof,
  settlement_ambiguous:scope.settlementAmbiguous===true,target_commit_rejected:scope.targetCommitRejected===true,
  output_ambiguous:scope.outputAmbiguous===true,
  nested_detail:scope.nestedSettlementFailure?text(JSON.stringify(scope.nestedSettlementFailure)):null,
  failure_detail:text(JSON.stringify({v:1,...(scope.settlementDomainFailure??scope.modifierScope?.settlementDomainFailure??{}),
   hp_writer:scope.hpWriterCount>1?'multiple':scope.hpWriterCount===1?'one':'none',
   hp_writer_count:scope.hpWriterCount===undefined?0:
    Number.isSafeInteger(scope.hpWriterCount)&&scope.hpWriterCount>=0&&scope.hpWriterCount<=65535?scope.hpWriterCount:null,
   hp_proof:!!scope.hpWriterEvidence,target_return:scope.targetHit?.commit?.returned===true,
   output:!!scope.outputSettlement}))});
 publicationFailureSamples=null;
}

function finalizeUnverifiedSettlement(scope,when){
 if(!enemyDamageReady)return;
 if(scope.settlementDomainEntry){
  scope.settlementOutsideDomain=settlementScopeQualification(scope,when)==='outside';
  if(scope.settlementOutsideDomain)return;
 }
 if(!scope.settlementCandidate||scope.settlementRecordEmitted||scope.settlementNoConsumption)return;
 let amount=null;
 try{amount=fp(scope.mod.add(0x30));}catch(e){/* Entry evidence still requires an explicit gap. */}
 const a=scope.settlementAnchor;
 if(!scope.settlementFailureReason&&!(amount>0)&&!(a?.entryAmount>0))return;
 const reason=scope.settlementFailureReason||'missing same-hit target or output settlement proof';
 noteSettlementProofGap(scope,when,reason);
 if(settlementScopeQualification(scope,when)!=='potential'||!stableSettlementAnchor(scope,when)){
  captureSettlementFailureSample(scope,when,reason);return;
 }
 // Required amount zero is the pre-existing incomplete-record placeholder,
 // never a certificate of zero HP consumption. Actual and nominal stay absent.
 damageSettlement(scope,a.target,0,when,{identity:a.identity,type:a.type,unverified:true,nativeModifierAmount:amount});
}

// Hook B: genuine HP change; credit the nearest active same-target frame.
// Unattributed changes still move the target ledger so conservation stays
// honest: the total must cover every real debit, attributability or not.
function atomicHpWrite(targetId,hpBefore,hpAfter,threadId){
 if(!atomicLedgerWire||stopped||fatal||!enemyDamageReady||!targetId)return;
 if(!Number.isFinite(hpBefore)||!Number.isFinite(hpAfter))return;
 try{
  // A setter can bracket a whole attack; only writes inside an open frame
  // participate. Outside any transaction this is an ordinary HP change.
  if(!atomicTransactions.size)return;
  const open=atomicOpenTransactionForWrite(targetId,threadId);
  if(!open)return;
  const tx=open.tx;
  const ledger=atomicTouchTarget(tx,targetId,hpBefore,NaN);
  if(!ledger)return;
  if(open.cross)ledger.crossThreadDirty=true;
  // Continuity: this setter's HP-before must equal the last HP this ledger saw
  // after a write. If it does not, a real write happened with no setter call in
  // between — an unhooked path — so this target can never certify conservation.
  if(ledger.lastHpAfter!==null&&Number.isFinite(hpBefore)&&
     Math.abs(ledger.lastHpAfter-hpBefore)>Math.max(ATOMIC_EPSILON,Math.abs(ledger.lastHpAfter)*1e-6))
   ledger.hpDiscontinuity??='hp_before_mismatch';
  const delta=hpAfter-hpBefore,owner=atomicTopFrameForTarget(tx,targetId);
  if(delta<0){
   ledger.totalHpDebit+=-delta;
   if(owner&&!owner.scope.sourceReferenceUnknown){
    if(atomicHpMain&&!atomicHitEvidence&&owner.atomicHpDebit===0)for(const ancestor of tx.stack)
     if(ancestor!==owner&&ancestor.targetId===targetId)ancestor.componentPositiveChild=true;
    owner.atomicHpDebit+=-delta;
   }else ledger.unattributedHpDebit+=-delta;
  }
  else if(delta>0){
   ledger.totalHpHeal+=delta;
   if(atomicHpMain&&!atomicHitEvidence)ledger.componentActivityEpoch=(ledger.componentActivityEpoch??0)+1;
  }
  ledger.hpAfter=hpAfter;ledger.lastHpAfter=hpAfter;
 }catch(e){/* Atomic accounting never blocks the ordinary HP path. */}
}

// Hook C': MaxHP rebase moves HP without being damage; conserve separately.
function atomicMaxHpRebase(targetId,hpBefore,hpAfter,threadId){
 if(!atomicLedgerWire||stopped||fatal||!enemyDamageReady||!targetId)return;
 if(!Number.isFinite(hpBefore)||!Number.isFinite(hpAfter))return;
 try{
  if(!atomicTransactions.size)return;
  const open=atomicOpenTransactionForWrite(targetId,threadId);
  if(!open)return;
  const tx=open.tx,ledger=atomicTouchTarget(tx,targetId,hpBefore,NaN);
  if(!ledger)return;
  if(open.cross)ledger.crossThreadDirty=true;
  // A rebase is itself an observed, accounted move of HP, so it re-anchors the
  // continuity baseline; otherwise the next ordinary setter would look
  // discontinuous even though nothing was missed.
  if(ledger.lastHpAfter!==null&&Math.abs(ledger.lastHpAfter-hpBefore)>ATOMIC_EPSILON)
   ledger.hpDiscontinuity??='max_hp_before_mismatch';
  ledger.totalMaxHpRebase+=hpAfter-hpBefore;ledger.hpAfter=hpAfter;
  if(atomicHpMain&&!atomicHitEvidence)ledger.componentActivityEpoch=(ledger.componentActivityEpoch??0)+1;
  ledger.lastHpAfter=hpAfter;
 }catch(e){/* MaxHP rebase accounting is diagnostic until accepted. */}
}

function atomicFinishedWriterMatches(write,tx,frame,hpBefore){
 const finish=write.atomicFinishWhen,scope=frame.scope,domain=scope.settlementDomainEntry;
 const owner=tx.frames.get(write.atomicOwnerId);
 return !!finish&&write.superseded&&write.atomicTx===tx&&write.thread===tx.thread&&!!owner&&
  frame.uid===write.uid&&domain?.kind==='potential'&&domain.id===write.evidence.target&&hpBefore===0&&
  sameMitigationTime(scope.when,finish)&&matchesOpeningAutoChessScope(owner.scope,finish)&&
  matchesOpeningAutoChessScope(scope,finish);
}

// A legacy output object supplies its raw fields, never the Apply frame's
// authority. Only the still-held lexical Apply caller can grant that binding.
function atomicOutputPendingFrame(owner,output,target,identity,type,when){
 if(!atomicHpMain)return null;
 try{
  const pending=atomicHpPendingFrame(owner),a=owner?.settlementAnchor;
  if(!pending||owner.name!=='Entity.ApplyModifier'||owner.atomicHpReturn!==when||output.modifierScope!==owner||
     pending.tx.thread!==owner.tid||output.tid!==owner.tid||pending.tx.stack.at(-1)!==pending.frame||
     output.name!=='Entity.OnAfterOutputDamage'||!output.mod?.equals(owner.mod)||
     !output.nativeModifierSource?.equals(owner.nativeModifierSource)||
     output.source!==pending.frame.source||
     output.sourceCharacterUid!==pending.frame.sourceCharacterUid||
     !Number.isSafeInteger(owner.nativeSourceInstanceUid)||owner.nativeSourceInstanceUid<=0||
     output.nativeSourceInstanceUid!==owner.nativeSourceInstanceUid||
     captureInvocationRead(owner,()=>verifiedSourceInstance(owner))!==owner.nativeSourceInstanceUid||
     !target?.equals(owner.target)||!output.target?.equals(owner.target)||
     type!==pending.frame.damageType||!a||identity.target!==a.targetId||
     identity.target_uid!==String(pending.frame.uid)||identity.target_instance!==pending.frame.targetId||
     !sameMitigationTime(output.when,when)||!sameMitigationTime(owner.when,when)||
     !sameAtomicScope(owner.when)||!matchesOpeningAutoChessScope(owner,when)||
     !stableSettlementAnchor(owner,when))throw new Error('atomic output owner changed');
  return pending;
 }catch(e){
  const current=output?.modifierScope;
  if(current?.atomicHpReturn===when&&current.tracksModifier&&current.mod&&damageModifier(output.tid,current.mod)===current)
   try{noteSettlementProofGap(current,when,'atomic HP output owner binding unavailable');}catch(e){/* Diagnostic only. */}
  else markDamageSettlementUnknown(when,'atomic HP output owner binding unavailable');
  return null;
 }
}

function activeTargetSettlementOverlap(scope,target){
 const local=activeApplyScopes.get(scope.tid);
 if(activeApplyScopes.size===1&&local?.length===1)return false;
 for(const [thread,calls] of activeApplyScopes){
  let afterParent=thread!==scope.tid;
  for(const call of calls){
   if(call===scope){afterParent=true;continue;}
   // Other targets on this thread can be real ancestors. Only later calls,
   // foreign-thread writers, and any shared Modifier can overlap this hit.
   if(call.mod?.equals(scope.mod)||afterParent&&possiblySameSettlementTarget(call.target,target))return true;
  }
 }
 return false;
}

function beginTargetSettlement(invocation,scope){
 try{
  if(knownNonEnemyTarget(invocation.target))return;
  const hit=scope.targetHit,source=invocation.mod.readPointer();
  if(!hit||!Number.isFinite(hit.hpBefore)||scope.targetHitAmbiguous||!scope.target?.equals(invocation.target)||
     !scope.mod.equals(invocation.mod)||!scope.nativeModifierSource?.equals(source)||
     !hit.uid||hit.uid!==scope.settlementTargetUid||!sameMitigationTime(scope.when,invocation.when))return;
  const type=invocation.mod.add(0x68).readS32();
  if(![1,2,3].includes(type)||invocation.mod.add(0x60).readS32()!==0)return;
  const sourceUid=source.add(0x18).readU32();if(!sourceUid)return;
  hit.commit={source,sourceUid,sourceClass:source.readPointer(),targetClass:hit.target.readPointer(),
    targetKey:targetKey(hit.target),modifier:invocation.mod,entryAmount:invocation.amount,type,
    when:invocation.when,returned:false,invalid:false};
  if(scope.nestedModifierConflict||scope.mitigationModifierReused||activeTargetSettlementOverlap(scope,hit.target)){
   scope.targetSettlementNested=true;
   noteNestedSettlementFailure(scope,'target_entry','overlapping_target_or_modifier');
  }else{
   // The first independent HP observation starts this settlement interval.
   // An already ended writer cannot participate in its subsequent debit.
   if(scope.nestedCrossThreadActivity)scope.nestedCrossThreadActivity=false;
   if(scope.nestedBeforeTarget){
    scope.nestedBeforeTarget=false;
    scope.targetSettlementNested=false;
   }
  }
  invocation.targetSettlementScope=scope;invocation.targetSettlementHit=hit;
 }catch(e){/* Missing target proof keeps strict settlement partial. */}
}

function targetSettlementIdentity(scope,hit,when,allowShieldCancel=false){
 return captureInvocationRead(scope,()=>{
 const commit=hit?.commit;
 const raw=commit?.source&&typeof __arkdpsOwnedModifierFacts==='function'
  ?__arkdpsOwnedModifierFacts(scope.mod,commit.source,hit.target):null;
 return !!commit&&!commit.invalid&&scope.targetHit===hit&&!scope.targetHitAmbiguous&&
  !scope.nestedModifierConflict&&!scope.targetObservationCrossThreadActivity&&
  !scope.outputAmbiguous&&!scope.settlementAmbiguous&&!scope.mitigationModifierReused&&
  sameMitigationTime(scope.when,when)&&sameMitigationTime(commit.when,when)&&
  damageModifier(scope.tid,scope.mod)===scope&&scope.mod.equals(commit.modifier)&&
  scope.nativeModifierSource?.equals(commit.source)&&
  (raw?raw.sourceUid===commit.sourceUid:
   scope.mod.readPointer().equals(commit.source)&&commit.source.add(0x18).readU32()===commit.sourceUid)&&
  entityId(commit.source)===scope.source&&
  (raw?raw.sourceClass===commit.sourceClass.value&&raw.targetClass===commit.targetClass.value:
   commit.source.readPointer().equals(commit.sourceClass)&&hit.target.readPointer().equals(commit.targetClass))&&
  targetKey(hit.target)===commit.targetKey&&scope.target?.equals(hit.target)&&
  (raw!==null||scope.mod.add(0x10).readPointer().equals(hit.target))&&damageTargetUid(hit.target,raw)===hit.uid&&
  hit.uid===scope.settlementTargetUid&&
  (raw?raw.targetType===0&&raw.type===commit.type&&(allowShieldCancel||raw.cancel===0):
   scope.mod.add(0x60).readS32()===0&&scope.mod.add(0x68).readS32()===commit.type&&
    (allowShieldCancel||scope.mod.add(0x70).readS32()===0)); });
}

function numericFullBlockSettlement(scope,hit,when,amount){
 return captureInvocationRead(scope,()=>{
 const absorbed=scope.numericShield,incoming=scope.firstShieldIncoming;
 return !scope.targetSettlementNested&&amount===0&&!scope.numericShieldUnknown&&!scope.unmatchedShield&&
  Number.isFinite(absorbed)&&absorbed>0&&Number.isFinite(incoming)&&
  Math.abs(absorbed-incoming)<=Math.max(0.01,incoming*1e-6)&&
  targetSettlementIdentity(scope,hit,when,true)&&fp(scope.mod.add(0x30))===0&&
  fp(scope.mod.add(0x48))===0&&targetHp(hit.target)===hit.hpBefore; });
}

function finishTargetSettlement(invocation,when){
 const scope=invocation.targetSettlementScope,hit=invocation.targetSettlementHit;
 if(!scope||!hit?.commit)return;
 try{
  const amount=fp(scope.mod.add(0x30));
  if(!targetSettlementIdentity(scope,hit,when)&&
     !numericFullBlockSettlement(scope,hit,when,amount)){
   // Keep this identity witness separate from a normal settlement return.
   // The enclosing modifier still needs to prove zero consumption.
   if(scope.mod.add(0x70).readS32()===3&&stableSettlementAnchor(scope,when)&&
      targetSettlementIdentity(scope,hit,when,true)){
    hit.commit.cancelReturnWhen=when;
    return;
   }
   hit.commit.invalid=true;return;
  }
  // Native listeners may adjust the amount before or after this return.
  // Keep the measured stage value, never use it as an identity invariant.
  hit.commit.returnAmount=amount;
  hit.commit.returned=true;hit.commit.returnWhen=when;
 }catch(e){hit.commit.invalid=true;}
}

function verifiedZeroCancellation(scope,hit,when,amount){
 try{
  const commit=hit?.commit;
  const returned=commit?.returned?commit.returnWhen:commit?.cancelReturnWhen;
  if(amount!==0||!returned||!sameMitigationTime(returned,when)||
     scope.targetSettlementNested||scope.outputSeen||scope.outputSettlement||scope.settlementRecordEmitted||
     scope.settlementFailureReason||scope.numericShieldUnknown||scope.unmatchedShield||
     scope.unclockedShield||(scope.numericShield??0)!==0||
     !stableSettlementAnchor(scope,when)||!targetSettlementIdentity(scope,hit,when,true)||
     settlementScopeQualification(scope,when,hit.target)!=='potential')return false;
  const evidence=overkillEvidence(scope.mod,hit.target,hit.hpBefore,when.frame,null,when.settlementScope);
  // The target return anchors identity; its amount can still be a proposal.
  // A late cancellation must prove the final native amount and HP instead.
  return evidence?.cancel_reason===3&&fp(scope.mod.add(0x30))===0&&evidence.real_delta===0&&
   evidence.hp_before>0&&evidence.hp_before===evidence.hp_after&&evidence.shield_absorbed===0;
 }catch(e){return false;}
}

function beginModifierHpWriter(write,klass,label){
 const calls=activeApplyScopes.get(write.thread);
 if(activeApplyScopes.size!==1||calls?.length!==1)return;
 const scope=calls[0],a=scope.settlementAnchor;
 if(!a||!scope.target?.equals(write.enemy)||a.targetUid!==write.uid||
    !a.targetClass.equals(klass)||!sameMitigationTime(scope.when,write.when))return;
 if(label==='Entity.OnAttributeDirty'){
  if(scope.maxHpWriterCount===1&&scope.targetHit?.commit&&scope.targetHit.hpBefore===write.hpBefore&&
     Number.isSafeInteger(a.sourceCharacterUid)&&a.sourceCharacterUid>0&&a.sourceCharacterUid<=0xffffffff&&
     matchesOpeningAutoChessScope(scope,write.when))write.maxHpSettlementScope=scope;
  return;
 }
 if(scope.hpWriterCount!==1)return;
 write.modifierScope=scope;write.modifierMethod=label;
}

function finishModifierHpWriter(write,end,hp){
 const scope=write.modifierScope;
 if(!scope||scope.hpWriterCount!==1||write.maxHpBefore!==null||
    scope.hpWriterEvidence||!sameMitigationTime(write.when,end)||
    activeApplyScopes.size!==1||activeApplyScopes.get(write.thread)?.length!==1||
    activeApplyScopes.get(write.thread)[0]!==scope)return;
 scope.hpWriterEvidence={target:write.enemy,uid:write.uid,hpBefore:write.hpBefore,hpAfter:hp,
  when:end,method:write.modifierMethod};
}

function finishModifierMaxHpAdjustment(write,when,hp,maxHp){
 const scope=write.maxHpSettlementScope;
 if(!scope||scope.maxHpWriterCount!==1||scope.hpWriterCrossThread||
    activeApplyScopes.size!==1||activeApplyScopes.get(write.thread)?.length!==1||
    activeApplyScopes.get(write.thread)[0]!==scope||!sameNativeEventScope(write.when,when))return;
 const before=write.hpBefore,maxBefore=write.maxHpBefore;
 if(!Number.isFinite(maxBefore)||!Number.isFinite(maxHp)||!(maxBefore>maxHp&&maxHp>0)||
    !(before>hp&&hp>0)||before>maxBefore+0.01||hp>maxHp+0.01||
    Math.abs(hp-before*(maxHp/maxBefore))>0.01)return;
 scope.targetMaxHpAdjustment={when,uid:write.uid,hpBefore:before,hpAfter:hp,maxBefore,maxAfter:maxHp};
}

function verifiedMaxHpAdjustedSettlement(scope,hit,when){
 const adjustment=scope.targetMaxHpAdjustment;
 if(!adjustment||scope.maxHpWriterCount!==1||scope.hpWriterCrossThread||scope.targetHpWriterOverlap||scope.nestedCrossThreadActivity||
    scope.nestedModifierConflict||scope.unclockedShield||scope.numericShieldUnknown||scope.unmatchedShield||
    scope.numericShield>0||scope.outputSeen||activeTargetSettlementOverlap(scope,hit.target)||
    !sameMitigationTime(adjustment.when,when)||!sameNativeEventScope(adjustment.when,when)||
    adjustment.hpBefore!==hit.hpBefore||adjustment.uid!==hit.uid)return null;
 // Begin the damage interval at the observed post-adjustment HP. The actual
 // final HP and the same Modifier's signed result still have to agree.
 const evidence=overkillEvidence(scope.mod,hit.target,adjustment.hpAfter,when.frame,null,when.settlementScope);
 if(!evidence||!(evidence.real_delta<0)||evidence.cancel_reason!==0||evidence.shield_absorbed!==0||
    evidence.killed!==(evidence.hp_after===0))return null;
 evidence.target_max_hp_adjustment={version:1,method:'Entity.OnAttributeDirty',target_uid:String(adjustment.uid),
  frame:adjustment.when.frame,game_time:adjustment.when.game_time,hp_before:adjustment.hpBefore,hp_after:adjustment.hpAfter,
  max_hp_before:adjustment.maxBefore,max_hp_after:adjustment.maxAfter};
 return evidence;
}

function verifiedTargetSettlement(scope,target,when,amount,type){
 if(!enemyDamageReady)return null;
 const qualification=settlementScopeQualification(scope,when,target);
 if(qualification==='outside')return null;
 function reject(reason){
  scope.targetCommitRejected=true;
  noteSettlementProofGap(scope,when,reason);
  return null;
 }
 try{
  const hit=scope.targetHit,commit=hit?.commit;
  if(qualification==='unknown')return reject('unverified enemy settlement domain');
  if(scope.settlementAnchor&&!stableSettlementAnchor(scope,when,false))
   return reject('modifier scope identity or clock changed');
  if(!commit){
   const writer=scope.hpWriterEvidence;
   if(!writer||scope.hpWriterCount!==1||scope.targetHit||scope.outputSeen||scope.outputSettlement||
      scope.hpWriterUncertain||scope.targetSettlementNested||scope.nestedBeforeTarget||scope.nestedCrossThreadActivity||
      scope.targetObservationCrossThreadActivity||scope.nestedModifierConflict||
      scope.targetHitAmbiguous||scope.outputAmbiguous||scope.settlementAmbiguous||
      activeTargetSettlementOverlap(scope,target)||!stableSettlementAnchor(scope,when)||
      !writer.target.equals(target)||writer.uid!==scope.settlementTargetUid||
      !sameMitigationTime(writer.when,when)||writer.hpBefore!==scope.hpBefore||
      targetHp(target)!==writer.hpAfter)return null;
   const evidence=overkillEvidence(scope.mod,target,writer.hpBefore,when.frame,scope,when.settlementScope);
   if(!evidence||evidence.hp_after!==writer.hpAfter||evidence.cancel_reason!==0||
      !Number.isFinite(amount)||amount<0||amount+0.01<-evidence.real_delta+(scope.numericShield||0)||
      fp(scope.mod.add(0x30))!==amount)return null;
   scope.hpWriterSettlementMethod=writer.method;
   scope.targetSettlementEvidence=evidence;
   return evidence;
  }
  if(scope.targetSettlementNested){
   const nested=verifiedParentBeforeNestedSettlement(scope,target,when,amount,type);
   if(nested){scope.targetSettlementEvidence=nested;return nested;}
   noteNestedSettlementFailure(scope,'parent_close','unverified_parent_or_incomplete_chain');
   return reject('nested modifier changed target settlement scope');
  }
  // A fully witnessed block can zero m_value during the target callback.
  // Its existing numeric-shield certificate is independent of this HP fallback.
  if(commit.returned&&sameMitigationTime(commit.returnWhen,when)&&
     numericFullBlockSettlement(scope,hit,when,amount))return null;
  if(!commit.returned||commit.type!==type||
     !target?.equals(hit.target)||!sameMitigationTime(commit.returnWhen,when)||
     !targetSettlementIdentity(scope,hit,when))return reject('target settlement identity or clock changed');
  // OnTakeDamage can return before the engine commits HP and realDelta.
  // Its unique same-scope target/HP-before proof is checked again against
  // the final signed Modifier result and actual HP at ApplyModifier return.
  let evidence=overkillEvidence(scope.mod,target,hit.hpBefore,when.frame,scope,when.settlementScope);
  if(!evidence){
   const closed=verifiedClosedOutputSettlement(scope,when,amount,type);
   if(closed){scope.targetSettlementEvidence=closed;return closed;}
   evidence=verifiedMaxHpAdjustedSettlement(scope,hit,when);
  }
  if(evidence)scope.settlementObservedHp=evidence;
  if(!evidence||!targetSettlementIdentity(scope,hit,when)||
     fp(scope.mod.add(0x30))!==amount)return reject('target settlement final HP proof unavailable');
  // Final m_value is the nominal settlement amount. Its earlier stage values
  // can differ; only the final value must cover the actually witnessed HP and
  // same-hit numeric shield components. Never infer absorption from a delta.
  const shield=scope.numericShield>0?scope.numericShield:0;
  if(!Number.isFinite(amount)||amount<0||amount+0.01<-evidence.real_delta+shield)
   return reject('final nominal amount contradicts HP or numeric shield consumption');
  if(amount===0&&evidence.real_delta===0&&!(shield>0)&&
     (commit.entryAmount>0||commit.returnAmount>0||scope.mitigation?.after>0))
   return reject('zeroed positive modifier lacks numeric absorption proof');
  scope.targetSettlementEvidence=evidence;
  return evidence;
 }catch(e){return reject('target settlement proof could not be read');}
}

function captureClosedOutputSettlement(scope,output,when,evidence){
 try{
  const hit=scope.targetHit,commit=hit?.commit;
  if(!evidence||!commit?.returned||scope.closedOutputSettlement||scope.outputAmbiguous||
     scope.outputSettlement!==output||scope.targetSettlementNested||scope.nestedCrossThreadActivity||
     scope.numericShieldUnknown||scope.unmatchedShield||scope.unclockedShield||scope.numericShield>0||
     evidence.shield_absorbed!==0||evidence.cancel_reason!==0||evidence.real_delta>0||
     !sameMitigationTime(output.when,when)||!sameNativeEventScope(scope.when,when)||
     !stableSettlementAnchor(scope,when)||!targetSettlementIdentity(scope,hit,when)||
     !sameMitigationTime(commit.returnWhen,when))return;
  const values=captureInvocationRead(scope,()=>({amount:fp(scope.mod.add(0x30)),real:fp(scope.mod.add(0x48)),
   type:scope.mod.add(0x68).readS32(),sourceData:scope.nativeModifierSource.add(characterDataOffset).readPointer()}));
  if(values.amount!==output.amount||values.real!==evidence.real_delta||values.type!==commit.type||
     !Number.isFinite(values.amount)||values.amount<0||values.amount+0.01<-values.real)return;
  scope.closedOutputSettlement=Object.freeze({output,hit,sourceData:values.sourceData,amount:values.amount,
   type:values.type,when:Object.freeze({...when,native_autochess_scope:when.native_autochess_scope&&
    Object.freeze({...when.native_autochess_scope})}),evidence:Object.freeze({...evidence})});
 }catch(e){/* Missing owned checkpoint fields cannot certify an output interval. */}
}

function verifiedClosedOutputSettlement(scope,when,amount,type){
 const closed=scope.closedOutputSettlement;
 if(!closed)return null;
 try{return captureInvocationRead(scope,()=>{
  const evidence=closed.evidence,hp=targetHp(scope.target);
  if(scope.outputSettlement!==closed.output||scope.targetHit!==closed.hit||scope.targetSettlementNested||
     scope.nestedCrossThreadActivity||scope.nestedModifierConflict||scope.mitigationModifierReused||
     scope.outputAmbiguous||scope.settlementAmbiguous||scope.targetObservationCrossThreadActivity||
     scope.numericShieldUnknown||scope.unmatchedShield||scope.unclockedShield||scope.numericShield>0||
     activeTargetSettlementOverlap(scope,scope.target)||!sameMitigationTime(closed.when,when)||
     !sameNativeEventScope(closed.when,when)||!stableSettlementAnchor(scope,when)||
     !targetSettlementIdentity(scope,closed.hit,when)||closed.amount!==amount||closed.type!==type||
     fp(scope.mod.add(0x30))!==amount||fp(scope.mod.add(0x48))!==evidence.real_delta||
     !scope.nativeModifierSource.add(characterDataOffset).readPointer().equals(closed.sourceData)||
     !Number.isFinite(hp)||hp<0||hp>evidence.hp_after||
     shieldContextUnknown(when.frame,scope.target,when.settlementScope)||shieldTotal(when.frame,scope.target,when.settlementScope)!==0)return null;
  return evidence;
 });}catch(e){return null;}
}

// Only a fully verifiable HP settlement yields overkill evidence. Any missing or
// contradictory field (shared with Python) leaves the metric unknown, never zero.
function overkillEvidence(mod,targetPtr,hpBefore,frame,diagnosticScope=null,ownerScope=damageSettlementScope){
 try{
  if(hpBefore===null||hpBefore===undefined||!targetPtr||targetPtr.isNull())return null;
  const hpAfter=targetHp(targetPtr),key=targetKey(targetPtr),real=fp(mod.add(0x48));
  if(!key||hpAfter===null||!Number.isFinite(real)||real>0||
     Math.abs((hpBefore-hpAfter)+real)>Math.max(0.01,Math.abs(real)*1e-6)){
   if(diagnosticScope)diagnosticScope.settlementObservedHp={hp_before:hpBefore,hp_after:hpAfter,real_delta:real};
   return null;
  }
  // m_value is the incoming value before shield/block settlement (captured
  // frame 697: value 14, realDelta 0, HP unchanged, BlockDamage absorbed 14).
  // Python subtracts the verified absorption; an unverified frame sends none.
  const absorbed=shieldContextUnknown(frame,targetPtr,ownerScope)?null:shieldTotal(frame,targetPtr,ownerScope);
  return {target:key,real_delta:real,hp_before:hpBefore,hp_after:hpAfter,killed:hpAfter<=1e-6,
          target_type:mod.add(0x60).readS32(),damage_type:mod.add(0x68).readS32(),
          cancel_reason:mod.add(0x70).readS32(),shield_absorbed:absorbed};
 }catch(e){return null;}
}

function nonlethalEvidence(targetPtr){
 // A target that is still alive after this hit proves overkill=0, even if a
 // same-frame concurrent hit made HP-before/real-delta reconstruction fail.
 try{
  const hp=targetHp(targetPtr);
  if(hp===null||hp<=0)return null;
  const key=targetKey(targetPtr)||targetPtr.toString();
  return {target:key,hp_after:hp,killed:false};
 }catch(e){return null;}
}

function nonlethalSettlement(target, before, real, amount) {
 // The output callback can run after a nested modifier has killed the
 // target. Its signed delta still belongs to this exact modifier.
 if(!Number.isFinite(before)||!Number.isFinite(real)||!Number.isFinite(amount)
    ||real>=0||-real>amount+0.01||before+real<=0.01)return null;
 const key=targetKey(target);
 return key?{target:key,hp_after:before+real,killed:false}:null;
}

function captureParentBeforeNestedSettlement(parent,child){
 try{
  const hit=parent.targetHit,commit=hit?.commit;
  if(!commit||commit.returned&&!sameMitigationTime(commit.returnWhen,child.when)||
     !targetSettlementIdentity(parent,hit,child.when))return null;
  const childType=child.mod.add(0x68).readS32();
  const ordinary=[1,2,3].includes(childType);
  if((!ordinary&&childType!==5)||
     child.mod.add(0x60).readS32()!==0||child.mod.add(0x70).readS32()!==0||
     damageTargetUid(child.target)!==hit.uid||!child.mod.add(0x10).readPointer().equals(hit.target)||
     parent.numericShieldUnknown||parent.unmatchedShield||parent.numericShield>0||
     shieldContextUnknown(child.when.frame,hit.target,child.when.settlementScope)||shieldTotal(child.when.frame,hit.target,child.when.settlementScope)!==0)return null;
  const {real,hp,amount}=captureInvocationRead(parent,()=>({real:fp(parent.mod.add(0x48)),hp:targetHp(hit.target),amount:fp(parent.mod.add(0x30))}));
  // Target-callback return and HP commit are independent: it may return before
  // HP changes or stay active after the native debit. Classify the held HP and
  // signed result here; final parent verification still requires its return.
  if(real===0&&hp>0&&hp===hit.hpBefore&&hp===child.hpBefore)
   return {child,ordinary,ordering:'children_before_parent',when:child.when,uid:hit.uid,
    real,hpBefore:hp,hpAfter:hp};
  if(!Number.isFinite(real)||!(real<0)||!Number.isFinite(hp)||hp<0||
     hp!==child.hpBefore||!Number.isFinite(hit.hpBefore)||
     Math.abs(hit.hpBefore-hp+real)>Math.max(0.01,Math.abs(real)*1e-6)||
     !Number.isFinite(amount)||amount+0.01<-real)return null;
  // This is the parent's signed native result at the child's entry, paired
  // with the target-side HP-before. Nominal damage never supplies its HP.
  return {child,ordinary,when:child.when,uid:hit.uid,real,hpBefore:hit.hpBefore,hpAfter:hp};
 }catch(e){return null;}
}

function rememberNestedOrdinarySettlement(child,when,evidence,event){
 rememberNestedChildSettlement(child,when,evidence);
 // The child supplies its own checked target callback and signed result.
 // Never recover either hit by subtracting nominal values or final HP totals.
 // A fully certified child kill is also a closed HP interval: its zero
 // endpoint cannot erase the parent's independently captured prior debit.
 if(event?.settlement_complete!==true||!child.targetSettlementEvidence||
    child.targetSettlementEvidence!==evidence||child.targetSettlementNested||
    evidence.shield_absorbed!==0||!(evidence.real_delta<0)||
    !(evidence.hp_before>evidence.hp_after)||!(evidence.hp_after>=0)||
    evidence.killed!==(evidence.hp_after===0)||
    event.amount!==-evidence.real_delta)return;
 const scopes=activeModifiers.get(child.tid);
 if(!scopes||scopes.length<2||scopes[scopes.length-1]!==child)return;
 const parents=scopes.slice(0,-1).filter(parent=>
  parent.nestedTargetCheckpoint?.ordinary&&parent.nestedTargetCheckpoint.child===child);
 for(const parent of parents){
  const checkpoint=parent.nestedTargetCheckpoint;
  parent.nestedOrdinarySettlement=parents.length===1&&parent.nestedOrdinarySettlement===undefined&&
    checkpoint.hpAfter===evidence.hp_before&&sameMitigationTime(checkpoint.when,when)?
    {child,when,event,uid:checkpoint.uid,hpBefore:evidence.hp_before,
     hpAfter:evidence.hp_after,real:evidence.real_delta}:null;
 }
}

// Historical chain/wire names remain compatible. Each step carries its actual
// native damage type and references one independently verified child receipt.
function pendingSettlementDescendant(parent,invocation,pending){
 const raw=activeApplyScopes.get(invocation.tid),child=pending.child,
  scopes=activeModifiers.get(invocation.tid);
 if(!raw||!scopes||parent.tid!==invocation.tid||child.tid!==invocation.tid||
    raw[raw.length-1]!==invocation||!scopes.includes(child)||
    parent.nestedCrossThreadActivity||child.nestedCrossThreadActivity||invocation.nestedCrossThreadActivity||
    parent.nestedModifierConflict||child.nestedModifierConflict||invocation.nestedModifierConflict||
    child.mitigationModifierReused||child.settlementRecordEmitted||
    !child.target?.equals(invocation.target)||!sameMitigationTime(child.when,invocation.when))return false;
 const p=raw.indexOf(parent),c=raw.indexOf(child),i=raw.indexOf(invocation),domain=invocation.settlementDomainEntry;
 return p>=0&&p<c&&c<i&&i===raw.length-1&&domain?.kind==='potential'&&
  domain.uid===parent.nestedElementalChain.checkpoint.uid&&domain.klass?.equals(pending.targetClass)&&
  domain.id===pending.targetId;
}

function nestedStepEnd(step){return step.tree?.nodes.at(-1)?.step.hpAfter??step.hpAfter;}

function nestedStepNodes(step){
 return [{step,parent:null},...(step.tree?.nodes??[]).map(node=>({step:node.step,parent:node.parent??step.settlement}))];
}

function checkedNestedNodes(steps,uid,target,when){
 const nodes=steps.flatMap(nestedStepNodes),records=new Set();
 if(!nodes.length||nodes.length>NESTED_ELEMENTAL_CHAIN_LIMIT)return null;
 let hp=nodes[0].step.hpBefore;
 for(const node of nodes){const step=node.step,record=step.settlement;
  if(!matchesNestedSettlementRecords(step,uid,target,when)||records.has(record)||
     step.hpBefore!==hp||!Object.isFrozen(record)||
     node.parent&&(!records.has(node.parent)||record.sequence>=node.parent.sequence))return null;
  records.add(record);hp=step.hpAfter;
 }
 return nodes;
}

function matchesClosedNestedTree(child,tree,uid,target,when){
 if(!tree||tree!==child.nestedElementalChain?.closed||tree.ordering!=='parent_before_children'||
    !child.settlementRecordEmitted||!child.settlementRecord||
    tree.proof!==JSON.stringify(child.settlementRecord.proof?.nested_elemental_chain??
      child.settlementRecord.proof?.nested_settlement))return false;
 const nodes=checkedNestedNodes(child.nestedElementalChain.steps,uid,target,when);
 return !!nodes&&nodes.length===tree.nodes.length&&nodes.every((node,index)=>
  node.step===tree.nodes[index].step&&node.parent===tree.nodes[index].parent&&
  node.step.settlement.sequence<child.settlementRecord.sequence);
}

function noteNestedSettlementFailure(scope,stage,reason,childType,childTargetType){
 const commit=scope.targetHit?.commit;
 scope.nestedSettlementFailure??={stage,reason,verified_children:scope.nestedElementalChain?.steps.length??0,
  parent_target_stage:commit?(commit.returned?'returned':'in_progress'):'unavailable',
  ...(Number.isInteger(childType)?{child_type:childType}:{}),
  ...(Number.isInteger(childTargetType)?{child_target_type:childTargetType}:{})};
}

function captureNestedSettlementStep(parent,child,checkpoint,hpBefore,previousReal=checkpoint.real){
 try{
  const commit=parent.targetHit.commit,type=child.mod.add(0x68).readS32();
  const real=captureInvocationRead(parent,()=>fp(parent.mod.add(0x48))),currentHp=targetHp(child.target);
  const progressed=real!==previousReal||currentHp!==hpBefore;
  if(progressed&&(!Number.isFinite(real)||real>previousReal||
     !(hpBefore>=currentHp&&currentHp>0)||
     Math.abs(hpBefore-currentHp+real-previousReal)>Math.max(0.01,Math.abs(real-previousReal)*1e-6)))return null;
  if(![1,2,3,5].includes(type))return null;
  if(parent.nestedCrossThreadActivity||child.nestedCrossThreadActivity||
     parent.nestedModifierConflict||child.nestedModifierConflict||
     !(currentHp>=0)||child.hpBefore!==currentHp||
     !sameMitigationTime(checkpoint.when,child.when)||
     !targetSettlementIdentity(parent,parent.targetHit,child.when)||
     child.mod.add(0x60).readS32()!==0||child.mod.add(0x70).readS32()!==0||
     damageTargetUid(child.target)!==checkpoint.uid||!child.mod.add(0x10).readPointer().equals(child.target)||
     parent.numericShieldUnknown||parent.unmatchedShield||parent.numericShield>0||
     shieldContextUnknown(child.when.frame,child.target,child.when.settlementScope)||shieldTotal(child.when.frame,child.target,child.when.settlementScope)!==0)return null;
  const opening=stampEventScope({...child.when});
  if(!matchesOpeningAutoChessScope(parent,opening))return null;
  const targetId=commit.targetKey,targetClass=commit.targetClass;
  const parentInterval=Object.freeze({hp_before:hpBefore,hp_after:currentHp,
   real_delta_before:previousReal,real_delta_after:real});
  hpBefore=currentHp;
  const source=child.mod.readPointer();
  if(source.isNull())return type===5?{child,source,cid:null,type,hpBefore,opening,targetId,targetClass,parentInterval}:null;
  const cid=entityId(source),uid=sourceCharacterUid(source,cid),instance=source.add(0x18).readU32();
  if(!own(cid)||!uid||!instance)return null;
  return {child,source,cid,uid,instance,type,klass:source.readPointer(),data:source.add(characterDataOffset).readPointer(),
   hpBefore,opening,targetId,targetClass,parentInterval};
 }catch(e){return null;}
}

function matchesNestedSettlementRecords(step,uid,target,when){
 const {child,cid,settlement,hpBefore,hpAfter,real}=step,killed=hpAfter===0;
 return child.settlementRecordEmitted&&settlement===child.settlementRecord&&
  settlement?.kind==='damage_settlement'&&settlement.source===cid&&settlement.source_character_uid===step.uid&&
  settlement.damage_type===step.type&&settlement.settlement_complete===true&&settlement.shield_absorbed===0&&
  settlement.killed===killed&&settlement.amount===-real&&settlement.target_uid===String(uid)&&
  settlement.target===step.targetId&&settlement.target_instance===target.toString()&&
  settlement.frame===when.frame&&settlement.game_time===when.game_time&&
  settlement.hp_before===hpBefore&&settlement.hp_after===hpAfter&&settlement.real_delta===real&&
  settlement.cancel_reason===0&&Number.isSafeInteger(settlement.sequence)&&
  sameNativeEventScope(settlement,when);
}

function closeNestedSettlementStep(step,uid,when,evidence,noConsumption=false){
 const {child,source,cid,hpBefore}=step,target=child.target;
 try{
  const tree=child.targetSettlementNested?child.nestedElementalChain?.closed:null;
  if(child.sourceReadFailed||child.targetSettlementNested&&
     (noConsumption||!matchesClosedNestedTree(child,tree,uid,target,when))||child.mitigationModifierReused||
     child.nestedCrossThreadActivity||child.nestedModifierConflict||
     !sameMitigationTime(child.when,when)||!sameNativeEventScope(step.opening,when)||
     (step.type===5?child.elementalTargetUid:child.settlementTargetUid)!==uid||
     !child.nativeModifierSource?.equals(source)||!child.mod.readPointer().equals(source)||
     child.source!==cid||child.sourceCharacterUid!==step.uid||
     (cid===null?!child.nativeSourceNull:source.add(0x18).readU32()!==step.instance||
      !source.readPointer().equals(step.klass)||!source.add(characterDataOffset).readPointer().equals(step.data)||
      entityId(source)!==cid||sourceCharacterUid(source,cid)!==step.uid)||
     damageModifier(child.tid,child.mod)!==child||damageTargetUid(target)!==uid||
     targetKey(target)!==step.targetId||!target.readPointer().equals(step.targetClass)||
     !target.equals(child.mod.add(0x10).readPointer())||child.mod.add(0x60).readS32()!==0||
     child.mod.add(0x68).readS32()!==step.type||child.mod.add(0x70).readS32()!==0||
     evidence?.cancel_reason!==0||evidence.shield_absorbed!==0||evidence.hp_before!==hpBefore||
     noConsumption&&(child.numericShieldUnknown||child.unmatchedShield||child.unclockedShield||child.numericShield>0)||
     !(noConsumption?child.settlementNoConsumption&&evidence.real_delta===0&&evidence.hp_after===hpBefore:
       evidence.real_delta<0&&evidence.hp_after>=0&&hpBefore>evidence.hp_after)||
     evidence.killed!==(evidence.hp_after===0)||targetHp(target)!==(tree?tree.nodes.at(-1).step.hpAfter:evidence.hp_after)||
     Math.abs(hpBefore-evidence.hp_after+evidence.real_delta)>Math.max(0.01,Math.abs(evidence.real_delta)*1e-6)||
     fp(child.mod.add(0x48))!==evidence.real_delta||
     shieldContextUnknown(when.frame,target,when.settlementScope)||shieldTotal(when.frame,target,when.settlementScope)!==0)return null;
  const closed=Object.freeze({...step,settlement:child.settlementRecord,hpAfter:evidence.hp_after,real:evidence.real_delta,
   ...(tree?{tree}:{})});
  return noConsumption||matchesNestedSettlementRecords(closed,uid,target,when)?closed:null;
 }catch(e){return null;}
}

function rememberNestedChildSettlement(child,when,evidence){
 const scopes=activeModifiers.get(child.tid);
 if(!scopes||scopes.length<2||scopes[scopes.length-1]!==child)return;
 const parents=scopes.slice(0,-1).filter(parent=>parent.nestedElementalChain?.pending?.child===child);
 for(const parent of parents){
  const chain=parent.nestedElementalChain;
  const closed=parents.length===1?closeNestedSettlementStep(chain.pending,chain.checkpoint.uid,when,evidence):null;
  if(!closed){
   noteNestedSettlementFailure(parent,'child_close','unverified_child_return',chain.pending?.type,child.settlementDomainEntry?.targetType);
   parent.nestedElementalChain=null;continue;
  }
  if(chain.steps.reduce((n,step)=>n+nestedStepNodes(step).length,0)+nestedStepNodes(closed).length>NESTED_ELEMENTAL_CHAIN_LIMIT){
   noteNestedSettlementFailure(parent,'child_close','chain_limit',closed.type,child.settlementDomainEntry?.targetType);
   parent.nestedElementalChain=null;continue;
  }
  chain.steps.push(closed);chain.pending=null;
 }
}

function rememberNestedNoConsumption(child,when,evidence){
 const scopes=activeModifiers.get(child.tid);
 if(!scopes||scopes.length<2||scopes[scopes.length-1]!==child)return;
 const parents=scopes.slice(0,-1).filter(parent=>parent.nestedElementalChain?.pending?.child===child);
 if(parents.length!==1)return;
 const parent=parents[0],chain=parent.nestedElementalChain;
 if(!closeNestedSettlementStep(chain.pending,chain.checkpoint.uid,when,evidence,true))return;
 // The existing zero-consumption verifier emits no hit. It supplies no new
 // HP interval or sequence, but closes this exact child's interference.
 chain.pending=null;
 if(!chain.steps.length){
  parent.nestedElementalChain=null;parent.nestedTargetCheckpoint=null;
  parent.targetSettlementNested=false;
 }
}

function checkedInterleavedHp(scope,evidence){
 return evidence===scope.targetSettlementEvidence&&evidence?.interleaved_parent===true&&
  scope.nestedElementalChainProof?.ordering==='interleaved_parent';
}

function verifiedInterleavedParent(scope,target,when,amount,parentReal,finalHp,chain){
 const checkpoint=chain.checkpoint,steps=chain.steps;
 if(scope.settlementAnchor?.entryReal!==0||!steps.length||chain.pending||
    scope.unclockedShield||scope.nestedCrossThreadActivity||scope.nestedModifierConflict||
    !matchesOpeningAutoChessScope(scope,when)||steps.some(step=>step.tree)||
    !Number.isFinite(parentReal)||!(parentReal<0)||amount+0.01<-parentReal)return null;
 const intervals=[];let hp=checkpoint.hpBefore,real=0,sequence=0;
 const append=(segment,terminal=false)=>{
  if(!segment||segment.hp_before!==hp||segment.real_delta_before!==real||
     ![segment.hp_after,segment.real_delta_after].every(Number.isFinite)||
     segment.hp_after<0||segment.hp_after>hp)return false;
  const debit=real-segment.real_delta_after;
  // A zero endpoint is valid only when the parent's own last interval killed.
  if(debit<0||segment.hp_after===0&&(!terminal||!(hp>0&&debit>0))||
     Math.abs(hp-segment.hp_after-debit)>Math.max(0.01,debit*1e-6))return false;
  intervals.push(segment);hp=segment.hp_after;real=segment.real_delta_after;return true;
 };
 for(let index=0;index<steps.length;index++){
  const step=steps[index],segment=index?step.parentInterval:
   {hp_before:checkpoint.hpBefore,hp_after:checkpoint.hpAfter,real_delta_before:0,real_delta_after:checkpoint.real};
  if(!append(segment)||step.hpBefore!==hp||step.settlement.sequence<=sequence||
     !matchesNestedSettlementRecords(step,checkpoint.uid,target,when)||!(step.hpAfter>0))return null;
  hp=step.hpAfter;sequence=step.settlement.sequence;
 }
 if(!append({hp_before:hp,hp_after:finalHp,real_delta_before:real,real_delta_after:parentReal},true)||
    !intervals.slice(1).some(segment=>segment.real_delta_after<segment.real_delta_before)){
  noteNestedSettlementFailure(scope,'parent_close','unverified_interleaved_parent_interval',steps.at(-1).type);
  return null;
 }
 scope.nestedElementalChainProof={version:2,ordering:'interleaved_parent',target_uid:String(checkpoint.uid),
  parent_real_entry:scope.settlementAnchor.entryReal,
  parent_real_delta:parentReal,parent_hp_before:checkpoint.hpBefore,parent_hp_after:finalHp,
  parent_intervals:intervals,children:steps.map(step=>({source:step.cid,source_character_uid:step.uid,
   settlement_sequence:step.settlement.sequence,hp_before:step.hpBefore,hp_after:step.hpAfter,real_delta:step.real}))};
 // These are the actual outer endpoints, including independently referenced
 // child intervals. Never synthesize a contiguous parent-only HP endpoint.
 return {target:scope.targetHit.commit.targetKey,real_delta:parentReal,hp_before:checkpoint.hpBefore,
  hp_after:finalHp,killed:finalHp===0,target_type:0,damage_type:scope.targetHit.commit.type,
  cancel_reason:0,shield_absorbed:0,interleaved_parent:true};
}

function verifiedParentBeforeNestedSettlement(scope,target,when,amount,type){
 try{
  const chain=scope.nestedElementalChain,checkpoint=chain?.checkpoint??scope.nestedTargetCheckpoint,hit=scope.targetHit;
  const childrenFirst=checkpoint?.ordering==='children_before_parent';
  const parentReal=fp(scope.mod.add(0x48));
  if(!checkpoint||!sameMitigationTime(checkpoint.when,when)||
     !hit?.commit?.returned||hit.commit.type!==type||!sameMitigationTime(hit.commit.returnWhen,when)||
     !target?.equals(hit.target)||!targetSettlementIdentity(scope,hit,when)||
     (!Number.isFinite(parentReal)||parentReal>0)||
     fp(scope.mod.add(0x30))!==amount||
     !Number.isFinite(amount)||amount+0.01<-parentReal||
     scope.numericShieldUnknown||scope.unmatchedShield||scope.numericShield>0||
     shieldContextUnknown(when.frame,target,when.settlementScope)||shieldTotal(when.frame,target,when.settlementScope)!==0)return null;
  const finalHp=targetHp(target);
  const reject=()=>{
   scope.settlementObservedHp={hp_before:checkpoint.hpBefore,hp_after:finalHp,real_delta:parentReal};
   return null;
  };
  // A child may settle before the first parent debit. Only movement between
  // children makes that case interleaved; a final debit alone stays child-first.
  if(chain&&(chain.steps.some(step=>step.parentInterval&&step.parentInterval.real_delta_after!==checkpoint.real)||
     !childrenFirst&&parentReal!==checkpoint.real))
   return verifiedInterleavedParent(scope,target,when,amount,parentReal,finalHp,chain)??reject();
  let parentBefore=checkpoint.hpBefore,parentAfter=checkpoint.hpAfter,zeroAfterChildren=false;
  const proof={target_uid:String(checkpoint.uid),parent_real_delta:parentReal,
   parent_hp_before:checkpoint.hpBefore,parent_hp_after:checkpoint.hpAfter};
  if(checkpoint.ordinary&&chain?.steps.length===1&&!chain.pending&&!chain.steps[0].tree){
   const child=scope.nestedOrdinarySettlement;
   if(!child||child.child!==checkpoint.child||!child.child.settlementRecordEmitted||
      child.event!==child.child.settlementRecord||child.event.target_uid!==String(checkpoint.uid)||
      child.event.target_instance!==target.toString()||
      checkpoint.uid!==child.uid||child.hpBefore!==checkpoint.hpAfter||
      !sameMitigationTime(child.when,when))return reject();
   if(childrenFirst){
    if(scope.unclockedShield||child.child.unclockedShield||!matchesOpeningAutoChessScope(scope,when)||
       !sameNativeEventScope(child.event,when))return reject();
    if(parentReal===0){
     if(!(amount>0)||child.hpAfter!==0||finalHp!==0)return reject();
     zeroAfterChildren=true;
    }else if(finalHp===null||!(child.hpAfter>finalHp)||
             Math.abs(child.hpAfter-finalHp+parentReal)>Math.max(0.01,Math.abs(parentReal)*1e-6))return reject();
    parentBefore=proof.parent_hp_before=child.hpAfter;
    parentAfter=proof.parent_hp_after=finalHp;
    proof.parent_entry_hp_before=checkpoint.hpBefore;
    proof.ordering=zeroAfterChildren?'child_before_parent_zero':'child_before_parent';
   }else if(finalHp!==child.hpAfter)return reject();
   scope.nestedParentSettlementProof={...proof,child_hp_before:child.hpBefore,child_hp_after:child.hpAfter,
    child_real_delta:child.real};
  }else{
   if(!chain||chain.pending||!chain.steps.length||scope.nestedCrossThreadActivity||scope.nestedModifierConflict)return reject();
   let hp=checkpoint.hpAfter,sequence=0;
   for(const step of chain.steps){
    if(step.hpBefore!==hp||step.settlement.sequence<=sequence||
       !matchesNestedSettlementRecords(step,checkpoint.uid,target,when)||
       step.tree&&(childrenFirst||!matchesClosedNestedTree(step.child,step.tree,checkpoint.uid,target,when)))return reject();
    hp=nestedStepEnd(step);sequence=step.settlement.sequence;
   }
   if(childrenFirst){
    if(parentReal===0){
     // The same independent chain can exhaust the target before the parent
     // applies anything. Keep the observed nominal hit as full overkill.
     if(chain.steps.length<2||!(amount>0)||hp!==0||finalHp!==0)return reject();
     zeroAfterChildren=true;proof.parent_entry_hp_before=checkpoint.hpBefore;
    }else if(finalHp===null||!(hp>finalHp)||
             Math.abs(hp-finalHp+parentReal)>Math.max(0.01,Math.abs(parentReal)*1e-6))return reject();
    parentBefore=proof.parent_hp_before=hp;parentAfter=proof.parent_hp_after=finalHp;
   }else if(finalHp!==hp)return reject();
   const nodes=checkedNestedNodes(chain.steps,checkpoint.uid,target,when);
   if(!nodes)return reject();
   const nestedTree=chain.steps.some(step=>step.tree);
   if(chain.steps.length===1&&!childrenFirst&&!nestedTree){
    const [step]=chain.steps;
    scope.nestedParentSettlementProof={...proof,child_hp_before:step.hpBefore,
     child_hp_after:step.hpAfter,child_real_delta:step.real};
   }else{
    scope.nestedElementalChainProof={version:nestedTree?3:2,ordering:childrenFirst?'children_before_parent':'parent_before_children',
     ...proof,children:(nestedTree?nodes:chain.steps.map(step=>({step,parent:null}))).map(({step,parent})=>({
     source:step.cid,source_character_uid:step.uid,settlement_sequence:step.settlement.sequence,
     hp_before:step.hpBefore,hp_after:step.hpAfter,real_delta:step.real,
     ...(nestedTree?{parent_settlement_sequence:parent?.sequence??null}:{})}))};
   }
  }
  if(!childrenFirst&&chain){
   const nodes=checkedNestedNodes(chain.steps,checkpoint.uid,target,when);
   if(!nodes)return reject();
   chain.closed=Object.freeze({ordering:'parent_before_children',
    proof:JSON.stringify(scope.nestedElementalChainProof??scope.nestedParentSettlementProof),
    nodes:Object.freeze(nodes.map(node=>Object.freeze(node)))});
  }
  return {target:hit.commit.targetKey,real_delta:parentReal,
   hp_before:parentBefore,hp_after:parentAfter,killed:parentAfter===0,
   target_type:0,damage_type:type,cancel_reason:0,shield_absorbed:0,
   ...(zeroAfterChildren?{settled_after_nested_kill:true}:{})};
 }catch(e){return null;}
}

function rememberNestedElementalKill(child,when,evidence){
 const uid=child.elementalTargetUid;
 if(!uid||child.mitigationModifierReused||!evidence?.killed||evidence.cancel_reason!==0||
    evidence.shield_absorbed!==0||!(evidence.real_delta<0)||evidence.hp_after!==0||
    damageTargetUid(child.target)!==uid||!child.target.equals(child.mod.add(0x10).readPointer())||
    !child.nativeModifierSource?.equals(child.mod.readPointer()))return;
 const scopes=activeModifiers.get(child.tid);
 if(!scopes||scopes[scopes.length-1]!==child)return;
 const parents=scopes.slice(0,-1).filter(scope=>{
  const hit=scope.targetHit;
  return hit?.uid===uid&&hit.target.equals(child.target)&&scope.target?.equals(child.target)&&
         hit.hpBefore>=evidence.hp_before&&sameMitigationTime(scope.when,when);
 });
 for(const parent of parents){
  parent.nestedElementalKill=parents.length===1&&parent.nestedElementalKill===undefined?
    {uid,when,child,hpBefore:evidence.hp_before,hpAfter:evidence.hp_after,real:evidence.real_delta,
     settlementRecord:child.settlementRecord,observedAfterChild:targetHp(child.target)}:null;
 }
}

function damageSettledAfterNestedKill(scope,when,amount){
 const kill=scope.nestedElementalKill,hit=scope.targetHit;
 if(!kill||kill.hpBefore!==hit?.hpBefore||scope.targetHitAmbiguous||scope.outputAmbiguous||scope.mitigationModifierReused||
    !scope.nativeModifierSource||!(amount>0)||!sameMitigationTime(kill.when,when))return null;
 const target=hit.target,mod=scope.mod,child=kill.child,settlement=kill.settlementRecord;
 if(!child?.settlementRecordEmitted||!settlement||settlement!==child.settlementRecord||
    settlement.kind!=='damage_settlement'||settlement.settlement_complete!==true||settlement.damage_type!==5||
    settlement.target_uid!==String(kill.uid)||settlement.target_instance!==target.toString()||
    settlement.shield_absorbed!==0||settlement.amount!==-kill.real||settlement.killed!==true||
    settlement.real_delta!==kill.real||settlement.hp_before!==kill.hpBefore||settlement.hp_after!==kill.hpAfter||
    settlement.cancel_reason!==0||!Number.isSafeInteger(settlement.sequence)||
    !sameMitigationTime(child.when,when)||settlement.frame!==when.frame||settlement.game_time!==when.game_time||
    !sameNativeEventScope(settlement,when)||
    kill.hpAfter!==0||kill.observedAfterChild!==kill.hpAfter)return null;
 const parentAfter=targetHp(target),parentReal=fp(mod.add(0x48));
 if(damageTargetUid(target)!==kill.uid||!target.equals(mod.add(0x10).readPointer())||
    !scope.nativeModifierSource.equals(mod.readPointer())||
    mod.add(0x70).readS32()!==0||parentReal!==0||parentAfter!==0||fp(mod.add(0x30))!==amount||
    shieldContextUnknown(when.frame,target,when.settlementScope)||shieldTotal(when.frame,target,when.settlementScope)!==0)return null;
 // The outer modifier still has a settlement amount, but only the child's
 // HP changed. Do not attach the parent's pre-nesting target HP to this hit.
 scope.nestedParentSettlementProof={target_uid:String(kill.uid),ordering:'child_before_parent_zero',
  parent_entry_hp_before:hit.hpBefore,parent_real_delta:parentReal,
  parent_hp_before:kill.observedAfterChild,parent_hp_after:parentAfter,
  child_hp_before:kill.hpBefore,child_hp_after:kill.hpAfter,child_real_delta:kill.real};
 return {real_delta:0,hp_before:0,hp_after:0,killed:true,cancel_reason:0,shield_absorbed:0,
         settled_after_nested_kill:true};
}

function knownNonEnemyTarget(target){
 const key=targetKey(target);
 return key&&!key.startsWith('enemy_')&&!key.startsWith('trap_');
}

function damageSettlement(scope,target,real,when,{nominal,shield,complete=false,reduction,identity,type,nested=false,unverified=false,killed,evidenceMethod,hpEvidence,nativeModifierAmount,targetCheckpoint,outputCheckpoint,atomicOwner=null}={}) {
 if(!enemyDamageReady||scope.source&&!own(scope.source))return;
 const emitted=atomicHpMain&&scope.settlementRecordEmitted?scope.settlementRecord:null;
 if(emitted&&!emitted.proof?.atomic_hp_pending){
  // A failed earlier lease still published one immutable raw observation.
  // Reusing that emitter cannot add a second hit or retrofit its marker.
  markDamageSettlementUnknown(when,'atomic HP original was already emitted without a binding');
  return emitted;
 }
 const qualification=settlementScopeQualification(scope,when,target);
 if(qualification==='outside')return;
 if(qualification==='unknown'){noteSettlementProofGap(scope,when,'unverified enemy settlement domain');return;}
 try{
  const damageType=type??scope.mod.add(0x68).readS32();
  if(![1,2,3,5].includes(damageType))return;
  if(scope.sourceReadFailed)throw new Error('missing settled source identity');
  if(!scope.source&&!(damageType===5&&scope.nativeSourceNull))return;
  if(!Number.isFinite(real)||real>0)throw new Error('invalid settled HP delta');
  if(real===0&&!(shield>0)&&!nested&&!unverified)return;
  const actualTarget=identity??enemyDamageIdentity(target);
  if(!actualTarget)return;
  const evidence={...actualTarget,damage_type:damageType,shield_absorbed:shield??null,
                  settlement_complete:complete};
  if(!complete)captureSettlementFailureSample(scope,when,
   scope.settlementFailureReason??'incomplete HP or shield settlement proof',evidence);
  if(Number.isFinite(nominal)&&nominal+0.01>=-real+(shield??0))
   evidence.nominal_amount=nominal;
  if(nested)evidence.settled_after_nested_kill=true;
  if(typeof killed==='boolean')evidence.killed=killed;
  // Only the same-hit checked HP closure may enter this certificate. These
  // endpoints replace the legacy burst record as the nested chain witness.
  if(hpEvidence){
   if(hpEvidence.real_delta!==real||hpEvidence.cancel_reason!==0||
      !Number.isFinite(hpEvidence.hp_before)||!Number.isFinite(hpEvidence.hp_after)||
      hpEvidence.hp_before<0||hpEvidence.hp_after<0||
      Math.abs(hpEvidence.hp_before-hpEvidence.hp_after+real)>Math.max(0.01,Math.abs(real)*1e-6)&&
       !checkedInterleavedHp(scope,hpEvidence))
    throw new Error('invalid checked settlement HP checkpoint');
   Object.assign(evidence,{hp_before:hpEvidence.hp_before,hp_after:hpEvidence.hp_after,
    real_delta:real,cancel_reason:0,target_type:0});
  }
  const proof={method:scope.name,settlement_wire_version:2};if(evidenceMethod)proof.evidence_method=evidenceMethod;
  const atomicPending=atomicOwner&&atomicOwner!==scope?
   atomicOutputPendingFrame(atomicOwner,scope,target,actualTarget,damageType,when):atomicHpPendingFrame(scope);
  if(atomicPending?.frame.atomicHpEvent){fatal='atomic HP frame emitted multiple original hits';return;}
  if(atomicPending)proof.atomic_hp_pending={version:1,root_frame_id:atomicPending.tx.frames.values().next().value.frameId,
   frame_id:atomicPending.frame.frameId};
  if(hpEvidence)Object.assign(proof,{type:damageType,target:0});
  if(Number.isFinite(nativeModifierAmount)&&nativeModifierAmount>=0)
   proof.native_modifier_observation={version:1,method:'Entity.ApplyModifier',amount:nativeModifierAmount};
  if(targetCheckpoint)proof.target_callback_checkpoint=targetCheckpoint;
  if(outputCheckpoint)proof.output_callback_checkpoint=outputCheckpoint;
  if(hpEvidence?.target_max_hp_adjustment)proof.target_max_hp_adjustment=hpEvidence.target_max_hp_adjustment;
  const tokenHost=autoTokenHostEvidence(scope,when);
  if(tokenHost)proof.native_autochess_token_host=tokenHost;
  const characterForm=autoCharacterFormEvidence(scope,when);
  if(characterForm)proof.native_autochess_character_form=characterForm;
  if(scope.nestedParentSettlementProof)proof.nested_settlement=scope.nestedParentSettlementProof;
  if(scope.nestedElementalChainProof)proof.nested_elemental_chain=scope.nestedElementalChainProof;
  if(!complete&&scope.nestedSettlementFailure)proof.nested_settlement_detail=scope.nestedSettlementFailure;
  if(!complete&&scope.settlementFailureReason)proof.settlement_unknown_reason=scope.settlementFailureReason;
  const instance=verifiedSourceInstance(scope);if(instance)evidence.source_instance_uid=instance;
  const event=record(scope.source,'damage_settlement',real===0?0:-real,when,proof,
         {...evidence,...reduction},scope.sourceCharacterUid);
  if(event){scope.settlementRecordEmitted=true;scope.settlementRecord=event;}
  if(atomicPending&&Number.isSafeInteger(event?.sequence)){
   atomicPending.frame.atomicHpEvent=event;atomicHpPendingFrames++;
  }
  return event;
 }catch(e){
  const owner=scope.tracksModifier?scope:scope.modifierScope;
  if(owner)noteSettlementProofGap(owner,when,String(e));
  else markDamageSettlementUnknown(when,String(e));
 }
}

function flushOutputSettlement(scope,when) {
 const output=scope.outputSettlement;
 if(output){
  const event=damageSettlement(output,output.target,output.real,when,{identity:output.settlementIdentity,
                   type:output.settlementType,atomicOwner:scope});
  if(event)scope.settlementRecordEmitted=true;
 }
 scope.outputSettlement=null;
}

function matchOutputSettlement(output,scope,source) {
 if(!enemyDamageReady)return false;
 const qualification=settlementScopeQualification(output,output.when);
 if(qualification==='outside')return false;
 if(qualification==='unknown'){noteSettlementProofGap(scope||output,output.when,'unverified output settlement domain');return false;}
 if(!source||!scope||scope.mitigationModifierReused||!scope.nativeModifierSource?.equals(source)||
    !scope.target?.equals(output.target)||!sameMitigationTime(scope.when,output.when))return false;
 const uid=damageTargetUid(output.target);
 if(!uid||uid!==scope.settlementTargetUid)return false;
 try{
  output.settlementType=output.mod.add(0x68).readS32();
  output.settlementIdentity=enemyDamageIdentity(output.target,uid);
 }
 catch(e){noteSettlementProofGap(scope||output,output.when,String(e));return false;}
 if(!output.settlementIdentity)return false;
 if(scope.settlementAmbiguous)return true;
 const previous=scope.outputSettlement;
 if(previous){
  // A single ApplyModifier is the deduplication boundary. More than one
  // incompatible output without distinct target-side commits is ambiguous.
  if(scope.targetHitAmbiguous||output.real!==previous.real||output.amount!==previous.amount||
     output.settlementType!==previous.settlementType||
     output.settlementIdentity.target!==previous.settlementIdentity.target||
     output.sourceCharacterUid!==previous.sourceCharacterUid){
   scope.outputSettlement=null;
   scope.settlementAmbiguous=true;
   if(output.settlementType!==previous.settlementType||
      output.settlementIdentity.target!==previous.settlementIdentity.target||
      output.sourceCharacterUid!==previous.sourceCharacterUid)
    markDamageSettlementUnknown(output.when,'ambiguous output identity for one modifier');
   else noteSettlementProofGap(scope,output.when,'ambiguous output for one modifier');
  }
 }else scope.outputSettlement=output;
 return true;
}

function verifiedNoConsumption(scope,witness,evidence,killed,real) {
 return !!witness&&real===0&&killed===false&&
        evidence.hp_before===evidence.hp_after&&evidence.shield_absorbed===0&&
        !scope.numericShieldUnknown&&!scope.unmatchedShield&&!scope.unclockedShield&&!(scope.numericShield>0);
}

function settleDamage(scope,target,when,amount,type,reduction,exactEvidence=null) {
 if(!enemyDamageReady)return false;
 const qualification=settlementScopeQualification(scope,when,target);
 if(qualification==='outside')return false;
 if(qualification==='unknown'){noteSettlementProofGap(scope,when,'unverified enemy settlement domain');return false;}
 if(scope.settlementAnchor&&!stableSettlementAnchor(scope,when,false)){
  scope.targetCommitRejected=true;noteSettlementProofGap(scope,when,'modifier scope identity or clock changed');return false;
 }
 if(!enemyDamageReady||!scope.tracksModifier||!target||target.isNull()||
    !scope.nativeModifierSource||!scope.nativeModifierSource.equals(scope.mod.readPointer())||
    !scope.target?.equals(target)||!scope.settlementTargetUid||
    damageTargetUid(target)!==scope.settlementTargetUid)return false;
 if(scope.mitigationModifierReused){
  noteSettlementProofGap(scope,when,'reused damage modifier');
  return false;
 }
 const output=scope.outputSettlement;
 const targetCommit=!!exactEvidence&&scope.targetSettlementEvidence===exactEvidence;
 const hpWriterCommit=targetCommit&&!!scope.hpWriterSettlementMethod;
 // Signed result from the exact output callback or a checked elemental
 // ApplyModifier. Do not promote the nominal value of an unmatched callback.
 const real=scope.settlementAmbiguous||
  (scope.targetCommitRejected||scope.targetHit?.commit?.invalid)&&!exactEvidence?.settled_after_nested_kill?null:
  targetCommit?exactEvidence.real_delta:output?.real??exactEvidence?.real_delta;
 const shield=scope.numericShield;
 const shieldIncoming=scope.firstShieldIncoming;
 // The shield hook witnessed incoming damage before the engine zeroed
 // m_value on a full block. Keep that measured value within this hit.
 const shieldedZero=shield>0&&amount===0&&Number.isFinite(shieldIncoming)&&
    (real===0||real==null&&fp(scope.mod.add(0x48))===0&&
     Math.abs(shield-shieldIncoming)<=Math.max(0.01,shieldIncoming*1e-6));
 const settledAmount=shieldedZero?shieldIncoming:amount;
 const nativeAmount=shieldedZero?shieldIncoming:targetCommit?amount:output?.amount??amount;
 const tolerance=Math.max(0.01,Math.abs(settledAmount)*1e-6);
 if(output&&output.settlementType!==type){
  flushOutputSettlement(scope,when);
  return false;
 }
 const nested=exactEvidence?.settled_after_nested_kill===true;
 const cancel=scope.mod.add(0x70).readS32();
 const exact=shieldedZero||Number.isFinite(real)&&real<=0&&Number.isFinite(settledAmount)&&
             Math.abs(nativeAmount-settledAmount)<=tolerance;
 // HP may be capped after the formula even while the target is alive. Use
 // measured HP endpoints and the numeric shield callbacks for this hit.
 const hit=scope.targetHit;
 const nestedParent=scope.nestedParentSettlementProof,elementalChain=scope.nestedElementalChainProof;
 // A certified child-first hit starts at the child's closing HP. The target
 // callback checkpoint still carries the earlier HP at parent entry.
 const maxHpAdjustment=targetCommit&&exactEvidence.target_max_hp_adjustment;
 let checkedHpBefore=maxHpAdjustment?maxHpAdjustment.hp_after:hit?.hpBefore;
 if(targetCommit&&elementalChain?.ordering==='children_before_parent')checkedHpBefore=elementalChain.parent_hp_before;
 if(targetCommit&&(nestedParent?.ordering==='child_before_parent'||nestedParent?.ordering==='child_before_parent_zero'))
  checkedHpBefore=nestedParent.parent_hp_before;
 const capturedHp=exact&&Number.isFinite(real)&&real<=0&&cancel===0&&exactEvidence?.real_delta===real&&
    Number.isFinite(exactEvidence.hp_before)&&Number.isFinite(exactEvidence.hp_after)&&
    (Math.abs(exactEvidence.hp_before-exactEvidence.hp_after+real)<=Math.max(0.01,Math.abs(real)*1e-6)||
     checkedInterleavedHp(scope,exactEvidence))&&
    (type===5&&exactEvidence.hp_before===scope.hpBefore||
     hpWriterCommit&&exactEvidence.hp_before===scope.hpBefore||
     (targetCommit||output)&&hit?.target.equals(target)&&hit.uid===scope.settlementTargetUid&&
     !scope.targetHitAmbiguous&&!scope.outputAmbiguous&&exactEvidence.hp_before===checkedHpBefore);
 let killed;
 if(capturedHp&&exactEvidence.killed===true&&exactEvidence.hp_after===0&&
    (real<0||nested&&targetCommit))killed=true;
 if(capturedHp&&exactEvidence.killed===false&&exactEvidence.hp_after>0)killed=false;
 // A matched output can leave HP and shield unchanged during a target
 // transition. Keep the ordinary damage event without adding a zero hit.
 if(!nested&&verifiedNoConsumption(scope,output||targetCommit&&capturedHp,exactEvidence,killed,real)){
  scope.outputSettlement=null;
  scope.settlementNoConsumption=true;
  rememberNestedNoConsumption(scope,when,exactEvidence);
  return true;
 }
 const absorbed=shield>0?shield:!scope.numericShieldUnknown&&
      (nested||real<0&&(capturedHp||exact&&Math.abs(settledAmount+real)<=tolerance))?0:null;
 const unverified=scope.settlementAmbiguous||scope.unmatchedShield&&!(settledAmount>0)&&!(shield>0)||
    amount>0&&cancel===0&&!nested&&(!Number.isFinite(real)||(real===0&&!(absorbed>0)));
 if(!exact&&!(absorbed>0)&&!unverified)return false;
 const settledReal=Number.isFinite(real)&&real<=0?real:0;
 const consistent=exact&&settledAmount+0.01>=-settledReal+(absorbed??0);
 const nominal=(consistent&&(cancel===0||absorbed>0)&&settledAmount>0?settledAmount:undefined);
 // Existing formula evidence was matched inside this same modifier scope.
 const pair=consistent&&shieldedZero?shieldMitigationEvidence(scope,type,shieldIncoming):
       consistent&&(real<0||absorbed>0||nested)?reduction:undefined;
 scope.outputSettlement=null;
 scope.settlementFailureCheckpoint={real,nativeAmount,absorbed,cancel,nested,
  hpBefore:exactEvidence?.hp_before??hit?.hpBefore,hpAfter:exactEvidence?.hp_after};
 if(unverified)noteSettlementProofGap(scope,when,scope.settlementFailureReason||'missing same-hit target or output settlement proof');
 const recipient=targetCommit?scope:output||scope;
 recipient.settlementFailureCheckpoint=scope.settlementFailureCheckpoint;
 if(scope.nestedParentSettlementProof)recipient.nestedParentSettlementProof=scope.nestedParentSettlementProof;
 if(scope.settlementFailureReason)recipient.settlementFailureReason=scope.settlementFailureReason;
 if(scope.nestedSettlementFailure)recipient.nestedSettlementFailure=scope.nestedSettlementFailure;
 const event=damageSettlement(recipient,target,settledReal,when,{nominal,shield:absorbed,type,nested,unverified,killed,
                   atomicOwner:scope,
                   identity:output?.settlementIdentity,reduction:pair,hpEvidence:capturedHp||nested&&scope.nestedParentSettlementProof?exactEvidence:undefined,nativeModifierAmount:amount,
                   targetCheckpoint:(targetCommit||nested&&scope.nestedParentSettlementProof)&&hit?.commit?.returned?
                    {version:1,method:'Unit.OnTakeDamage',returned:true,source:scope.source,source_character_uid:scope.sourceCharacterUid,
                     target_uid:String(hit.uid),hp_before:hit.hpBefore,frame:hit.commit.when.frame,game_time:hit.commit.when.game_time}:undefined,
                   outputCheckpoint:targetCommit&&exactEvidence===scope.closedOutputSettlement?.evidence?
                    {version:1,method:'Entity.OnAfterOutputDamage',returned:true,source:scope.source,
                     source_character_uid:scope.sourceCharacterUid,target_uid:String(hit.uid),frame:scope.closedOutputSettlement.when.frame,
                     game_time:scope.closedOutputSettlement.when.game_time,hp_before:exactEvidence.hp_before,
                     hp_after:exactEvidence.hp_after,real_delta:exactEvidence.real_delta}:undefined,
                   evidenceMethod:maxHpAdjustment?'Unit.OnTakeDamage+Entity.OnAttributeDirty+Entity.ApplyModifier':
                    hpWriterCommit?scope.hpWriterSettlementMethod+'+Entity.ApplyModifier':
                    targetCommit&&exactEvidence===scope.closedOutputSettlement?.evidence?'Entity.OnAfterOutputDamage+Entity.ApplyModifier':
                    targetCommit?'Unit.OnTakeDamage+Entity.ApplyModifier':undefined,
                   complete:consistent&&absorbed!==null&&!scope.numericShieldUnknown&&!unverified});
 if(event){scope.settlementRecordEmitted=true;scope.settlementRecord=event;}
 if(event&&targetCommit&&!hpWriterCommit&&capturedHp&&[1,2,3].includes(type))
  rememberNestedOrdinarySettlement(scope,when,exactEvidence,event);
 return true;
}

function settleSourcelessBurst(scope,evidence,when,amount,reduction) {
 if(!enemyDamageReady||scope.source||scope.burstTarget===null)return;
 try{
  if(settleDamage(scope,scope.target,when,amount,5,reduction,evidence))return;
  const real=evidence?.real_delta??fp(scope.mod.add(0x48));
  if(real===0&&!scope.numericShield)return;
  const target=scope.burstTarget;
  if(!scope.nativeSourceNull||!evidence||!target||!Number.isFinite(real)||real>0
     ||target.target!==evidence.target||target.target_uid!==String(scope.target.add(0x18).readU32()))
   throw new Error('unverified sourceless burst settlement');
  // The host must attribute the HP deduction before the burst consumes its
  // elemental bar owner. Both records stay within this callback's barrier.
  damageSettlement(scope,scope.target,real,when,{identity:target});
 }catch(e){markDamageSettlementUnknown(when,String(e));}
}

function noteUnpairedSettlement(scope,when,type,amount,evidence){
 // Diagnostics describe this measured native modifier, not whether a second
 // legacy wire record happened to be emitted. Formula/amount provenance stays
 // unchanged when modern consumers no longer need that record.
 if(stopped||fatal||!scope.source||!(amount>0)||evidence?.mitigation_before!==undefined)return;
 try{
  const target=mitigationTargetId(scope.target);
  if(!target||scope.target.equals(scope.mod.readPointer()))return;
  mitigationCounts.unpaired_damage++;
  let callerRva=null;
  try{
   const caller=scope.returnAddress;
   if(caller&&Process.findModuleByAddress(caller)?.name===il.name)callerRva=caller.sub(il.base).toString();
  }catch(e){/* The sample remains useful without a caller address. */}
  const prior=unpairedDamageSamples.findIndex(sample=>sample.source===scope.source&&sample.target===target&&
   sample.damage_type===type&&sample.caller_rva===callerRva);
  if(prior!==-1)unpairedDamageSamples.splice(prior,1);
  else if(unpairedDamageSamples.length>=UNPAIRED_DAMAGE_SAMPLE_LIMIT)unpairedDamageSamples.shift();
  unpairedDamageSamples.push({source:scope.source,target,damage_type:type,frame:when.frame,
   amount,caller_rva:callerRva});
 }catch(e){/* A diagnostic must not change delivery of the queued event. */}
}

function observeLegacyNesting(invocation,hasTarget){
 const scopes=activeModifiers.get(invocation.tid);
 if(!hasTarget||!scopes?.length)return;
 const type=invocation.mod.add(0x68).readS32();
 if(![1,2,3,4,5].includes(type))return;
 for(const previous of scopes){
  if(previous.target?.equals(invocation.target)&&sameMitigationTime(previous.when,invocation.when)){
   if(!previous.targetHit){
    // Keep the original conservative state until the first target read can
    // prove that no child is still in flight. A missing read never clears it.
    previous.nestedBeforeTarget=true;previous.targetSettlementNested=true;
    continue;
   }
   if(previous.targetSettlementNested){
    const chain=previous.nestedElementalChain,last=chain&&chain.steps[chain.steps.length-1];
    // An actual descendant of the pending child belongs to that child's own
    // closure. Do not register it twice or confuse a same-thread call tree
    // with overlapping independent writers.
    if(chain?.pending&&pendingSettlementDescendant(previous,invocation,chain.pending))continue;
    previous.nestedTargetCheckpoint=null;
    if(chain){
     const pending=[1,2,3,5].includes(type)&&!chain.pending&&last&&chain.steps.length<NESTED_ELEMENTAL_CHAIN_LIMIT?
      captureNestedSettlementStep(previous,invocation,chain.checkpoint,nestedStepEnd(last),last.parentInterval?.real_delta_after??chain.checkpoint.real):null;
     if(pending)chain.pending=pending;
     else{
      noteNestedSettlementFailure(previous,'child_entry',chain.pending?'overlapping_child':
       chain.steps.length>=NESTED_ELEMENTAL_CHAIN_LIMIT?'chain_limit':'discontinuous_or_unsupported_child',
       type,invocation.settlementDomainEntry?.targetType);
      previous.nestedElementalChain=null;
     }
    }
   }else{
    const checkpoint=captureParentBeforeNestedSettlement(previous,invocation);
    previous.nestedTargetCheckpoint=checkpoint;
    if(checkpoint){
     const pending=captureNestedSettlementStep(previous,invocation,checkpoint,checkpoint.hpAfter);
     if(pending)previous.nestedElementalChain={checkpoint,pending,steps:[]};
     else noteNestedSettlementFailure(previous,'child_entry','unverified_elemental_child_entry',
      type,invocation.settlementDomainEntry?.targetType);
    }
    if(!checkpoint)noteNestedSettlementFailure(previous,'child_entry','missing_parent_checkpoint',
     type,invocation.settlementDomainEntry?.targetType);
   }
   previous.targetSettlementNested=true;
  }
 }
}

function observeLegacyOutput(scope,end){
 if(scope.outputSeen)scope.outputAmbiguous=true;
 scope.outputSeen=true;
 const measured=overkillEvidence(this.mod,this.target,scope.targetHit.hpBefore,end.frame,null,end.settlementScope);
 const settled=measured||nonlethalSettlement(this.target,scope.targetHit.hpBefore,this.real,this.amount);
 if(settled&&Number.isFinite(this.amount)&&!scope.outputAmbiguous)
  scope.settlement={amount:this.amount,evidence:settled,method:this.name};
 if(measured)captureClosedOutputSettlement(scope,this,end,measured);
}

function publishLegacyDamage(end,amount,type,targetType,owned,instance){
 if(type===5){
  if(targetType!==0||(!owned&&!this.nativeSourceNull)||!mitigationTargetId(this.target))return;
  const evidence=overkillEvidence(this.mod,this.target,this.hpBefore,end.frame,null,end.settlementScope);
  if(this.nativeSourceNull&&evidence?.cancel_reason===0){
   try{recordTriggeringElementalBar(this,end);}catch(e){/* Unverified parent; keep the settlement. */}
  }
  if(evidence&&instance){
   evidence.target_instance=instance;
   let reduction;
   try{
    reduction=mitigationEvidence(this,type,amount);
    if(reduction)Object.assign(evidence,reduction);
   }catch(e){/* Missing formula evidence affects only mitigation. */}
   try{
    if(owned)settleDamage(this,this.target,end,amount,type,reduction,evidence);
    else settleSourcelessBurst(this,evidence,end,amount,reduction);
    if(!this.settlementRecordEmitted)record(owned?this.source:null,'elemental_burst',amount,end,{method:this.name,type,target:targetType},evidence,this.sourceCharacterUid);
    if(this.settlementRecord)try{
     rememberNestedChildSettlement(this,end,evidence);
     rememberNestedElementalKill(this,end,evidence);
    }catch(e){/* Independently verified burst remains queued. */}
    noteUnpairedSettlement(this,end,type,amount,evidence);
   }catch(e){reportEventRecordFailure(e);}
  }else{
   if(owned)settleDamage(this,this.target,end,amount,type);
   else settleSourcelessBurst(this,evidence,end,amount);
   if(amount>0&&fp(this.mod.add(0x48))!==0)bossDamageUnknown=true;
  }
  return;
 }
 if(!owned||targetType!==0)return;
 let damageInstance=instance,evidence=null;
 const proof={method:this.name,type,target:targetType};
 if(this.targetCallbackMismatch){
  evidence={target:this.targetCallbackMismatch.target,
   target_instance:this.targetCallbackMismatch.target_instance,
   target_type:targetType,damage_type:type};
  noteSettlementProofGap(this,end,'target callback receiver differs from modifier target');
 }else{
 const hit=this.targetHitAmbiguous||this.outputAmbiguous?null:this.targetHit;
 const settlement=hit&&this.settlement;
 // Prefer the settled callback for this exact Modifier& and target. A
 // different hit or same-frame elemental bar cannot supply its HP.
 if(settlement&&settlement.amount===amount){
  evidence=settlement.evidence;
  damageInstance=hit.target.toString();
  proof.evidence_method=settlement.method;
 }else if(hit){
  evidence=overkillEvidence(this.mod,hit.target,hit.hpBefore,end.frame,null,end.settlementScope);
  damageInstance=hit.target.toString();
 }else{
  evidence=overkillEvidence(this.mod,this.target,this.hpBefore,end.frame,null,end.settlementScope);
 }
 if(!evidence){
  const target=hit?hit.target:this.target;
  if(target&&!target.isNull())evidence=nonlethalEvidence(target);
 }
 if(!evidence)try{evidence=damageSettledAfterNestedKill(this,end,amount);}catch(e){/* Keep the nominal settlement. */}
 const damageTarget=hit?hit.target:this.target;
 evidence={target:targetKey(damageTarget),target_instance:damageInstance,
  target_type:targetType,damage_type:type,...evidence};
 // Modifier.CancelReason.MISS can retain its nominal damage value. A
 // verified miss does not enter the native damage counter.
 const missed=evidence.cancel_reason===2&&evidence.shield_absorbed===0;
 if(evidence&&evidence.real_delta===0&&evidence.hp_before===evidence.hp_after
    &&!evidence.settled_after_nested_kill
    &&(evidence.hp_before===0&&evidence.killed||evidence.cancel_reason===1||missed)){
  this.settlementNoConsumption=true;
  rememberNestedNoConsumption(this,end,evidence);
  return;
 }
 if(evidence.cancel_reason===3&&verifiedZeroCancellation(this,hit,end,amount)){
  this.settlementNoConsumption=true;return;
 }
 let reduction;
 try{
  reduction=mitigationEvidence(this,type,amount);
  if(reduction)evidence=Object.assign(evidence||{},reduction);
 }catch(e){/* Missing formula evidence affects only mitigation. */}
 const targetEvidence=verifiedTargetSettlement(this,damageTarget,end,amount,type);
 if(targetEvidence){
  evidence={...evidence,...targetEvidence};
  proof.evidence_method='Unit.OnTakeDamage+Entity.ApplyModifier';
 }
 if(this.nestedParentSettlementProof)proof.nested_settlement=this.nestedParentSettlementProof;
 if(this.nestedElementalChainProof)proof.nested_elemental_chain=this.nestedElementalChainProof;
 settleDamage(this,damageTarget,end,amount,type,reduction,targetEvidence||
              (evidence.settled_after_nested_kill||proof.evidence_method==='Entity.OnAfterOutputDamage'?evidence:null));
 }
 if(enemyDamageReady){
  finalizeModifierSettlement(this,end);
  if(this.settlementRecordEmitted){
   noteUnpairedSettlement(this,end,type,amount,evidence);
   return;
  }
  // This independent native observation has no certificate replacement.
  // Keep it with its existing quality failure/outside-domain semantics.
 }
 try{
  const instance=verifiedSourceInstance(this);if(instance)evidence={...evidence,source_instance_uid:instance};
  record(this.source,'damage',amount,end,proof,evidence,this.sourceCharacterUid);
  noteUnpairedSettlement(this,end,type,amount,evidence);
 }catch(e){reportEventRecordFailure(e);}
}
